"""Single-image, guided vLLM transport for explicitly selected coordinate N04."""

import asyncio
import base64
import http.client
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from jimu.contracts import (
    AdapterFailure,
    AssetVersionRef,
    LogicalNodeRequest,
    NodeAdapterBinding,
    NodeAdapterRequest,
    OperationalMetadata,
    RenderedRequest,
    WireReply,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.observation_question import COMPACT_OBSERVATION_PROTOCOL, model_json
from jimu.contracts.observation_shards import (
    OBSERVATION_SYSTEM_TEXT,
    CompactObservationInput,
    stable_observation_prefix,
)
from jimu.runtime.adapters import InstalledSlot

from .installation import AdvertisedModel
from .observation_renderer import ChatSettings
from .physical import PhysicalArchive, PhysicalExchange, byte_digest, read_object
from .vllm_observation import ChatEndpoint


def guided_schema(body: CompactObservationInput) -> dict[str, object]:
    """The positional tuple subset consumed by vLLM structured_outputs.json."""
    positions = [
        {
            "type": "object",
            "properties": {
                "i": {"const": i},
                "q": {"const": q},
                "evidence": {"type": "string", "minLength": 1, "maxLength": 512},
                "answer": {"type": "string", "enum": body.answer_domain(q)},
            },
            "required": ["i", "q", "evidence", "answer"],
            "additionalProperties": False,
        }
        for i, q in body.shard.pairs
    ]
    return {
        "type": "object",
        "properties": {
            "results": {
                "type": "array",
                "prefixItems": positions,
                "minItems": len(positions),
                "maxItems": len(positions),
                "items": False,
            }
        },
        "required": ["results"],
        "additionalProperties": False,
    }


class CoordinateObservationRenderer:
    io_version = COMPACT_OBSERVATION_PROTOCOL

    def __init__(self, settings: ChatSettings, archive: PhysicalArchive) -> None:
        self.settings = revalidate(ChatSettings, settings)
        if self.settings.observation_prompt_refs:
            raise ValueError("coordinate N04 has a fixed system prompt")
        self.archive = archive
        contracts = Path(__file__).parents[1] / "jimu" / "contracts"
        self.revision = AssetVersionRef(
            asset_id="n04-vllm-coordinate",
            version="1",
            content_hash=digest(
                [
                    byte_digest(Path(__file__).read_bytes()),
                    byte_digest((contracts / "observation_question.py").read_bytes()),
                    byte_digest((contracts / "observation_shards.py").read_bytes()),
                    self.settings,
                    OBSERVATION_SYSTEM_TEXT,
                    COMPACT_OBSERVATION_PROTOCOL,
                ]
            ),
        )

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        body = request.payload
        if not isinstance(body, CompactObservationInput) or request.prompts:
            raise ValueError("expected a compact coordinate observation request")
        image = request.image
        if self.settings.allowed_image_digests is not None and (
            image.image_input_digest not in self.settings.allowed_image_digests
        ):
            raise ValueError("source image is outside the remote deployment scope")
        original = base64.b64decode(image.content_base64, validate=True)
        if original.startswith(b"\x89PNG\r\n\x1a\n"):
            mime = "image/png"
        elif original.startswith(b"\xff\xd8\xff"):
            mime = "image/jpeg"
        elif original.startswith(b"RIFF") and original[8:12] == b"WEBP":
            mime = "image/webp"
        else:
            raise ValueError("unsupported original N04 image encoding")
        if self.archive.put(original) != image.image_input_digest:
            raise ValueError("N04 source image digest mismatch")
        directory = {q: row.definition for q, row in body.catalog.items()}
        tasks = [owner.wire.model_dump(mode="json") for owner in body.shard.owners]
        raw = model_json(
            {
                "model": self.settings.model,
                "max_tokens": self.settings.max_tokens,
                "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False},
                "messages": [
                    {"role": "system", "content": stable_observation_prefix(directory)},
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{mime};base64,{image.content_base64}",
                                },
                            },
                            {"type": "text", "text": model_json(tasks)},
                        ],
                    },
                ],
                "structured_outputs": {"json": guided_schema(body)},
            }
        )
        self.archive.put(raw.encode())
        return RenderedRequest(
            logical_request_digest=digest(request),
            renderer_ref=self.revision,
            text=raw,
        )


