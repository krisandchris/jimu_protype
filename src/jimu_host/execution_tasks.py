"""Submit an image to a registered deployment and inspect its durable archive."""

import base64
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from jimu.contracts import (
    ArchiveReceipt,
    BoundDeployment,
    CompiledBundle,
    DeliverySeal,
    ImageExecutionInput,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    ImageObjectRuleResult,
    LogicalNodeRequest,
    N01TaskContext,
    N01TechnicalFailure,
    PendingCallKey,
    StrictModel,
    TargetASTExecution,
)
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.runtime.adapters import AdapterRegistry, ArchiveConflict
from jimu.runtime.delivery import read_published_delivery, resume_delivery
from jimu.runtime.orchestrator import run_image

from .deployment_registry import DeploymentRegistry, DeploymentTrace
from .execution_archive import ExecutionResult, Operation, PersistentExecutionArchive
from .physical import LocalModelExchange, PhysicalArchive, PhysicalExchange, byte_digest

Installer = Callable[
    [CompiledBundle, PhysicalArchive, ImageExecutionInput],
    AbstractContextManager[AdapterRegistry],
]


class TaskError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class TaskIdentity(StrictModel):
    execution_id: Identifier
    deployment_digest: Digest
    image_digest: Digest
    image_ref: Identifier
    context: N01TaskContext | None


class TaskAdmission(StrictModel):
    task: TaskIdentity
    requested_build_digest: Digest | None
    sources: list[DeploymentTrace]

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        attempts = [row.binding.attempt_digest for row in self.sources]
        if (
            not attempts
            or attempts != sorted(set(attempts))
            or any(
                row.binding.deployment_digest != self.task.deployment_digest
                or row.binding.outcome != self.sources[0].binding.outcome
                or (
                    self.requested_build_digest is not None
                    and row.build.build_digest != self.requested_build_digest
                )
                for row in self.sources
            )
        ):
            raise ValueError("task sources differ from deployment admission")
        return self


class TaskCompletion(StrictModel):
    result: (
        ImageObjectRuleResult
        | ImageInferenceResult
        | ImageExecutionProtocolFailure
        | (N01TechnicalFailure)
    )
    result_digest: Digest

    @model_validator(mode="after")
    def check_digest(self) -> Self:
        if self.result_digest != digest(self.result):
            raise ValueError("task result digest mismatch")
        return self


class TaskView(StrictModel):
    admission: TaskAdmission
    state: Literal[
        "completed",
        "awaiting_dispatch",
        "delivery_pending",
        "external_completion_unproven",
        "hook_completion_unproven",
    ]
    result: ExecutionResult | None
    seal: DeliverySeal | None
    recovery_ref: Identifier | None
    calls: list[PendingCallKey]
    operations: list[Operation]
    physical: list[LocalModelExchange | PhysicalExchange]
    receipts: list[ArchiveReceipt]
    ast: list[TargetASTExecution]


def _references(value: object, *, addresses: bool = False) -> set[str]:
    if isinstance(value, str) and addresses and value.startswith("sha256:"):
        return {value}
    if isinstance(value, dict):
        found = set()
        for name, item in value.items():
            found.update(
                _references(
                    item,
                    addresses=name.endswith(("_digest", "_digests", "_ref", "_refs")),
                )
            )
        return found
    if isinstance(value, list):
        return set().union(*(_references(item, addresses=addresses) for item in value))
    return set()


