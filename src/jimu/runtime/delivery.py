"""Join AST receipts with the saved N06 disposition, including checkpoint recovery."""

import asyncio
from typing import Literal, TypeVar

from jimu.contracts import (
    ArchiveConflictDetail,
    ArchiveReceipt,
    BoundDeployment,
    ComparisonProtocolFailure,
    CompiledBundle,
    DeliveryCheckpoint,
    DeploymentBindFailure,
    ExecutionIssue,
    ImageExecutionArchive,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    N06RequestContext,
    NodeExecutionRecord,
    SceneHookInput,
    SceneHookReceipt,
    SceneHookReply,
    TargetASTExecution,
    TargetComparisonResult,
)
from jimu.contracts.base import StrictModel, revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.execution_archive import InferenceFailureCode
from jimu.contracts.graph_engineering import HookPhase

from .adapters import AdapterRegistry, ArchiveConflict, ExecutionArchive
from .archive import transfer_ast
from .bindings import bind_deployment
from .bundle_adjudication import prepare_target_snapshot
from .dispatch import CallFailure, Dispatch
from .judgment import request_context
from .observation_executor import admit_observation, final_observations
from .target_adjudication import (
    compare_resolved_target,
    evaluate_target_ast,
    handoff_target_ast,
)
from .tool_executor import verify_tool_execution

_Model = TypeVar("_Model", bound=StrictModel)


def updated(record: _Model, **changes: object) -> _Model:
    return type(record).model_validate(record.model_dump() | changes)


def result(
    archive: ImageExecutionArchive,
    *,
    status: Literal["succeeded", "rejected", "failed"],
    outcome: Literal["clean_frame", "evaluated"] | None = None,
    code: InferenceFailureCode | None = None,
    reason: str | None = None,
    comparisons: list[TargetComparisonResult] | None = None,
) -> ImageInferenceResult:
    plan = archive.plan
    return ImageInferenceResult(
        image_execution_id=archive.image_execution_id,
        status=status,
        execution_outcome=outcome,
        failure_code=code,
        failure_reason=reason,
        final_attempt_id=archive.n04.final_attempt_id if archive.n04 else None,
        n05_execution_ref=archive.n05.summary.execution_id if archive.n05 else None,
        retryable=False,
        retry_exhausted=bool(archive.n04 and archive.n04.retry_exhausted),
        target_count=len(plan.grounding_catalog.rows) if plan else None,
        rule_evaluation_count=len(plan.base.active_evaluations) if plan else 0,
        violation_count=0 if outcome == "clean_frame" else None,
        comparisons=comparisons or [],
        archive=archive,
        warnings=[i for i in archive.issues if i.severity == "warning"],
    )


async def terminal_hooks(
    d: Dispatch, sealed: ImageInferenceResult
) -> ImageInferenceResult | ImageExecutionProtocolFailure:
    phase: HookPhase
    if sealed.status == "rejected":
        phase = "post_quality_rejected"
    elif sealed.execution_outcome == "clean_frame":
        phase = "post_clean_frame"
    elif sealed.execution_outcome == "evaluated":
        phase = "post_evaluated"
    else:
        return sealed
    schedules = {s.hook_id: s.run_on for s in d.manifest.graph.hook_schedules}
    receipts = []
    skips = []
    issues = []
    sealed_digest = digest(sealed)
    for h in d.manifest.scene_hooks:
        if phase not in schedules[h.hook_id]:
            skips.append(
                NodeExecutionRecord(
                    stage="scene_hook",
                    status="skipped",
                    source_ref=h.hook_id,
                    reason="phase_not_configured",
                )
            )
            continue
        call_id = "hook:" + digest(
            [
                d.image.image_execution_id,
                d.bound.deployment_digest,
                h.hook_id,
                h.hook_version,
                phase,
                sealed_digest,
            ]
        )
        req = d.request(
            SceneHookInput(hook=h, phase=phase, sealed_inference_digest=sealed_digest),
            slot_id=h.hook_id,
            hook_call_id=call_id,
        )
        issue = None
        refs = []
        try:
            if h.scope == "scene" and d.image.scene_ref is None:
                raise CallFailure("MISSING_SCENE_CONTEXT")
            reply = await d.call(req, SceneHookReply)
            refs = sorted(reply.output_refs, key=lambda r: (r.ref, r.content_digest))
        except CallFailure as exc:
            issue = ExecutionIssue(
                stage="scene_hook",
                code=exc.reason,
                source_ref=call_id,
                severity="error" if h.required else "warning",
            )
            issues.append(issue)
        receipts.append(
            SceneHookReceipt(
                image_execution_id=d.image.image_execution_id,
                deployment_digest=d.bound.deployment_digest,
                hook_id=h.hook_id,
                hook_version=h.hook_version,
                adapter_ref=d.registry.slots["hook", h.hook_id].descriptor.adapter_ref,
                scope=h.scope,
                phase=phase,
                required=h.required,
                hook_call_id=call_id,
                logical_request_digest=req.key.logical_request_digest,
                sealed_inference_digest=sealed_digest,
                status="failed" if issue else "succeeded",
                output_refs=refs,
                issue=issue,
            )
        )
    if any(i.severity == "error" for i in issues):
        return ImageExecutionProtocolFailure(
            image_execution_id=d.image.image_execution_id,
            stage="scene_hook",
            code="REQUIRED_SCENE_HOOK_FAILED",
            sealed_inference=sealed,
            issues=sorted(issues, key=lambda i: i.sort_key),
            hook_receipts=receipts,
            skipped_hooks=skips,
        )
    return updated(
        sealed,
        skipped_hooks=skips,
        hook_receipts=receipts,
        warnings=sorted([*sealed.warnings, *issues], key=lambda i: i.sort_key),
    )


