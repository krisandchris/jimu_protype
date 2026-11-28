"""Host-supplied asynchronous ports. The kernel owns dispatch identity and timeouts."""

from collections.abc import Iterable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol, runtime_checkable

from jimu.contracts import (
    AdapterFailure,
    ArchiveReceipt,
    DeliveryCheckpoint,
    DeliverySeal,
    GroundingReply,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    LogicalNodeRequest,
    NodeAdapterBinding,
    NodeAdapterRequest,
    OperationalMetadata,
    PendingCallKey,
    PublishedDelivery,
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
    @property
    def logical_archive_id(self) -> str: ...
    async def claim_execution(self, image: str, request_digest: str) -> bool:
        """Atomically claim a new execution identity for this logical archive."""
        ...

    async def save_delivery_seal(self, seal: DeliverySeal) -> None: ...
    async def load_delivery_seal(self, image: str) -> DeliverySeal | None: ...
    async def confirm_receipts(
        self, image: str, receipts: list[ArchiveReceipt]
    ) -> None: ...
    async def confirmed_receipts(self, image: str) -> list[ArchiveReceipt]: ...
    async def publication(self, image: str) -> PublishedDelivery | None: ...
    async def stage_ast(self, artifact: TargetASTExecution) -> None: ...
    def delivery_guard(self, ref: str) -> AbstractAsyncContextManager[None]: ...
    async def put_ast(
        self, key: tuple[str, str], artifact: TargetASTExecution
    ) -> ArchiveReceipt: ...
    async def get_ast(
        self, key: tuple[str, str]
    ) -> tuple[ArchiveReceipt, TargetASTExecution] | None:
        """Read the row atomically, verifying the stored canonical bytes and digest."""
        ...

    async def save_checkpoint(self, checkpoint: DeliveryCheckpoint) -> None: ...
    async def load_checkpoint(self, ref: str) -> DeliveryCheckpoint: ...
    async def delivered(
        self, ref: str
    ) -> ImageInferenceResult | ImageExecutionProtocolFailure | None: ...
    async def seal_delivery(
        self,
        publication: PublishedDelivery,
        result: ImageInferenceResult | ImageExecutionProtocolFailure,
    ) -> None: ...
    def put_wire(self, data: bytes) -> str: ...
    def get_wire(self, ref: str) -> bytes | None:
        """Read the exact committed bytes at a content address."""
        ...

    def record_operations(
        self,
        key: PendingCallKey,
        metadata: OperationalMetadata | None,
        *,
        late: bool,
        raw: bytes | None = None,
    ) -> None: ...


@runtime_checkable
class DurableExecutionArchive(Protocol):
    """Commit recovery evidence before continuing past a crash boundary."""

    def start_call(self, key: PendingCallKey) -> None: ...

    async def save_recovery_point(
        self, seal: DeliverySeal, checkpoint: DeliveryCheckpoint
    ) -> None: ...
