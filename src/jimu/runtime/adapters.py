"""Host-supplied asynchronous ports. The kernel owns dispatch identity and timeouts."""

from collections.abc import Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from jimu.contracts import (
    AdapterFailure,
    ArchiveReceipt,
    DeliveryCheckpoint,
    GroundingReply,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    LogicalNodeRequest,
    NodeAdapterBinding,
    NodeAdapterRequest,
    OperationalMetadata,
    PendingCallKey,
    QualityReply,
    RenderedRequest,
    SceneHookReply,
    SceneHookRequest,
    TargetASTExecution,
    ToolReply,
    TriggerReply,
    WireReply,
)
from jimu.contracts.base import AssetVersionRef, revalidate


class QualityAdapter(Protocol):
    async def assess(
        self, request: NodeAdapterRequest
    ) -> QualityReply | AdapterFailure: ...


class TriggerAdapter(Protocol):
    async def select(
        self, request: NodeAdapterRequest
    ) -> TriggerReply | AdapterFailure: ...


class GroundingAdapter(Protocol):
    async def ground(
        self, request: NodeAdapterRequest
    ) -> GroundingReply | AdapterFailure: ...


class ObservationAdapter(Protocol):
    async def observe(
        self, request: NodeAdapterRequest
    ) -> WireReply | AdapterFailure: ...


class ToolAdapter(Protocol):
    async def execute(
        self, request: NodeAdapterRequest
    ) -> ToolReply | AdapterFailure: ...


class JEVAdapter(Protocol):
    async def invoke(
        self, request: NodeAdapterRequest
    ) -> WireReply | AdapterFailure: ...


class SceneHookAdapter(Protocol):
    async def execute(
        self, request: SceneHookRequest
    ) -> SceneHookReply | AdapterFailure: ...


class RequestRenderer(Protocol):
    @property
    def revision(self) -> AssetVersionRef: ...
    def render(self, request: LogicalNodeRequest) -> RenderedRequest: ...


@dataclass(frozen=True)
class InstalledSlot:
    """Host attestation for the resolved adapter, model, renderer and artifact."""

    descriptor: NodeAdapterBinding
    adapter: object
    renderer: RequestRenderer | None = None


@dataclass(frozen=True, init=False)
class AdapterRegistry:
    registry_id: str
    revision: str
    slots: MappingProxyType[tuple[str, str], InstalledSlot]

    def __init__(
        self, registry_id: str, revision: str, installations: Iterable[InstalledSlot]
    ):
        slots = {}
        for slot in installations:
            descriptor = revalidate(NodeAdapterBinding, slot.descriptor)
            if descriptor.key in slots:
                raise ValueError("ambiguous installed slot")
            slots[descriptor.key] = InstalledSlot(
                descriptor, slot.adapter, slot.renderer
            )
        object.__setattr__(self, "registry_id", registry_id)
        object.__setattr__(self, "revision", revision)
        object.__setattr__(self, "slots", MappingProxyType(slots))


class ArchiveConflict(ValueError):
    """The primary key is occupied by different canonical content."""

    def __init__(
        self, message: str = "ARCHIVE_CONFLICT", *, stored_digest: str | None = None
    ) -> None:
        super().__init__(message)
        self.stored_digest = stored_digest


class ExecutionArchive(Protocol):
    async def stage_ast(self, artifact: TargetASTExecution) -> None: ...
    def delivery_guard(self, ref: str) -> AbstractAsyncContextManager[None]: ...
    async def put_ast(
        self, key: tuple[str, str], artifact: TargetASTExecution
    ) -> ArchiveReceipt: ...
    async def get_ast(
        self, key: tuple[str, str]
    ) -> tuple[ArchiveReceipt, TargetASTExecution] | None: ...
    async def save_checkpoint(self, checkpoint: DeliveryCheckpoint) -> None: ...
    async def load_checkpoint(self, ref: str) -> DeliveryCheckpoint: ...
    async def delivered(
        self, ref: str
    ) -> ImageInferenceResult | ImageExecutionProtocolFailure | None: ...
    async def seal_delivery(
        self, ref: str, result: ImageInferenceResult | ImageExecutionProtocolFailure
    ) -> None: ...
    def put_wire(self, data: bytes) -> str: ...
    def record_operations(
        self,
        key: PendingCallKey,
        metadata: OperationalMetadata | None,
        *,
        late: bool,
        raw: bytes | None = None,
    ) -> None: ...
