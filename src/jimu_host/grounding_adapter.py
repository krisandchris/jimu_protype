"""Apply the approved alias projection after receiving the native GAM response."""

import asyncio
from collections.abc import Callable, Sequence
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

from .grounding import (
    GroundingCodec,
    GroundingPromptVersion,
    original_size,
    project_candidates,
)
from .native import (
    NativeClient,
    NativeExecutionError,
    NativeProcess,
    NativeWorkerUnavailable,
    native_result,
)
from .physical import LocalModelExchange, PhysicalArchive, byte_digest, read_object

# Deployment pin issued independently of the base/checkpoint paths being installed.
GROUND_LOAD_MANIFEST_DIGEST = (
    "sha256:289d08d97ece3b7959d20806210b6965347e3ab7c9861d0def26243d276d55ef"
)


class GroundWorker(NativeProcess):
    def __init__(
        self,
        cmd: Sequence[str],
        check_launcher: Callable[[], None],
        comma_digest: str | None,
    ) -> None:
        self.comma_digest = comma_digest
        self.prompt_version: GroundingPromptVersion = "2" if comma_digest else "1"
        super().__init__(cmd, restart_after_failure=True, before_start=check_launcher)


def _attested_process(
    cmd: Sequence[str],
    worker: Path,
    manifest: Path,
    expected_digest: str,
    *,
    comma_worker: Path | None = None,
) -> NativeProcess:
    comma_digest = byte_digest(comma_worker.read_bytes()) if comma_worker else None

    def check_launcher() -> None:
        try:
            raw = manifest.read_bytes()
            if byte_digest(raw) != expected_digest:
                raise ValueError("ground load manifest digest mismatch")
            if byte_digest(worker.read_bytes()) != read_object(raw)["worker_sha256"]:
                raise ValueError("ground worker implementation differs")
            if comma_worker and byte_digest(comma_worker.read_bytes()) != comma_digest:
                raise ValueError("comma prompt worker implementation differs")
        except (OSError, KeyError, ValueError) as exc:
            raise NativeWorkerUnavailable(str(exc)) from exc

    return GroundWorker(
        [*cmd, str(manifest.resolve()), expected_digest], check_launcher, comma_digest
    )


def open_ground_worker(
    python: Path,
    worker: Path,
    source: Path,
    base: Path,
    weights: Path,
    *,
    prompt_version: GroundingPromptVersion = "1",
) -> NativeProcess:
    if prompt_version not in ("1", "2"):
        raise ValueError("unknown GAM prompt version")
    comma_worker = (
        worker.with_name("ground_worker_comma.py") if prompt_version == "2" else None
    )
    manifest = worker.parent / "reference/n03_load_manifest.json"
    cmd = [
        str(python),
        "-I",
        str((comma_worker or worker).resolve()),
        str(source.resolve()),
        str(base.resolve()),
        str(weights.resolve()),
    ]
    return _attested_process(
        cmd, worker, manifest, GROUND_LOAD_MANIFEST_DIGEST, comma_worker=comma_worker
    )


class GroundAnythingAdapter:
    def __init__(
        self, codec: GroundingCodec, client: NativeClient, archive: PhysicalArchive
    ) -> None:
        self.codec, self.client, self.archive = codec, client, archive
        self._installation = canonical_bytes(client.ready)
        if getattr(client, "prompt_version", "1") != codec.revision.version:
            raise NativeWorkerUnavailable("GroundAnything prompt protocol mismatch")
        self._comma_digest: str | None = getattr(client, "comma_digest", None)
        if codec.revision.version == "2" and not self._comma_digest:
            raise NativeWorkerUnavailable("comma prompt worker revision is missing")
        if client.ready.get("load_manifest_digest") != GROUND_LOAD_MANIFEST_DIGEST:
            raise NativeWorkerUnavailable("GroundAnything load manifest differs")
        if (
            client.ready.get("model_hash") != codec.profile.model_ref.content_hash
            or client.ready.get("parser_hash") != codec.profile.parser_ref.content_hash
            or client.ready.get("source_revision") != codec.profile.parser_ref.version
            or client.ready.get("decoding") != codec.profile.decoder
            or client.ready.get("dtype") != "bfloat16"
        ):
            raise NativeWorkerUnavailable(
                "GroundAnything installation/profile mismatch"
            )

        self.binding = self._descriptor()

    def _descriptor(self) -> NodeAdapterBinding:
        cfg = self.codec.profile
        root = Path(__file__).parent
        sources: list[str | None] = [
            byte_digest((root / name).read_bytes())
            for name in ("grounding.py", "grounding_adapter.py", "native.py")
        ]
        if self.codec.revision.version == "2":
            sources.append(self._comma_digest)
        adapter = AssetVersionRef(
            asset_id="n03-gam-host",
            version=self.codec.revision.version,
            content_hash=digest(sources),
        )
        impl = AssetVersionRef(
            asset_id="n03-gam-" + self.client.origin,
            version=self.codec.revision.version,
            content_hash=digest(
                [self.client.origin, self.client.ready, adapter, self.codec.revision]
            ),
        )
        return NodeAdapterBinding(
            stage="n03",
            slot_id="n03",
            io_version="M3.1/1",
            adapter_ref=adapter,
            renderer_ref=self.codec.revision,
            model_binding_ref=cfg.model_ref,
            implementation_ref=impl,
        )

    def slot(self) -> InstalledSlot:
        return InstalledSlot(self.binding, self, self.codec)

    async def ground(
        self, request: NodeAdapterRequest
    ) -> GroundingReply | AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        rendered = self.codec.render(req.logical)
        if (
            req.rendered != rendered
            or req.key.stage != "n03"
            or req.logical.role_ref != self.binding.implementation_ref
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
            if canonical_bytes(self.client.ready) != self._installation:
                raise NativeWorkerUnavailable(
                    "GroundAnything readiness differs from binding"
                )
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
