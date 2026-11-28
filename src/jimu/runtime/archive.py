"""Reference in-memory implementation of the atomic execution archive contract."""

import asyncio
import hashlib
from collections import defaultdict
from contextlib import AbstractAsyncContextManager

from jimu.contracts import (
    ArchiveReceipt,
    DeliveryCheckpoint,
    DeliverySeal,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    OperationalMetadata,
    PendingCallKey,
    PublishedDelivery,
    TargetASTExecution,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest

from .adapters import ArchiveConflict, ExecutionArchive


def check_stored_ast(
    archive_id: str,
    receipt: ArchiveReceipt,
    artifact: TargetASTExecution,
    stored: tuple[ArchiveReceipt, TargetASTExecution] | None,
) -> ArchiveReceipt:
    if stored is None:
        raise OSError("confirmed AST missing from archive")
    original = revalidate(ArchiveReceipt, stored[0])
    restored = revalidate(TargetASTExecution, stored[1])
    expected = revalidate(ArchiveReceipt, receipt)
    if (
        original != expected
        or original.logical_archive_id != archive_id
        or (original.image_execution_id, original.target_instance_id)
        != (artifact.summary.image_execution_id, artifact.summary.target_instance_id)
        or original.content_digest != digest(artifact)
        or canonical_bytes(restored) != canonical_bytes(artifact)
    ):
        raise ArchiveConflict(stored_digest=digest(restored))
    return original


async def transfer_ast(
    archive: ExecutionArchive, artifact: TargetASTExecution, *, recover: bool = False
) -> ArchiveReceipt:
    key = (artifact.summary.image_execution_id, artifact.summary.target_instance_id)
    stored = await archive.get_ast(key) if recover else None
    if stored is None:
        receipt = await archive.put_ast(key, artifact)
        stored = await archive.get_ast(key)
    else:
        receipt = stored[0]
    return check_stored_ast(archive.logical_archive_id, receipt, artifact, stored)


class MemoryExecutionArchive:
    """Atomic key operations contain no await. One archive belongs to one event loop."""

    def __init__(self, logical_archive_id: str) -> None:
        if not logical_archive_id:
            raise ValueError("a logical archive identity is required")
        self._logical_archive_id = logical_archive_id
        self._executions: dict[str, str] = {}
        self._seals: dict[str, DeliverySeal] = {}
        self._confirmed: dict[str, dict[str, ArchiveReceipt]] = {}
        self._publications: dict[str, PublishedDelivery] = {}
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

    @property
    def logical_archive_id(self) -> str:
        return self._logical_archive_id

    async def claim_execution(self, image: str, request_digest: str) -> bool:
        if image in self._executions or image in self._seals:
            return False
        self._executions[image] = request_digest
        return True

    async def save_delivery_seal(self, seal: DeliverySeal) -> None:
        checked = revalidate(DeliverySeal, seal)
        if checked.logical_archive_id != self.logical_archive_id:
            raise ArchiveConflict("foreign logical archive")
        if self._seals.setdefault(checked.image_execution_id, checked) != checked:
            raise ArchiveConflict("DELIVERY_SEAL_CONFLICT")

    async def load_delivery_seal(self, image: str) -> DeliverySeal | None:
        return self._seals.get(image)

    async def confirm_receipts(
        self, image: str, receipts: list[ArchiveReceipt]
    ) -> None:
        seal = self._seals[image]
        expected = {a.target_instance_id: a.content_digest for a in seal.expected_asts}
        progress = self._confirmed.get(image, {}).copy()
        for row in receipts:
            receipt = revalidate(ArchiveReceipt, row)
            target = receipt.target_instance_id
            if (
                receipt.logical_archive_id,
                receipt.image_execution_id,
                receipt.content_digest,
            ) != (
                self.logical_archive_id,
                image,
                expected.get(target),
            ) or progress.setdefault(target, receipt) != receipt:
                raise ArchiveConflict("invalid confirmation")
        self._confirmed[image] = progress

    async def confirmed_receipts(self, image: str) -> list[ArchiveReceipt]:
        rows = self._confirmed.get(image, {})
        return [rows[t] for t in sorted(rows)]

    async def publication(self, image: str) -> PublishedDelivery | None:
        return self._publications.get(image)

    def put_wire(self, data: bytes) -> str:
        ref = "sha256:" + hashlib.sha256(data).hexdigest()
        self.wires[ref] = data
        return ref

    def get_wire(self, ref: str) -> bytes | None:
        return self.wires.get(ref)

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
        content_digest = "sha256:" + hashlib.sha256(data).hexdigest()
        seal = self._seals.get(key[0])
        if seal is not None and (key[1], content_digest) not in {
            (a.target_instance_id, a.content_digest) for a in seal.expected_asts
        }:
            raise ArchiveConflict("AST differs from the existing delivery seal")
        receipt = ArchiveReceipt(
            logical_archive_id=self.logical_archive_id,
            image_execution_id=key[0],
            target_instance_id=key[1],
            content_digest=content_digest,
            receipt_ref=ArchiveReceipt.identity(self.logical_archive_id, *key),
        )
        self._rows[key] = (receipt, data)
        return receipt

    async def get_ast(
        self, key: tuple[str, str]
    ) -> tuple[ArchiveReceipt, TargetASTExecution] | None:
        row = self._rows.get(key)
        if row is None:
            return None
        receipt, data = row
        actual = "sha256:" + hashlib.sha256(data).hexdigest()
        if actual != receipt.content_digest:
            raise ArchiveConflict(stored_digest=actual)
        artifact = TargetASTExecution.model_validate_json(data)
        if canonical_bytes(artifact) != data:
            raise ArchiveConflict("stored AST is not canonical", stored_digest=actual)
        return receipt, artifact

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
        self,
        publication: PublishedDelivery,
        result: ImageInferenceResult | ImageExecutionProtocolFailure,
    ) -> None:
        marker = revalidate(PublishedDelivery, publication)
        image = marker.image_execution_id
        original = self._seals[image]
        if (
            marker.logical_archive_id != self.logical_archive_id
            or marker.deployment_digest != original.deployment_digest
            or marker.delivery_seal_digest != original.seal_digest
            or result.image_execution_id != image
            or marker.result_digest != digest(result)
            or self._publications.get(image, marker) != marker
        ):
            raise ArchiveConflict("published delivery conflict")
        # One atomic update in this event loop, including the cached body.
        self._publications[image] = marker
        self._delivered[image] = result