class CoordinateObservationAdapter:
    io_version = COMPACT_OBSERVATION_PROTOCOL

    def __init__(
        self,
        renderer: CoordinateObservationRenderer,
        transport: ChatEndpoint | PhysicalArchive,
        *,
        max_connections: int = 2,
    ) -> None:
        self.renderer = renderer
        self.transport = transport
        self._pool = ThreadPoolExecutor(
            max_workers=max_connections, thread_name_prefix="n04-coordinate"
        )

    def _exchange(
        self, req: NodeAdapterRequest, raw: bytes
    ) -> tuple[PhysicalExchange, bytes | None]:
        archive = self.renderer.archive
        archive.put(canonical_bytes(req.logical))
        request_digest = archive.put(raw)
        image_ref = req.logical.image.image_input_digest
        renderer_digest = self.renderer.revision.content_hash
        status = None
        response = None
        outcome: Literal["response", "timeout", "unavailable"]
        origin: Literal["live", "replay"] = "live"
        if isinstance(self.transport, PhysicalArchive):
            recorded = self.transport.lookup(req.key)
            if (
                recorded.request_digest != request_digest
                or recorded.renderer_digest != renderer_digest
                or recorded.attachment_digests != [image_ref]
            ):
                raise ValueError("coordinate replay dispatch does not match")
            outcome, status = recorded.outcome, recorded.http_status
            if recorded.response_digest:
                response = self.transport.read(recorded.response_digest)
            origin = "replay"
        else:
            try:
                status, response = self.transport.post(raw)
                outcome = "response"
            except TimeoutError:
                outcome = "timeout"
            except (OSError, http.client.HTTPException):
                outcome = "unavailable"
        row = PhysicalExchange(
            origin=origin,
            key=req.key,
            renderer_digest=renderer_digest,
            request_digest=request_digest,
            request_bytes=len(raw),
            attachment_digests=[image_ref],
            outcome=outcome,
            http_status=status,
            response_digest=archive.put(response) if response is not None else None,
        )
        archive.record(row)
        return row, response

    async def observe(self, request: NodeAdapterRequest) -> WireReply | AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        body = req.logical.payload
        rendered = req.rendered
        if (
            not isinstance(body, CompactObservationInput)
            or req.key.stage != "n04"
            or req.key.image_execution_id != req.logical.image.image_execution_id
            or req.key.deployment_digest != req.logical.deployment_digest
            or req.key.logical_request_digest != digest(req.logical)
            or rendered is None
            or rendered != self.renderer.render(req.logical)
        ):
            raise ValueError("coordinate N04 dispatch identity mismatch")
        row, response = await asyncio.get_running_loop().run_in_executor(
            self._pool,
            self._exchange,
            req,
            rendered.text.encode(),
        )
        if row.outcome != "response":
            return AdapterFailure(key=req.key, failure=row.outcome, retryable=True)
        status = row.http_status
        assert status is not None and response is not None
        if not 200 <= status < 300:
            return AdapterFailure(
                key=req.key,
                failure="request_failed",
                retryable=status in (408, 429) or status >= 500,
            )
        try:
            data = read_object(response)
            choices = data["choices"]
            if data["model"] != self.renderer.settings.model or len(choices) != 1:
                raise ValueError("unexpected provider model or choice count")
            choice = choices[0]
            reason, content = choice["finish_reason"], choice["message"]["content"]
            if (
                type(choice["index"]) is not int
                or choice["index"] != 0
                or reason not in ("stop", "length")
                or not isinstance(content, str)
            ):
                raise ValueError("invalid provider choice")
            operations = OperationalMetadata(provider_request_id=data.get("id"))
        except (ValueError, TypeError, KeyError, IndexError):
            return AdapterFailure(
                key=req.key, failure="request_failed", retryable=False
            )
        return WireReply(
            key=req.key,
            operations=operations,
            raw_text=content,
            output_truncated=reason == "length",
            catalog_digest=body.catalog_digest,
        )


def install_coordinate_observation(
    renderer: CoordinateObservationRenderer,
    endpoint: ChatEndpoint,
    *,
    expected_model: AssetVersionRef,
    max_connections: int = 2,
) -> InstalledSlot:
    """Attest a selected vLLM deployment supporting structured_outputs."""
    version, models = endpoint.discovery()
    renderer.archive.put(version)
    renderer.archive.put(models)
    served = AdvertisedModel.from_discovery(version, models, renderer.settings.model)
    parsed = re.match(r"^(\d+)\.(\d+)\.", served.service_version)
    if parsed is None or tuple(map(int, parsed.groups())) < (0, 12):
        raise ValueError(
            "coordinate N04 requires vLLM structured_outputs, version 0.12+"
        )
    if served.ref != expected_model:
        raise ValueError("vLLM advertised model differs from expected deployment lock")
    adapter_ref = AssetVersionRef(
        asset_id="n04-vllm-coordinate-adapter",
        version="1",
        content_hash=digest(
            [
                byte_digest(Path(__file__).with_name(name).read_bytes())
                for name in (
                    "coordinate_observation.py",
                    "physical.py",
                    "vllm_observation.py",
                )
            ]
        ),
    )
    implementation = AssetVersionRef(
        asset_id="n04-live-coordinate",
        version="1",
        content_hash=digest(
            [
                endpoint.url,
                endpoint.timeout_seconds,
                max_connections,
                adapter_ref,
                renderer.revision,
                served.ref,
            ]
        ),
    )
    return InstalledSlot(
        NodeAdapterBinding(
            stage="n04",
            slot_id="n04",
            io_version=COMPACT_OBSERVATION_PROTOCOL,
            adapter_ref=adapter_ref,
            implementation_ref=implementation,
            renderer_ref=renderer.revision,
            model_binding_ref=served.ref,
        ),
        CoordinateObservationAdapter(
            renderer, endpoint, max_connections=max_connections
        ),
        renderer,
    )