async def _transfer(
    d: Dispatch, a: TargetASTExecution, recover: bool
) -> tuple[ArchiveReceipt | None, ExecutionIssue | None]:
    try:
        async with asyncio.timeout(d.manifest.graph.execution_config.timeout_ms / 1000):
            if not recover:
                await d.archive.stage_ast(a)
            return await handoff_target_ast(
                a, lambda row: transfer_ast(d.archive, row, recover=recover)
            ), None
    except Exception as exc:
        return None, ExecutionIssue(
            stage="archive_ast",
            code="ARCHIVE_CONFLICT"
            if isinstance(exc, ArchiveConflict)
            else "ARCHIVE_WRITE_FAILED",
            target_instance_id=a.summary.target_instance_id,
            source_ref=digest(a),
            details=ArchiveConflictDetail(
                image_execution_id=a.summary.image_execution_id,
                target_instance_id=a.summary.target_instance_id,
                expected_digest=digest(a),
                stored_digest=exc.stored_digest,
            )
            if isinstance(exc, ArchiveConflict) and exc.stored_digest is not None
            else [],
        )


async def evaluate_and_archive(
    d: Dispatch, archive: ImageExecutionArchive, ctx: N06RequestContext, target: str
) -> tuple[TargetASTExecution, ArchiveReceipt | None, ExecutionIssue | None]:
    plan, n04, n05 = archive.plan, archive.n04, archive.n05
    assert plan and n04 and n05
    rules, snapshot = prepare_target_snapshot(
        d.bundle,
        plan.base,
        target,
        n04.final_attempt_id,
        n05.summary.execution_id,
        final_observations(n04) + [f for r in n05.entries for f in r.facts],
        [r.outcome for r in n05.entries],
    )
    ast = await asyncio.to_thread(
        evaluate_target_ast, ctx, snapshot, [r.compiled_ast for r in rules]
    )
    assert ast is not None
    receipt, issue = await _transfer(d, ast, False)
    return ast, receipt, issue


