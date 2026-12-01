"""Bind each reply to its original pending call before handing data downstream."""

import asyncio
from dataclasses import dataclass
from typing import TypeVar, cast

from jimu.contracts import (
    AdapterFailure,
    AdapterResponse,
    BoundDeployment,
    CapacityPreflightRecord,
    CompiledBundle,
    GraphEngineeringManifest,
    ImageExecutionInput,
    LogicalNodeRequest,
    NodeAdapterRequest,
    PendingCallKey,
    RenderedRequest,
    SceneHookRequest,
    TaskImageExecutionInput,
    WireReply,
)
from jimu.contracts.adapter_io import NodeInput
from jimu.contracts.base import field_data, revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.observation_shards import CompactObservationInput
from jimu.prompt_text import ObservationPromptError

from .adapters import (
    AdapterRegistry,
    DurableExecutionArchive,
    ExecutionArchive,
    GroundingAdapter,
    JEVAdapter,
    ObservationAdapter,
    QualityAdapter,
    SceneHookAdapter,
    ToolAdapter,
    TriggerAdapter,
)
from .bindings import graph_manifest

Reply = TypeVar("Reply", bound=AdapterResponse)


class CallFailure(Exception):
    def __init__(
        self, reason: str, *, retryable: bool = False, details: list[str] | None = None
    ):
        super().__init__(reason)
        self.reason = reason
        self.retryable = retryable
        self.details = details if details is not None else []


