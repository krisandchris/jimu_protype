"""Live HTTP and exact, disconnected replay for the same observation adapter."""

import asyncio
import http.client
from dataclasses import dataclass
from typing import Literal, Protocol
from urllib.parse import urlsplit

from jimu.contracts import (
    AdapterFailure,
    AssetVersionRef,
    NodeAdapterRequest,
    OperationalMetadata,
    WireReply,
)
from jimu.contracts.adapter_io import ObservationInput
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest

from .observation_renderer import ChatSettings
from .physical import (
    ObservationEncoding,
    PhysicalArchive,
    PhysicalExchange,
    byte_digest,
    read_object,
)


@dataclass(frozen=True)
class ChatEndpoint:
    url: str
    timeout_seconds: float

    def __post_init__(self) -> None:
        url = urlsplit(self.url)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.path != "/v1/chat/completions"
            or url.username
            or url.password
            or url.query
            or url.fragment
            or not 0 < self.timeout_seconds < float("inf")
        ):
            raise ValueError("expected a chat completions URL and finite timeout")

    def post(self, raw: bytes) -> tuple[int, bytes]:
        return self._request("POST", "/v1/chat/completions", raw)

    def discovery(self) -> tuple[bytes, bytes]:
        responses = []
        for path in ("/version", "/v1/models"):
            status, raw = self._request("GET", path, None)
            if status != 200:
                raise ValueError(f"vLLM discovery {path} returned HTTP {status}")
            responses.append(raw)
        return responses[0], responses[1]

    def _request(self, method: str, path: str, raw: bytes | None) -> tuple[int, bytes]:
        url = urlsplit(self.url)
        assert url.hostname
        client = (
            http.client.HTTPSConnection
            if url.scheme == "https"
            else http.client.HTTPConnection
        )(url.hostname, url.port, timeout=self.timeout_seconds)
        try:
            client.request(
                method,
                path,
                body=raw,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            response = client.getresponse()
            return response.status, response.read()
        finally:
            client.close()


class EncodingContext(Protocol):
    archive: PhysicalArchive
    settings: ChatSettings

    @property
    def revision(self) -> AssetVersionRef: ...


@dataclass(frozen=True)
class OfflineChatSample:
    """A physical protocol example. Its records always carry offline_sample."""

    http_status: int
    raw_response: bytes

    def __post_init__(self) -> None:
        if not 100 <= self.http_status <= 599:
            raise ValueError("invalid sample HTTP status")


class VllmObservationAdapter:
    def __init__(
        self,
        renderer: EncodingContext,
        transport: ChatEndpoint | PhysicalArchive | OfflineChatSample,
    ) -> None:
        self.renderer = renderer
        self.transport = transport

    def _exchange(
        self, req: NodeAdapterRequest, encoded: ObservationEncoding, raw: bytes
    ) -> tuple[PhysicalExchange, bytes | None]:
        archive = self.renderer.archive
        archive.put(canonical_bytes(req.logical))
        status = None
        response = None
        outcome: Literal["response", "timeout", "unavailable"]
        if isinstance(self.transport, PhysicalArchive):
            row = self.transport.lookup(req.key)
            if (
                row.request_digest != encoded.request_digest
                or row.renderer_digest != self.renderer.revision.content_hash
                or row.attachment_digests != [encoded.source_image, encoded.marked_png]
            ):
                raise ValueError(
                    "replay does not match the dispatched physical request"
                )
            outcome, status = row.outcome, row.http_status
            if row.response_digest:
                response = self.transport.read(row.response_digest)
            origin: Literal["replay", "live", "offline_sample"] = "replay"
        elif isinstance(self.transport, OfflineChatSample):
            origin = "offline_sample"
            outcome = "response"
            status, response = self.transport.http_status, self.transport.raw_response
        else:
            origin = "live"
            try:
                status, response = self.transport.post(raw)
                outcome = "response"
            except TimeoutError:
                outcome = "timeout"
            except (OSError, http.client.HTTPException):
                outcome = "unavailable"
        # Persist even if the awaiting kernel has already timed out this attempt.
        result = PhysicalExchange(
            origin=origin,
            key=req.key,
            renderer_digest=self.renderer.revision.content_hash,
            request_digest=encoded.request_digest,
            request_bytes=len(raw),
            attachment_digests=[encoded.source_image, encoded.marked_png],
            outcome=outcome,
            http_status=status,
            response_digest=archive.put(response) if response is not None else None,
        )
        archive.record(result)
        return result, response

    async def observe(self, request: NodeAdapterRequest) -> WireReply | AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        body, rendered = req.logical.payload, req.rendered
        if (
            not isinstance(body, ObservationInput)
            or req.key.stage != "n04"
            or req.key.image_execution_id != req.logical.image.image_execution_id
            or req.key.deployment_digest != req.logical.deployment_digest
            or req.key.logical_request_digest != digest(req.logical)
            or rendered is None
            or rendered.logical_request_digest != req.key.logical_request_digest
            or rendered.renderer_ref != self.renderer.revision
        ):
            raise ValueError("physical dispatch does not match the logical N04 request")
        enc = self.renderer.archive.encoding(
            rendered.logical_request_digest, rendered.renderer_ref
        )
        raw = rendered.text.encode("utf-8")
        if (
            enc.request_digest != byte_digest(raw)
            or len(raw) != enc.request_bytes
            or enc.source_image != req.logical.image.image_input_digest
            or enc.som_svg != body.visual.artifact_ref
        ):
            raise ValueError("physical request differs from sealed encoding")
        exchange, resp = await asyncio.to_thread(self._exchange, req, enc, raw)
        if exchange.outcome != "response":
            return AdapterFailure(key=req.key, failure=exchange.outcome, retryable=True)
        status = exchange.http_status
        assert status is not None and resp is not None
        if not 200 <= status < 300:
            return AdapterFailure(
                key=req.key,
                failure="request_failed",
                retryable=status in (408, 429) or status >= 500,
            )
        try:
            data = read_object(resp)
            choices = data["choices"]
            if data["model"] != self.renderer.settings.model or len(choices) != 1:
                raise ValueError("wrong model or choice count")
            choice = choices[0]
            reason, content = choice["finish_reason"], choice["message"]["content"]
            if (
                type(choice["index"]) is not int
                or choice["index"] != 0
                or reason not in ("stop", "length")
                or not isinstance(content, str)
            ):
                raise ValueError("invalid provider choice")
            ops = OperationalMetadata(provider_request_id=data.get("id"))
        except (ValueError, TypeError, KeyError, IndexError):
            return AdapterFailure(
                key=req.key, failure="request_failed", retryable=False
            )
        return WireReply(
            key=req.key,
            operations=ops,
            raw_text=content,
            output_truncated=reason == "length",
            catalog_digest=body.question_catalog.catalog_digest,
        )