async def deliver(
    d: Dispatch,
    archive: ImageExecutionArchive,
    ctx: N06RequestContext,
    artifacts: list[TargetASTExecution],
    issues: list[ExecutionIssue],
) -> ImageInferenceResult | ImageExecutionProtocolFailure:
    plan, n04, n05, n06 = archive.plan, archive.n04, archive.n05, archive.n06
    assert plan and n04 and n05 and n06
    if issues:
        payload = dict(
            image=d.image,
            archive=archive,
            context=ctx,
            artifacts=artifacts,
            ast_issues=sorted(issues, key=lambda i: i.sort_key),
            bundle_json=d.bundle.model_dump_json(),
        )
        cp = DeliveryCheckpoint.model_validate(
            payload | {"checkpoint_ref": "checkpoint:" + digest(payload)}
        )
        await d.archive.save_checkpoint(cp)
        confirmed = {r.target_instance_id for r in archive.receipts}
        return ImageExecutionProtocolFailure(
            image_execution_id=d.image.image_execution_id,
            stage="archive_ast",
            code="ARCHIVE_WRITE_FAILED",
            archive=archive,
            issues=cp.ast_issues,
            confirmed_receipts=archive.receipts,
            observed_n06=n06,
            checkpoint_ref=cp.checkpoint_ref,
            pending_target_ids=[
                a.summary.target_instance_id
                for a in artifacts
                if a.summary.target_instance_id not in confirmed
            ],
        )
    if n06.failure_code:
        return result(
            archive,
            status="failed",
            code=n06.failure_code,
            reason=n06.subcode or n06.transport_reason or n06.failure_code,
        )
    indices = {
        r.target_instance_id: r.target_ref_index for r in ctx.target_catalog.entries
    }
    outcomes = {o.target_ref_index: o for o in n06.outcomes}
    comparisons = []
    failures = []
    for a in artifacts:
        c = compare_resolved_target(
            context=ctx,
            policy_lock=d.bound.policy_lock,
            artifact=a,
            outcome=outcomes[indices[a.summary.target_instance_id]],
            planner_version=plan.base.planner_version,
            target_planning_snapshot_hash=plan.plan_digest,
            n04_final_attempt_id=n04.final_attempt_id,
            n05_execution_id=n05.summary.execution_id,
            compiled_tool_plan_digest=n05.summary.compiled_tool_plan_digest,
            runtime_tool_plan_hash=n05.summary.runtime_tool_plan_hash,
        )
        if isinstance(c, ComparisonProtocolFailure):
            failures.append(c)
        else:
            comparisons.append(c)
    if failures:
        return ImageExecutionProtocolFailure(
            image_execution_id=d.image.image_execution_id,
            stage="comparator",
            code="TARGET_COMPARISON_PROTOCOL_FAILURE",
            archive=archive,
            issues=[],
            comparison_failures=failures,
        )
    return await terminal_hooks(
        d,
        result(
            archive, status="succeeded", outcome="evaluated", comparisons=comparisons
        ),
    )


async def resume_delivery(
    checkpoint_ref: str,
    *,
    bound: BoundDeployment,
    registry: AdapterRegistry,
    archive: ExecutionArchive,
) -> ImageInferenceResult | ImageExecutionProtocolFailure:
    cp = revalidate(DeliveryCheckpoint, await archive.load_checkpoint(checkpoint_ref))
    # Several immutable checkpoints can describe successive receipts of this
    # same execution. Serialize publication using its inputs and saved disposition.
    delivery_id = "delivery:" + digest(
        [
            cp.image.image_execution_id,
            cp.archive.deployment_digest,
            cp.context,
            cp.archive.n06,
            [digest(a) for a in cp.artifacts],
        ]
    )
    async with archive.delivery_guard(delivery_id):
        bound = revalidate(BoundDeployment, bound)
        bundle = CompiledBundle.model_validate_json(cp.bundle_json)
        checked = bind_deployment(
            bundle,
            expected_bundle_digest=bound.bundle_digest,
            policy_lock=bound.policy_lock,
            registry=registry,
        )
        if (
            cp.checkpoint_ref != checkpoint_ref
            or checked != bound
            or cp.archive.deployment_digest != bound.deployment_digest
        ):
            return ImageExecutionProtocolFailure(
                image_execution_id=cp.image.image_execution_id,
                stage="preflight",
                code=checked.code
                if isinstance(checked, DeploymentBindFailure)
                else "ENGINEERING_LOCK_MISMATCH",
                issues=[
                    ExecutionIssue(
                        stage="preflight",
                        code="CHECKPOINT_IDENTITY",
                        source_ref=checkpoint_ref,
                    )
                ],
            )
        if cp.archive.bound != bound:
            raise ValueError("checkpoint was created under a different deployment")
        d = Dispatch(cp.image, bundle, bound, registry, archive)
        plan, matched, n04, n05 = (
            cp.archive.plan,
            cp.archive.matched,
            cp.archive.n04,
            cp.archive.n05,
        )
        assert plan and matched and n04 and n05
        admit_observation(d, matched, plan, n04)
        verify_tool_execution(d, plan, n05)
        if cp.context != request_context(d, plan, n04, n05):
            raise ValueError("checkpoint N06 context differs from the sealed evidence")
        previous = await archive.delivered(delivery_id)
        if previous is not None:
            return revalidate(type(previous), previous)
        receipts = {r.target_instance_id: r for r in cp.archive.receipts}
        issues = []
        for a in cp.artifacts:
            if a.summary.target_instance_id in receipts:
                continue
            receipt, issue = await _transfer(d, a, True)
            if receipt:
                receipts[receipt.target_instance_id] = receipt
            if issue:
                issues.append(issue)
        updated_archive = updated(
            cp.archive, receipts=[receipts[k] for k in sorted(receipts)]
        )
        final = await deliver(d, updated_archive, cp.context, cp.artifacts, issues)
        if not issues:
            await archive.seal_delivery(delivery_id, final)
        return final
