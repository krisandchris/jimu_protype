"""Apply the approved alias projection after receiving the native GAM response."""

import asyncio
from pathlib import Path

from jimu.contracts import (
    AdapterFailure,
    AssetVersionRef,
    GroundingReply,
    NodeAdapterBinding,
    NodeAdapterRequest,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.runtime.adapters import InstalledSlot

from .grounding import GroundingCodec, original_size, project_candidates
from .native import (
    NativeClient,
    NativeExecutionError,
    NativeWorkerUnavailable,
    native_result,
)
from .physical import LocalModelExchange, PhysicalArchive, byte_digest


class GroundAnythingAdapter:
    def __init__(
        self, codec: GroundingCodec, client: NativeClient, archive: PhysicalArchive
    ) -> None:
        self.codec, self.client, self.archive = codec, client, archive
        if (
            client.ready.get("model_hash") != codec.profile.model_ref.content_hash
            or client.ready.get("parser_hash") != codec.profile.parser_ref.content_hash
            or client.ready.get("source_revision") != codec.profile.parser_ref.version
            or client.ready.get("decoding") != codec.profile.decoder
            or client.ready.get("dtype") != "bfloat16"
        ):
            raise ValueError("GroundAnything installation/profile mismatch")

    def slot(self) -> InstalledSlot:
        cfg = self.codec.profile
        root = Path(__file__).parent
        adapter = AssetVersionRef(
            asset_id="n03-gam-host",
            version="1",
            content_hash=digest(
                [
                    byte_digest((root / name).read_bytes())
                    for name in ("grounding.py", "grounding_adapter.py", "native.py")
                ]
            ),
        )
        impl = AssetVersionRef(
            asset_id="n03-gam-" + self.client.origin,
            version="1",
            content_hash=digest(
                [self.client.origin, self.client.ready, adapter, self.codec.revision]
            ),
        )
        descriptor = NodeAdapterBinding(
            stage="n03",
            slot_id="n03",
            io_version="M3.1/1",
            adapter_ref=adapter,
            renderer_ref=self.codec.revision,
            model_binding_ref=cfg.model_ref,
            implementation_ref=impl,
        )
        return InstalledSlot(descriptor, self, self.codec)

    async def ground(
        self, request: NodeAdapterRequest
    ) -> GroundingReply | AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        rendered = self.codec.render(req.logical)
        if (
            req.rendered != rendered
            or req.key.stage != "n03"
            or req.key.logical_request_digest != rendered.logical_request_digest
            or req.key.image_execution_id != req.logical.image.image_execution_id
            or req.key.deployment_digest != req.logical.deployment_digest
        ):
            raise ValueError("N03 dispatch mismatch")
        wire = rendered.text.encode()
        key = digest(req.key)
        request_ref = self.archive.put(wire)
        self.archive.put(canonical_bytes(req.logical))
        response_ref = None
        try:
            raw = await asyncio.to_thread(self.client.infer, key, wire)
            response_ref = self.archive.put(raw)
            result = native_result(raw, key, request_ref)
            blocks = self.codec.parse(result["raw_output"], result["finish_reason"])
            candidates = project_candidates(
                self.codec.profile,
                blocks,
                image_id=req.key.image_execution_id,
                size=original_size(req.logical.image.content_base64),
                call_ref=key,
                response_ref=response_ref,
                archive=self.archive,
            )
            report = {"blocks": blocks, "candidates": candidates}
            reply: GroundingReply | AdapterFailure = GroundingReply(
                key=req.key, grounding=candidates
            )
        except (KeyError, ValueError, TypeError, RuntimeError, OSError) as exc:
            unavailable = isinstance(exc, NativeWorkerUnavailable)
            kind = (
                exc.kind if isinstance(exc, NativeExecutionError) else "request_failed"
            )
            report = {
                "failure": str(exc),
                "failure_kind": "worker_unavailable" if unavailable else kind,
            }
            reply = AdapterFailure(
                key=req.key,
                failure="unavailable" if unavailable else "request_failed",
                retryable=False,
            )
        self.archive.record_local(
            LocalModelExchange(
                origin=self.client.origin,
                key=req.key,
                request_digest=request_ref,
                response_digest=response_ref,
                interpretation_digest=self.archive.put(canonical_bytes(report)),
            )
        )
        return reply
