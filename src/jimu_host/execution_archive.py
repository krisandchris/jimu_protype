"""Local, execution-scoped implementation of the runtime archive port."""

import asyncio
import fcntl
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import (
    AbstractAsyncContextManager,
    asynccontextmanager,
    closing,
    contextmanager,
)
from pathlib import Path
from typing import TypeVar
from uuid import uuid4

from jimu.contracts import (
    ArchiveReceipt,
    DeliveryCheckpoint,
    DeliverySeal,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    ImageObjectRuleResult,
    N01TechnicalFailure,
    OperationalMetadata,
    PendingCallKey,
    PublishedDelivery,
    StrictModel,
    TargetASTExecution,
)
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.runtime.adapters import ArchiveConflict

from .physical import PhysicalArchive, byte_digest, read_object

_Result = ImageObjectRuleResult | ImageInferenceResult | ImageExecutionProtocolFailure
ExecutionResult = _Result | N01TechnicalFailure
_Model = TypeVar("_Model", bound=StrictModel)


class Operation(StrictModel):
    key: PendingCallKey
    metadata: OperationalMetadata | None
    late: bool
    raw_ref: str | None


class StoredResult(StrictModel):
    value: ExecutionResult


class PersistentExecutionArchive:
    """One scope per execution ID. SQLite commits survive worker exit."""

    def __init__(self, root: Path, execution_id: str) -> None:
        self._image = execution_id
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._directory = root / digest(execution_id)[7:]
        self._directory.mkdir(mode=0o700, exist_ok=True)
        self.physical = PhysicalArchive(self._directory / "physical")
        self._path = self._directory / "archive.sqlite"
        with self.transaction(write=True) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS records ("
                "kind TEXT, key TEXT, body BLOB NOT NULL, PRIMARY KEY(kind, key))"
            )
            db.execute("CREATE TABLE IF NOT EXISTS operations (body BLOB NOT NULL)")
            db.execute(
                "INSERT OR IGNORE INTO records VALUES ('identity', '', ?)",
                (("execution:" + uuid4().hex).encode(),),
            )
            identity = self.read_row(db, "identity")
            assert identity is not None
            self._identity = identity.decode()

    @property
    def logical_archive_id(self) -> str:
        return self._identity

    @contextmanager
    def transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self._path)) as db, db:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def read_row(db: sqlite3.Connection, kind: str, key: str = "") -> bytes | None:
        row = db.execute(
            "SELECT body FROM records WHERE kind=? AND key=?", (kind, key)
        ).fetchone()
        return bytes(row[0]) if row is not None else None

    @staticmethod
    def write_once(
        db: sqlite3.Connection, kind: str, body: bytes, key: str = ""
    ) -> None:
        db.execute("INSERT OR IGNORE INTO records VALUES (?,?,?)", (kind, key, body))
        if PersistentExecutionArchive.read_row(db, kind, key) != body:
            raise ArchiveConflict(f"{kind} differs from the committed row")

    @staticmethod
    def decode(model: type[_Model], body: bytes) -> _Model:
        row = model.model_validate_json(body)
        if canonical_bytes(row) != body:
            raise ArchiveConflict("noncanonical archive row")
        return row

    def read_model(
        self, model: type[_Model], kind: str, key: str = ""
    ) -> _Model | None:
        with self.transaction() as db:
            body = self.read_row(db, kind, key)
        return self.decode(model, body) if body is not None else None

    def check_image(self, image: str) -> None:
        if image != self._image:
            raise ArchiveConflict("foreign execution identity")

    @asynccontextmanager
    async def _guard(self, name: str) -> AsyncIterator[None]:
        with (self._directory / name).open("ab") as lock:
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    await asyncio.sleep(0.05)
                else:
                    break
            yield

    def task_guard(self) -> AbstractAsyncContextManager[None]:
        return self._guard("task.lock")

    def delivery_guard(self, ref: str) -> AbstractAsyncContextManager[None]:
        self.check_image(ref)
        return self._guard("delivery.lock")

    async def claim_execution(self, image: str, request_digest: str) -> bool:
        self.check_image(image)
        with self.transaction(write=True) as db:
            if self.read_row(db, "claim") or self.read_row(db, "seal"):
                return False
            self.write_once(db, "claim", request_digest.encode())
        return True

    def reset_unstarted_claim(self) -> None:
        with self.transaction(write=True) as db:
            if db.execute(
                "SELECT 1 FROM records WHERE kind IN ('call', 'seal') LIMIT 1"
            ).fetchone():
                raise ArchiveConflict(
                    "execution has already crossed a dispatch boundary"
                )
            db.execute("DELETE FROM records WHERE kind='claim'")

    def start_call(self, key: PendingCallKey) -> None:
        self.check_image(key.image_execution_id)
        with self.transaction(write=True) as db:
            db.execute(
                "INSERT INTO records VALUES ('call', ?, ?)",
                (
                    digest(key),
                    canonical_bytes(key),
                ),
            )

    def _calls(self, db: sqlite3.Connection) -> list[PendingCallKey]:
        calls = []
        for ref, body in db.execute(
            "SELECT key, body FROM records WHERE kind='call' ORDER BY rowid"
        ):
            key = self.decode(PendingCallKey, bytes(body))
            self.check_image(key.image_execution_id)
            if digest(key) != ref:
                raise ArchiveConflict("dispatch journal key digest mismatch")
            calls.append(key)
        return calls

    def calls(self) -> list[PendingCallKey]:
        with self.transaction() as db:
            return self._calls(db)

    def _save_seal(self, db: sqlite3.Connection, seal: DeliverySeal) -> None:
        self.check_image(seal.image_execution_id)
        if seal.logical_archive_id != self.logical_archive_id:
            raise ArchiveConflict("foreign logical archive")
        self.write_once(db, "seal", canonical_bytes(seal))

    async def save_delivery_seal(self, seal: DeliverySeal) -> None:
        with self.transaction(write=True) as db:
            self._save_seal(db, seal)

    async def save_recovery_point(
        self, seal: DeliverySeal, checkpoint: DeliveryCheckpoint
    ) -> None:
        if checkpoint.delivery_seal_digest != seal.seal_digest:
            raise ArchiveConflict("checkpoint differs from seal")
        with self.transaction(write=True) as db:
            self._save_seal(db, seal)
            self.write_once(
                db, "checkpoint", canonical_bytes(checkpoint), checkpoint.checkpoint_ref
            )
            self.write_once(db, "recovery", checkpoint.checkpoint_ref.encode())
            self._confirm(db, seal, checkpoint.archive.receipts)

    async def load_delivery_seal(self, image: str) -> DeliverySeal | None:
        self.check_image(image)
        return self.read_model(DeliverySeal, "seal")

    def recovery(self) -> str | None:
        with self.transaction() as db:
            row = self.read_row(db, "recovery")
        return row.decode() if row else None

    async def save_checkpoint(self, checkpoint: DeliveryCheckpoint) -> None:
        self.check_image(checkpoint.image.image_execution_id)
        with self.transaction(write=True) as db:
            self.write_once(
                db, "checkpoint", canonical_bytes(checkpoint), checkpoint.checkpoint_ref
            )

    async def load_checkpoint(self, ref: str) -> DeliveryCheckpoint:
        row = self.read_model(DeliveryCheckpoint, "checkpoint", ref)
        if row is None:
            raise KeyError(ref)
        return row

    def _receipt(self, target: str, artifact: TargetASTExecution) -> ArchiveReceipt:
        if (
            artifact.summary.image_execution_id,
            artifact.summary.target_instance_id,
        ) != (self._image, target):
            raise ArchiveConflict("foreign AST")
        return ArchiveReceipt(
            logical_archive_id=self.logical_archive_id,
            image_execution_id=self._image,
            target_instance_id=target,
            content_digest=digest(artifact),
            receipt_ref=ArchiveReceipt.identity(
                self.logical_archive_id, self._image, target
            ),
        )

    async def stage_ast(self, artifact: TargetASTExecution) -> None:
        self.check_image(artifact.summary.image_execution_id)
        self.put_wire(canonical_bytes(artifact))

    async def put_ast(
        self, key: tuple[str, str], artifact: TargetASTExecution
    ) -> ArchiveReceipt:
        image, target = key
        self.check_image(image)
        data = canonical_bytes(artifact)
        receipt = self._receipt(target, self.decode(TargetASTExecution, data))
        with self.transaction(write=True) as db:
            body = self.read_row(db, "seal")
            if body is not None and (target, receipt.content_digest) not in {
                (row.target_instance_id, row.content_digest)
                for row in self.decode(DeliverySeal, body).expected_asts
            }:
                raise ArchiveConflict("AST differs from delivery seal")
            existing = self.read_row(db, "ast", target)
            if existing is not None and existing != data:
                raise ArchiveConflict(stored_digest=byte_digest(existing))
            self.write_once(db, "ast", data, target)
        self.put_wire(data)
        return receipt

    async def get_ast(
        self, key: tuple[str, str]
    ) -> tuple[ArchiveReceipt, TargetASTExecution] | None:
        image, target = key
        self.check_image(image)
        row = self.read_model(TargetASTExecution, "ast", target)
        return (self._receipt(target, row), row) if row is not None else None

    async def confirm_receipts(
        self, image: str, receipts: list[ArchiveReceipt]
    ) -> None:
        seal = await self.load_delivery_seal(image)
        if seal is None:
            raise ArchiveConflict("delivery seal missing")
        with self.transaction(write=True) as db:
            self._confirm(db, seal, receipts)

    def _confirm(
        self, db: sqlite3.Connection, seal: DeliverySeal, receipts: list[ArchiveReceipt]
    ) -> None:
        expected = {a.target_instance_id: a.content_digest for a in seal.expected_asts}
        for receipt in receipts:
            target = receipt.target_instance_id
            row = self.read_row(db, "ast", target)
            if (
                row is None
                or self._receipt(target, self.decode(TargetASTExecution, row))
                != receipt
                or expected.get(target) != receipt.content_digest
            ):
                raise ArchiveConflict("invalid AST confirmation")
            self.write_once(db, "receipt", canonical_bytes(receipt), target)

    async def confirmed_receipts(self, image: str) -> list[ArchiveReceipt]:
        self.check_image(image)
        with self.transaction() as db:
            return [
                self.decode(ArchiveReceipt, bytes(row[0]))
                for row in db.execute(
                    "SELECT body FROM records WHERE kind='receipt' ORDER BY key"
                )
            ]

    async def publication(self, image: str) -> PublishedDelivery | None:
        self.check_image(image)
        return self.read_model(PublishedDelivery, "publication")

    async def seal_delivery(
        self, publication: PublishedDelivery, result: _Result
    ) -> None:
        image = publication.image_execution_id
        seal = await self.load_delivery_seal(image)
        if seal is None or (
            publication.logical_archive_id,
            publication.deployment_digest,
            publication.delivery_seal_digest,
            publication.result_digest,
            result.image_execution_id,
        ) != (
            self.logical_archive_id,
            seal.deployment_digest,
            seal.seal_digest,
            digest(result),
            image,
        ):
            raise ArchiveConflict("publication differs from original delivery")
        with self.transaction(write=True) as db:
            self.write_once(db, "publication", canonical_bytes(publication))
            self.write_once(
                db, "published_body", canonical_bytes(StoredResult(value=result))
            )

    async def delivered(self, ref: str) -> _Result | None:
        self.check_image(ref)
        row = self.read_model(StoredResult, "published_body")
        if row is None:
            return None
        if isinstance(row.value, N01TechnicalFailure):
            raise ArchiveConflict("invalid publication kind")
        return row.value

    def put_wire(self, data: bytes) -> str:
        return self.physical.put(data)

    def get_wire(self, ref: str) -> bytes | None:
        try:
            return self.physical.read(ref)
        except FileNotFoundError:
            return None

    def record_operations(
        self,
        key: PendingCallKey,
        metadata: OperationalMetadata | None,
        *,
        late: bool,
        raw: bytes | None = None,
    ) -> None:
        self.check_image(key.image_execution_id)
        with self.transaction(write=True) as db:
            if self.read_row(db, "call", digest(key)) != canonical_bytes(key):
                raise ArchiveConflict("operation has no registered dispatch")
            row = Operation(
                key=key,
                metadata=metadata,
                late=late,
                raw_ref=self.put_wire(raw) if raw is not None else None,
            )
            db.execute("INSERT INTO operations VALUES (?)", (canonical_bytes(row),))

    def journal(self) -> tuple[list[PendingCallKey], list[Operation]]:
        with self.transaction() as db:
            db.execute("BEGIN")
            calls = self._calls(db)
            rows = [
                self.decode(Operation, bytes(row[0]))
                for row in db.execute("SELECT body FROM operations ORDER BY rowid")
            ]
        registered = {canonical_bytes(key) for key in calls}
        if any(canonical_bytes(row.key) not in registered for row in rows):
            raise ArchiveConflict("operation has no registered dispatch")
        return calls, [
            row
            if self._verified_operation_wire(row)
            else row.model_copy(update={"raw_ref": None})
            for row in rows
        ]

    def operations(self) -> list[Operation]:
        return self.journal()[1]

    def _verified_operation_wire(self, row: Operation) -> bool:
        if row.raw_ref is None:
            return True
        raw = self.physical.read(row.raw_ref)
        try:
            # Legacy writes may contain unvalidated replies or plain late wire.
            # Keep those bytes in storage without authorizing them from this row.
            envelope = read_object(raw)
            key = PendingCallKey.model_validate_json(canonical_bytes(envelope["key"]))
        except (ValueError, TypeError, KeyError):
            return False
        return key == row.key
