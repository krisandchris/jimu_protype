"""Reference in-memory implementation of the atomic execution archive contract."""

import asyncio
import hashlib
from collections import defaultdict
from contextlib import AbstractAsyncContextManager

from jimu.contracts import (
    ArchiveReceipt,
    DeliveryCheckpoint,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    OperationalMetadata,
    PendingCallKey,
    TargetASTExecution,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest

from .adapters import ArchiveConflict, ExecutionArchive


async def transfer_ast(
    archive: ExecutionArchive, artifact: TargetASTExecution, *, recover: bool = False
) -> ArchiveReceipt:
    key = (artifact.summary.image_execution_id, artifact.summary.target_instance_id)
    expected = digest(artifact)
    prior = await archive.get_ast(key) if recover else None
    if prior is None:
        receipt = revalidate(ArchiveReceipt, await archive.put_ast(key, artifact))
        stored = await archive.get_ast(key)
    else:
        receipt, _ = prior
        stored = prior
    if stored is None:
        raise OSError("missing archive receipt")
    original, restored = stored
    original = revalidate(ArchiveReceipt, original)
    restored = revalidate(TargetASTExecution, restored)
    if (
        (original.image_execution_id, original.target_instance_id) != key
        or original != receipt
        or original.content_digest != expected
        or canonical_bytes(restored) != canonical_bytes(artifact)
    ):
        raise ArchiveConflict(stored_digest=digest(restored))
    return original


class MemoryExecutionArchive:
    """Atomic key operations contain no await. One archive belongs to one event loop."""

    def __init__(self) -> None:
        self._rows: dict[tuple[str, str], tuple[ArchiveReceipt, bytes]] = {}
        self._checkpoints: dict[str, str] = {}
        self._delivered: dict[
            str, ImageInferenceResult | ImageExecutionProtocolFailure
        ] = {}
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._staged: dict[str, bytes] = {}
        self.wires: dict[str, bytes] = {}
        self.operations: list[
            tuple[PendingCallKey, OperationalMetadata | None, bool, str | None]
        ] = []

    def put_wire(self, data: bytes) -> str:
        ref = "sha256:" + hashlib.sha256(data).hexdigest()
        self.wires[ref] = data
        return ref

    def record_operations(
        self,
        key: PendingCallKey,
        metadata: OperationalMetadata | None,
        *,
        late: bool,
        raw: bytes | None = None,
    ) -> None:
        self.operations.append(
            (key, metadata, late, self.put_wire(raw) if raw is not None else None)
        )

    async def stage_ast(self, artifact: TargetASTExecution) -> None:
        self._staged[digest(artifact)] = canonical_bytes(artifact)

    async def put_ast(
        self, key: tuple[str, str], artifact: TargetASTExecution
    ) -> ArchiveReceipt:
        artifact = revalidate(TargetASTExecution, artifact)
        if key != (
            artifact.summary.image_execution_id,
            artifact.summary.target_instance_id,
        ):
            raise ArchiveConflict("ARCHIVE_CONFLICT")
        data = canonical_bytes(artifact)
        row = self._rows.get(key)
        if row is not None:
            if row[1] != data:
                raise ArchiveConflict(stored_digest=row[0].content_digest)
            return row[0]
        receipt = ArchiveReceipt(
            image_execution_id=key[0],
            target_instance_id=key[1],
            content_digest=digest(artifact),
            receipt_ref="ast-receipt:" + digest(["M3.1/ast-receipt/1", *key]),
        )
        self._rows[key] = (receipt, data)
        return receipt

    async def get_ast(
        self, key: tuple[str, str]
    ) -> tuple[ArchiveReceipt, TargetASTExecution] | None:
        row = self._rows.get(key)
        return (row[0], TargetASTExecution.model_validate_json(row[1])) if row else None

    async def save_checkpoint(self, checkpoint: DeliveryCheckpoint) -> None:
        self._checkpoints[checkpoint.checkpoint_ref] = checkpoint.model_dump_json()

    async def load_checkpoint(self, ref: str) -> DeliveryCheckpoint:
        return DeliveryCheckpoint.model_validate_json(self._checkpoints[ref])

    def delivery_guard(self, ref: str) -> AbstractAsyncContextManager[None]:
        return self._locks[ref]

    async def delivered(
        self, ref: str
    ) -> ImageInferenceResult | ImageExecutionProtocolFailure | None:
        return self._delivered.get(ref)

    async def seal_delivery(
        self, ref: str, result: ImageInferenceResult | ImageExecutionProtocolFailure
    ) -> None:
        if self._delivered.setdefault(ref, result) != result:
            raise ArchiveConflict("ARCHIVE_CONFLICT")