class ExecutionTasks:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _existing(self, execution_id: str) -> PersistentExecutionArchive:
        if not (self.root / digest(execution_id)[7:] / "archive.sqlite").is_file():
            raise TaskError("EXECUTION_NOT_FOUND", execution_id)
        return PersistentExecutionArchive(self.root, execution_id)

    @staticmethod
    def _admission(
        store: PersistentExecutionArchive, execution_id: str
    ) -> TaskAdmission:
        row = store.read_model(TaskAdmission, "admission")
        if row is None:
            raise TaskError("EXECUTION_NOT_FOUND", execution_id)
        if row.task.execution_id != execution_id:
            raise ArchiveConflict("foreign task admission")
        return row

    @staticmethod
    async def _completed(
        store: PersistentExecutionArchive, admission: TaskAdmission
    ) -> ExecutionResult | None:
        result = await ExecutionTasks._read_completed_record(store, admission)
        if result is not None:
            store.physical.read(admission.task.image_digest)
        return result

    @staticmethod
    async def _read_completed_record(
        store: PersistentExecutionArchive, admission: TaskAdmission
    ) -> ExecutionResult | None:
        """Verify the stored result and its seal independently of the image blob."""
        task = admission.task
        cached = store.read_model(TaskCompletion, "complete")
        recovery = store.recovery()
        seal = await store.load_delivery_seal(task.execution_id)
        if (recovery is None) != (seal is None):
            raise ArchiveConflict("incomplete recovery point")
        if seal is not None and seal.n06_raw_response_ref:
            store.physical.read(seal.n06_raw_response_ref)
        committed = (
            await read_published_delivery(task.execution_id, store, recovery)
            if recovery
            else None
        )
        if cached and recovery and cached.result != committed:
            raise ArchiveConflict("task completion disagrees with sealed delivery")
        result = cached.result if cached else committed
        if result is None:
            return None
        return ExecutionTasks._check_result_identity(store, admission, result)

    @staticmethod
    def _check_result_identity(
        store: PersistentExecutionArchive,
        admission: TaskAdmission,
        result: ExecutionResult,
    ) -> ExecutionResult:
        task = admission.task
        if result.image_execution_id != task.execution_id:
            raise ArchiveConflict("foreign task result")
        if isinstance(result, N01TechnicalFailure):
            if result.deployment_digest != task.deployment_digest:
                raise ArchiveConflict("foreign deployment in N01 failure")
        else:
            trace = result.archive
            if (
                isinstance(result, ImageExecutionProtocolFailure)
                and result.sealed_inference
            ):
                trace = result.sealed_inference.archive
            if trace and (
                trace.image_input_digest != task.image_digest
                or trace.image_ref != task.image_ref
                or trace.bound != admission.sources[0].binding.outcome
                or trace.deployment_digest != task.deployment_digest
                or trace.logical_archive_id != store.logical_archive_id
                or getattr(trace, "n01_context", None) != task.context
            ):
                raise ArchiveConflict("result differs from task admission")
        return result

    async def run(
        self,
        ledger: DeploymentRegistry | Path,
        installer: Installer,
        *,
        deployment_digest: str,
        execution_id: str,
        image: bytes,
        image_ref: str,
        context: N01TaskContext | None = None,
        build_digest: str | None = None,
    ) -> ExecutionResult:
        if not image:
            raise TaskError("INVALID_IMAGE", "image is empty")
        # A replay must also work after the deployment ledger or models are offline.
        store = PersistentExecutionArchive(self.root, execution_id)
        async with store.task_guard():
            admission = store.read_model(TaskAdmission, "admission")
            task: TaskIdentity
            if admission is None:
                if isinstance(ledger, Path):
                    ledger = DeploymentRegistry(ledger)
                sources = ledger.get_deployment(deployment_digest)
                if build_digest is not None:
                    sources = [
                        r for r in sources if r.build.build_digest == build_digest
                    ]
                    if not sources:
                        raise TaskError("BUILD_NOT_IN_DEPLOYMENT", build_digest)
            else:
                sources = admission.sources
            bind = sources[0].binding
            bound = bind.outcome
            assert isinstance(bound, BoundDeployment)
            v4 = any(
                s.stage == "n02" and s.io_version == "stage1-n02-selection/4"
                for s in bound.bindings
            )
            effective_context = (context or N01TaskContext()) if v4 else context
            task = TaskIdentity(
                execution_id=execution_id,
                deployment_digest=deployment_digest,
                image_digest=byte_digest(image),
                image_ref=image_ref,
                context=effective_context,
            )
            if admission is not None:
                if task != admission.task or (
                    build_digest is not None
                    and build_digest != admission.requested_build_digest
                ):
                    raise TaskError("EXECUTION_ID_CONFLICT", execution_id)
                previous = await self._completed(store, admission)
                if previous is not None:
                    return previous
            else:
                admission = TaskAdmission(
                    task=task,
                    requested_build_digest=build_digest,
                    sources=sources,
                )
                with store.transaction(write=True) as db:
                    store.write_once(db, "admission", canonical_bytes(admission))

            recovery = store.recovery()
            calls = store.calls()
            if recovery and any(k.stage == "scene_hook" for k in calls):
                raise TaskError("HOOK_COMPLETION_UNPROVEN", execution_id)
            if recovery is None and calls:
                raise TaskError("EXTERNAL_COMPLETION_UNPROVEN", execution_id)
            if recovery is None and await store.load_delivery_seal(execution_id):
                raise ArchiveConflict("delivery seal has no recovery snapshot")

            if isinstance(ledger, Path):
                ledger = DeploymentRegistry(ledger)
            bundle = CompiledBundle.model_validate_json(
                ledger.export_bundle(bind.build_digest)
            )
            if bundle.bundle_hash != bound.bundle_digest:
                raise ArchiveConflict("registered Bundle differs from deployment")
            request = ImageExecutionInput(
                image_execution_id=execution_id,
                image_ref=image_ref,
                image_input_digest=store.put_wire(image),
                content_base64=base64.b64encode(image).decode("ascii"),
                scene_ref=bundle.source_snapshot_ref.asset_id,
            )
            result: ExecutionResult
            with installer(bundle, store.physical, request) as registry:
                if recovery:
                    result = await resume_delivery(
                        recovery,
                        bound=bound,
                        registry=registry,
                        archive=store,
                    )
                else:
                    store.reset_unstarted_claim()
                    result = await run_image(
                        request,
                        bundle=bundle,
                        bound=bound,
                        expected_bundle_digest=bind.approval.expected_bundle_digest,
                        policy_lock=bind.approval.policy_lock,
                        registry=registry,
                        archive=store,
                        n01_context=effective_context,
                    )
                failed_delivery = store.recovery() is not None and (
                    await store.publication(execution_id) is None
                )
                saved = TaskCompletion(result=result, result_digest=digest(result))
                with store.transaction(write=True) as db:
                    if failed_delivery:
                        db.execute(
                            "INSERT OR REPLACE INTO records VALUES ('pending', '', ?)",
                            (canonical_bytes(saved),),
                        )
                    else:
                        store.write_once(db, "complete", canonical_bytes(saved))
            return result

    async def show(self, execution_id: str) -> TaskView:
        store = self._existing(execution_id)
        async with store.task_guard():
            admission = self._admission(store, execution_id)
            calls, operations = store.journal()
            for key in calls:
                logical = store.decode(
                    LogicalNodeRequest, store.physical.read(key.logical_request_digest)
                )
                task = admission.task
                if (
                    key.deployment_digest != task.deployment_digest
                    or logical.deployment_digest != key.deployment_digest
                    or logical.payload.stage != key.stage
                    or logical.image.image_execution_id != task.execution_id
                    or logical.image.image_input_digest != task.image_digest
                    or logical.image.image_ref != task.image_ref
                    or getattr(logical.image, "n01_context", None) != task.context
                ):
                    raise ArchiveConflict("foreign call in execution journal")
            seal = await store.load_delivery_seal(execution_id)
            result = await self._completed(store, admission)
            state: Literal[
                "completed",
                "awaiting_dispatch",
                "delivery_pending",
                "external_completion_unproven",
                "hook_completion_unproven",
            ]
            if result is not None:
                state = "completed"
            elif store.recovery():
                state = (
                    "hook_completion_unproven"
                    if any(k.stage == "scene_hook" for k in calls)
                    else "delivery_pending"
                )
                pending = store.read_model(TaskCompletion, "pending")
                if pending:
                    store.physical.read(admission.task.image_digest)
                    result = self._check_result_identity(
                        store, admission, pending.result
                    )
            else:
                state = "external_completion_unproven" if calls else "awaiting_dispatch"
            ast = []
            receipts = await store.confirmed_receipts(execution_id)
            for receipt in receipts:
                row = await store.get_ast((execution_id, receipt.target_instance_id))
                if row is None or row[0] != receipt:
                    raise ArchiveConflict("confirmed AST is unreadable")
                ast.append(row[1])
            physical: list[LocalModelExchange | PhysicalExchange] = []
            for key in calls:
                exchange_id = digest(key)[7:]
                if (store.physical.root / "dispatches" / exchange_id).is_file():
                    physical.append(store.physical.lookup(key))
                else:
                    path = store.physical.root / "native" / exchange_id
                    if path.is_file():
                        local = store.decode(LocalModelExchange, path.read_bytes())
                        if local.key != key:
                            raise ArchiveConflict("foreign native exchange")
                        for ref in (
                            local.request_digest,
                            local.response_digest,
                            local.interpretation_digest,
                        ):
                            if ref is not None:
                                store.physical.read(ref)
                        physical.append(local)
            return TaskView(
                admission=admission,
                state=state,
                result=result,
                seal=seal,
                recovery_ref=store.recovery(),
                calls=calls,
                operations=operations,
                physical=physical,
                receipts=receipts,
                ast=ast,
            )

    async def wire(self, execution_id: str, ref: str) -> bytes:
        view = await self.show(execution_id)
        addresses = _references(
            view.model_dump(exclude={"admission", "ast", "operations"})
        )
        addresses.update(row.raw_ref for row in view.operations if row.raw_ref)
        addresses.add(view.admission.task.image_digest)
        addresses.update(digest(artifact) for artifact in view.ast)
        if ref not in addresses:
            raise TaskError("WIRE_NOT_REFERENCED", ref)
        store = self._existing(execution_id)
        wire = store.get_wire(ref)
        if wire is None:
            raise TaskError("WIRE_NOT_FOUND", ref)
        return wire