@dataclass(frozen=True)
class Dispatch:
    image: ImageExecutionInput
    bundle: CompiledBundle
    bound: BoundDeployment
    registry: AdapterRegistry
    archive: ExecutionArchive

    @property
    def manifest(self) -> GraphEngineeringManifest:
        return graph_manifest(self.bundle)

    def request(
        self,
        payload: NodeInput,
        *,
        index: int = 1,
        archive_request: bool = True,
        slot_id: str | None = None,
        entry_id: str | None = None,
        run: str | None = None,
        hook_call_id: str | None = None,
    ) -> NodeAdapterRequest:
        stage = payload.stage
        role = "hook" if stage == "scene_hook" else stage
        slot = self.registry.slots[role, slot_id or role]
        logical = LogicalNodeRequest(
            image=self.image,
            deployment_digest=self.bound.deployment_digest,
            role_ref=slot.descriptor.implementation_ref,
            prompts=self.manifest.prompts
            if slot.renderer and not isinstance(payload, CompactObservationInput)
            else [],
            payload=payload,
        )
        logical_digest = digest(logical)
        if (
            archive_request
            and self.archive.put_wire(canonical_bytes(logical)) != logical_digest
        ):
            raise ValueError("request archive digest mismatch")
        image = self.image.image_execution_id
        attempt = hook_call_id or stage + ":" + digest(
            [image, self.bound.deployment_digest, stage, index, logical_digest]
        )
        if stage == "n01" and isinstance(self.image, TaskImageExecutionInput):
            attempt = self.image.n01_context.n01_attempt(
                image, self.bound.deployment_digest, logical_digest
            )
        key = PendingCallKey(
            stage=stage,
            image_execution_id=image,
            deployment_digest=self.bound.deployment_digest,
            attempt_id=None if stage == "n05" else attempt,
            entry_id=entry_id,
            tool_run_id=run,
            logical_request_digest=logical_digest,
        )
        if stage == "scene_hook":
            assert hook_call_id is not None
            return SceneHookRequest(
                key=key, logical=logical, rendered=None, hook_call_id=hook_call_id
            )
        return NodeAdapterRequest(key=key, logical=logical, rendered=None)

    def render(self, req: NodeAdapterRequest) -> NodeAdapterRequest:
        slot = self.registry.slots[req.key.stage, req.key.stage]
        if slot.renderer is None:
            return req
        try:
            rendered = revalidate(RenderedRequest, slot.renderer.render(req.logical))
            if (
                rendered.logical_request_digest != req.key.logical_request_digest
                or rendered.renderer_ref != slot.descriptor.renderer_ref
            ):
                raise ValueError("renderer identity")
        except ObservationPromptError as exc:
            raise CallFailure("N04_UNMAPPED_PROMPT", details=exc.details) from exc
        except Exception as exc:
            raise CallFailure("INVALID_RENDERER_RESPONSE") from exc
        return NodeAdapterRequest(key=req.key, logical=req.logical, rendered=rendered)

    def capacity(self, req: NodeAdapterRequest) -> CapacityPreflightRecord:
        config = self.manifest.graph.execution_config
        stage = req.key.stage
        assert stage in ("n04", "n06") and req.rendered is not None
        assert not isinstance(req.logical.payload, CompactObservationInput)
        visual = (
            req.logical.payload.visual if req.logical.payload.stage == "n04" else None
        )
        return CapacityPreflightRecord(
            stage=stage,
            image_execution_id=self.image.image_execution_id,
            execution_config_digest=self.manifest.execution_config_digest,
            logical_request_digest=req.key.logical_request_digest,
            estimated_bytes=len(req.rendered.text.encode("utf-8"))
            + (len(visual.overlay_svg.encode("utf-8")) if visual else 0),
            observation_visual=visual,
            limit_bytes=config.n04_capacity_bytes
            if stage == "n04"
            else config.n06_capacity_bytes,
        )

    async def _invoke(self, req: NodeAdapterRequest) -> object:
        p = req.logical.payload
        if p.stage == "n05":
            adapter = self.registry.slots["n05", p.entry.tool_ref.asset_id].adapter
            return await cast(ToolAdapter, adapter).execute(req)
        if p.stage == "scene_hook":
            assert isinstance(req, SceneHookRequest)
            adapter = self.registry.slots["hook", p.hook.hook_id].adapter
            return await cast(SceneHookAdapter, adapter).execute(req)
        adapter = self.registry.slots[p.stage, p.stage].adapter
        if p.stage == "n01":
            return await cast(QualityAdapter, adapter).assess(req)
        if p.stage == "n02":
            return await cast(TriggerAdapter, adapter).select(req)
        if p.stage == "n03":
            return await cast(GroundingAdapter, adapter).ground(req)
        if p.stage == "n04":
            return await cast(ObservationAdapter, adapter).observe(req)
        return await cast(JEVAdapter, adapter).invoke(req)

    async def call(self, req: NodeAdapterRequest, kind: type[Reply]) -> Reply:
        if isinstance(self.archive, DurableExecutionArchive):
            self.archive.start_call(req.key)
        closed = False
        received_wire: bytes | None = None

        async def receive() -> Reply:
            nonlocal received_wire
            raw = await self._invoke(req)
            data = field_data(raw)
            # Keep the untrusted transport bytes addressable, outside canonical facts.
            try:
                wire = canonical_bytes(data)
            except (TypeError, ValueError):
                wire = None
            received_wire = wire
            if wire is not None and not closed:
                self.archive.record_operations(req.key, None, late=False, raw=wire)
            if isinstance(data, dict) and "failure" in data:
                failure = revalidate(AdapterFailure, data)
                if failure.key != req.key:
                    raise CallFailure("RESPONSE_IDENTITY_MISMATCH")
                if not closed:
                    self.archive.record_operations(
                        req.key, failure.operations, late=False
                    )
                raise CallFailure(failure.failure, retryable=failure.retryable)
            reply = revalidate(kind, data)
            if reply.key != req.key:
                raise CallFailure("RESPONSE_IDENTITY_MISMATCH")
            return reply

        pending = asyncio.create_task(receive())

        def late(task: asyncio.Task[Reply]) -> None:
            try:
                value = task.result()
            except (Exception, asyncio.CancelledError):
                self.archive.record_operations(
                    req.key, None, late=True, raw=received_wire
                )
            else:
                wire = (
                    value.raw_text.encode()
                    if isinstance(value, WireReply)
                    else received_wire
                )
                self.archive.record_operations(
                    req.key, value.operations, late=True, raw=wire
                )

        try:
            done, _ = await asyncio.wait(
                {pending},
                timeout=self.manifest.graph.execution_config.timeout_ms / 1000,
            )
        except asyncio.CancelledError:
            closed = True
            pending.cancel()
            pending.add_done_callback(late)
            raise
        if not done:
            closed = True
            pending.add_done_callback(late)
            pending.cancel()
            raise CallFailure("timeout", retryable=True)
        try:
            reply = pending.result()
        except CallFailure:
            raise
        except TimeoutError as exc:
            raise CallFailure("timeout", retryable=True) from exc
        except (ValueError, TypeError) as exc:
            raise CallFailure("INVALID_ADAPTER_RESPONSE") from exc
        except Exception as exc:
            raise CallFailure("request_failed", retryable=True) from exc
        self.archive.record_operations(req.key, reply.operations, late=False)
        return reply
