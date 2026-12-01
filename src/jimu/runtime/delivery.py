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
    DeliverySeal,
    DeploymentBindFailure,
    ExecutionIssue,
    ExpectedTargetAST,
    ImageExecutionArchive,
    ImageExecutionInput,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    N06RequestContext,
    NodeExecutionRecord,
    PublishedDelivery,
    SceneHookInput,
    SceneHookReceipt,
    SceneHookReply,
    TargetASTExecution,
    TargetComparisonResult,
)
from jimu.contracts.base import StrictModel, revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.execution_archive import (
    ImageObjectRuleResult,
    InferenceFailureCode,
    ObjectMatchObservation,
    PublishedKind,
)
from jimu.contracts.graph_engineering import HookPhase
from jimu.contracts.object_matching import MATCH_VERSION, ObjectMatchResult
from jimu.contracts.observation_execution import CompactN04RetrySummary

from .adapters import (
    AdapterRegistry,
    ArchiveConflict,
    DurableExecutionArchive,
    ExecutionArchive,
)
from .archive import check_stored_ast, transfer_ast
from .bindings import bind_deployment
from .bundle_adjudication import prepare_target_snapshot
from .dispatch import CallFailure, Dispatch
from .judgment import request_context, verify_scoped_n06_archive
from .object_matching import (
    ScoreWireArchiveError,
    build_match_request,
    verify_score_wire,
)
from .observation_executor import admit_observation, final_observations
from .target_adjudication import (
    _evaluate_target_ast,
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
    outcome: Literal["clean_frame", "evaluated", "object_rule_matching"] | None = None,
    code: InferenceFailureCode | None = None,
    reason: str | None = None,
    comparisons: list[TargetComparisonResult] | None = None,
) -> ImageInferenceResult:
    plan = archive.plan
    fields = dict(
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
    if archive.bound.object_rule_matching:
        observed = (
            {o.object_id: o for o in archive.n06.objects}
            if isinstance(archive.n06, ObjectMatchObservation)
            else {}
        )
        objects = [
            observed.get(row.target_instance_id)
            or ObjectMatchResult(
                object_id=row.target_instance_id,
                target_index=row.target_ref_index,
                status="not_dispatched",
                rule_set_index=[],
                raw_scores=[],
                matched_rules=None,
                error_codes=[],
            )
            for row in (plan.grounding_catalog.rows if plan else [])
        ]
        return ImageObjectRuleResult.model_validate(
            fields | {"protocol_version": MATCH_VERSION, "objects": objects}
        )
    return ImageInferenceResult.model_validate(fields)


async def terminal_hooks(
    d: Dispatch, sealed: ImageInferenceResult
) -> ImageInferenceResult | ImageExecutionProtocolFailure:
    phase: HookPhase
    if sealed.status == "rejected":
        phase = "post_quality_rejected"
    elif sealed.execution_outcome == "clean_frame":
        phase = "post_clean_frame"
    elif sealed.execution_outcome in ("evaluated", "object_rule_matching"):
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
    all_views = (
        n04.global_views(d.bound, plan)
        if isinstance(n04, CompactN04RetrySummary)
        else {}
    )
    views = {r.rule_ref: all_views.get((target, r.rule_ref), []) for r in rules}
    compiled = [r.compiled_ast for r in rules]
    if any(views.values()):
        ast = await asyncio.to_thread(
            _evaluate_target_ast, ctx, snapshot, compiled, views
        )
    else:
        ast = await asyncio.to_thread(evaluate_target_ast, ctx, snapshot, compiled)
    assert ast is not None
    receipt, issue = await _transfer(d, ast, False)
    return ast, receipt, issue


def _checkpoint(
    seal: DeliverySeal,
    d: Dispatch,
    archive: ImageExecutionArchive,
    ctx: N06RequestContext,
    artifacts: list[TargetASTExecution],
    issues: list[ExecutionIssue],
) -> DeliveryCheckpoint:
    payload = dict(
        delivery_seal_digest=seal.seal_digest,
        image=d.image,
        archive=archive,
        context=ctx,
        artifacts=artifacts,
        ast_issues=sorted(issues, key=lambda i: i.sort_key),
        bundle_json=d.bundle.model_dump_json(),
    )
    return DeliveryCheckpoint.model_validate(
        payload | {"checkpoint_ref": "checkpoint:" + digest(payload)}
    )


async def _finish(
    seal: DeliverySeal,
    d: Dispatch,
    archive: ImageExecutionArchive,
    ctx: N06RequestContext,
    artifacts: list[TargetASTExecution],
    issues: list[ExecutionIssue],
) -> ImageInferenceResult | ImageExecutionProtocolFailure:
    plan, n04, n05, n06 = archive.plan, archive.n04, archive.n05, archive.n06
    assert plan and n04 and n05 and n06
    if issues:
        cp = _checkpoint(seal, d, archive, ctx, artifacts, issues)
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
    if isinstance(n06, ObjectMatchObservation):
        return await terminal_hooks(
            d, result(archive, status="succeeded", outcome="object_rule_matching")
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


def _seal_for(
    image: ImageExecutionInput,
    archive: ImageExecutionArchive,
    ctx: N06RequestContext,
    artifacts: list[TargetASTExecution],
) -> DeliverySeal:
    n06 = archive.n06
    assert n06
    return DeliverySeal(
        image_execution_id=archive.image_execution_id,
        image_execution_input_digest=digest(image),
        logical_archive_id=archive.logical_archive_id,
        bundle_hash=archive.bundle_digest,
        deployment_digest=archive.deployment_digest,
        policy_lock=archive.bound.policy_lock,
        n06_dispatch_identity=n06.key,
        n06_raw_response_ref=n06.raw_response_ref,
        n06_disposition_digest=digest(n06),
        context_digest=digest(ctx),
        archive_basis_digest=digest(archive.model_dump(exclude={"receipts"})),
        expected_asts=[
            ExpectedTargetAST(
                target_instance_id=a.summary.target_instance_id,
                content_digest=digest(a),
            )
            for a in artifacts
        ],
    )


def _refused(image: str | None, issue: str, ref: str) -> ImageExecutionProtocolFailure:
    return ImageExecutionProtocolFailure(
        image_execution_id=image,
        stage="archive_ast",
        code="PROVENANCE_MISMATCH",
        issues=[ExecutionIssue(stage="archive_ast", code=issue, source_ref=ref)],
    )


def _publication(
    seal: DeliverySeal, final: ImageInferenceResult | ImageExecutionProtocolFailure
) -> PublishedDelivery:
    kind: PublishedKind
    if isinstance(final, ImageInferenceResult):
        kind = "inference"
    elif final.code == "REQUIRED_SCENE_HOOK_FAILED":
        kind = "required_hook_failure"
    elif final.code == "TARGET_COMPARISON_PROTOCOL_FAILURE":
        kind = "comparison_failure"
    else:
        raise ValueError("an incomplete delivery cannot be published")
    return PublishedDelivery(
        image_execution_id=seal.image_execution_id,
        logical_archive_id=seal.logical_archive_id,
        deployment_digest=seal.deployment_digest,
        delivery_seal_digest=seal.seal_digest,
        result_kind=kind,
        result_digest=digest(final),
    )


async def _cached(
    store: ExecutionArchive, seal: DeliverySeal, archive: ImageExecutionArchive
) -> ImageInferenceResult | ImageExecutionProtocolFailure | None:
    image = seal.image_execution_id
    verify_scoped_n06_archive(store, archive)
    if isinstance(archive.n06, ObjectMatchObservation) and archive.n06.raw_response_ref:
        verify_score_wire(store, archive.n06.raw_response_ref)
    marker = await store.publication(image)
    body = await store.delivered(image)
    if marker is None and body is None:
        return None
    if marker is None or body is None:
        raise ValueError("incomplete publication")
    marker = revalidate(PublishedDelivery, marker)
    n06 = archive.n06
    assert n06
    final: ImageInferenceResult | ImageExecutionProtocolFailure
    basis: ImageExecutionArchive | None
    expected_outcome = (
        "object_rule_matching" if archive.bound.object_rule_matching else "evaluated"
    )
    if marker.result_kind == "inference":
        final = revalidate(
            ImageObjectRuleResult
            if archive.bound.object_rule_matching
            else ImageInferenceResult,
            body,
        )
        basis = final.archive
        if n06.failure_code:
            if (final.status, final.failure_code, final.failure_reason) != (
                "failed",
                n06.failure_code,
                n06.subcode or n06.transport_reason or n06.failure_code,
            ):
                raise ValueError("cached N06 failure changed")
        elif final.execution_outcome != expected_outcome:
            raise ValueError("cached N06 outcomes were discarded")
    else:
        final = revalidate(ImageExecutionProtocolFailure, body)
        basis = (
            final.sealed_inference.archive if final.sealed_inference else final.archive
        )
        if n06.failure_code or (
            final.sealed_inference
            and final.sealed_inference.execution_outcome != expected_outcome
        ):
            raise ValueError("cached protocol failure differs from the N06 disposition")
    if (
        final.image_execution_id != image
        or basis != archive
        or marker != _publication(seal, final)
        or [r.target_instance_id for r in archive.receipts]
        != [a.target_instance_id for a in seal.expected_asts]
    ):
        raise ValueError("cached result differs from sealed publication")
    return final


async def _confirmed(
    d: Dispatch, archive: ImageExecutionArchive, artifacts: list[TargetASTExecution]
) -> dict[str, ArchiveReceipt]:
    image = archive.image_execution_id
    rows = [
        revalidate(ArchiveReceipt, row)
        for row in await d.archive.confirmed_receipts(image)
    ]
    receipts = {r.target_instance_id: r for r in rows}
    by_target = {a.summary.target_instance_id: a for a in artifacts}
    if len(receipts) != len(rows) or any(
        receipts.get(r.target_instance_id) != r for r in archive.receipts
    ):
        raise ValueError("invalid or missing confirmed receipt")
    for target, receipt in receipts.items():
        async with asyncio.timeout(d.manifest.graph.execution_config.timeout_ms / 1000):
            stored = await d.archive.get_ast((image, target))
        check_stored_ast(
            d.archive.logical_archive_id, receipt, by_target[target], stored
        )
    return receipts


async def _finish_and_publish(
    d: Dispatch,
    seal: DeliverySeal,
    archive: ImageExecutionArchive,
    ctx: N06RequestContext,
    artifacts: list[TargetASTExecution],
    issues: list[ExecutionIssue],
) -> ImageInferenceResult | ImageExecutionProtocolFailure:
    if (
        not issues
        and isinstance(archive.n06, ObjectMatchObservation)
        and archive.n06.raw_response_ref
    ):
        verify_score_wire(d.archive, archive.n06.raw_response_ref)
    final = await _finish(seal, d, archive, ctx, artifacts, issues)
    if not issues:
        await d.archive.seal_delivery(_publication(seal, final), final)
    return final


async def deliver(
    d: Dispatch,
    archive: ImageExecutionArchive,
    ctx: N06RequestContext,
    artifacts: list[TargetASTExecution],
    issues: list[ExecutionIssue],
) -> ImageInferenceResult | ImageExecutionProtocolFailure:
    seal = _seal_for(d.image, archive, ctx, artifacts)
    image = seal.image_execution_id
    async with d.archive.delivery_guard(image):
        try:
            if isinstance(d.archive, DurableExecutionArchive):
                await d.archive.save_recovery_point(
                    seal, _checkpoint(seal, d, archive, ctx, artifacts, issues)
                )
            else:
                await d.archive.save_delivery_seal(seal)
            if (
                revalidate(DeliverySeal, await d.archive.load_delivery_seal(image))
                != seal
            ):
                raise ValueError("delivery seal was not committed")
        except (OSError, LookupError, ValueError):
            return _refused(image, "DELIVERY_SEAL_CONFLICT", seal.seal_digest)
        try:
            await d.archive.confirm_receipts(image, archive.receipts)
            confirmed = await _confirmed(d, archive, artifacts)
            archive = updated(
                archive, receipts=[confirmed[k] for k in sorted(confirmed)]
            )
        except (OSError, LookupError, ValueError):
            return _refused(image, "CONFIRMED_AST_MISMATCH", seal.seal_digest)
        try:
            previous = await _cached(d.archive, seal, archive)
            if previous is not None:
                return previous
            return await _finish_and_publish(
                d,
                seal,
                archive,
                ctx,
                artifacts,
                [
                    issue
                    for issue in issues
                    if issue.target_instance_id not in confirmed
                ],
            )
        except ScoreWireArchiveError as exc:
            return _refused(image, exc.code.upper(), seal.seal_digest)
        except (OSError, LookupError, ValueError):
            return _refused(image, "PUBLICATION_MISMATCH", seal.seal_digest)


async def resume_delivery(
    checkpoint_ref: str,
    *,
    bound: BoundDeployment,
    registry: AdapterRegistry,
    archive: ExecutionArchive,
) -> ImageInferenceResult | ImageExecutionProtocolFailure:
    try:
        cp = revalidate(
            DeliveryCheckpoint, await archive.load_checkpoint(checkpoint_ref)
        )
        if cp.checkpoint_ref != checkpoint_ref:
            raise ValueError("foreign checkpoint")
    except (OSError, LookupError, ValueError):
        return _refused(None, "CHECKPOINT_UNREADABLE", checkpoint_ref)
    image = cp.image.image_execution_id
    if cp.archive.logical_archive_id != archive.logical_archive_id:
        return _refused(image, "LOGICAL_ARCHIVE_MISMATCH", checkpoint_ref)
    async with archive.delivery_guard(image):
        try:
            seal = revalidate(DeliverySeal, await archive.load_delivery_seal(image))
            if (
                seal != _seal_for(cp.image, cp.archive, cp.context, cp.artifacts)
                or cp.delivery_seal_digest != seal.seal_digest
            ):
                raise ValueError("checkpoint differs from the original delivery")
        except (OSError, LookupError, ValueError):
            return _refused(image, "DELIVERY_SEAL_MISMATCH", checkpoint_ref)
        try:
            bundle = CompiledBundle.model_validate_json(cp.bundle_json)
            bound = revalidate(BoundDeployment, bound)
        except ValueError:
            return _refused(image, "CHECKPOINT_IDENTITY", checkpoint_ref)
        checked = bind_deployment(
            bundle,
            expected_bundle_digest=bound.bundle_digest,
            policy_lock=bound.policy_lock,
            registry=registry,
        )
        if checked != bound or cp.archive.bound != bound:
            return ImageExecutionProtocolFailure(
                image_execution_id=image,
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
        d = Dispatch(cp.image, bundle, bound, registry, archive)
        plan, matched, n04, n05 = (
            cp.archive.plan,
            cp.archive.matched,
            cp.archive.n04,
            cp.archive.n05,
        )
        assert plan and matched and n04 and n05 and cp.archive.quality
        try:
            admit_observation(d, matched, plan, n04, cp.archive.quality)
            verify_tool_execution(d, plan, n05)
            if cp.context != request_context(d, plan, n04, n05):
                raise ValueError("invalid N06 context")
            if isinstance(cp.archive.n06, ObjectMatchObservation):
                task = build_match_request(d, plan, n04, n05)
                if (
                    cp.archive.n06.task != task
                    or cp.archive.n06.key != d.request(task, archive_request=False).key
                ):
                    raise ValueError(
                        "score dispatch differs from the original assignments"
                    )
        except ValueError:
            return _refused(image, "CHECKPOINT_EVIDENCE_MISMATCH", checkpoint_ref)
        try:
            receipts = await _confirmed(d, cp.archive, cp.artifacts)
        except (OSError, LookupError, ValueError):
            return _refused(image, "CONFIRMED_AST_MISMATCH", checkpoint_ref)
        trace = updated(cp.archive, receipts=[receipts[k] for k in sorted(receipts)])
        try:
            previous = await _cached(archive, seal, trace)
            if previous is not None:
                return previous
        except ScoreWireArchiveError as exc:
            return _refused(image, exc.code.upper(), checkpoint_ref)
        except (OSError, LookupError, ValueError):
            return _refused(image, "CACHED_DELIVERY_MISMATCH", checkpoint_ref)
        issues = []
        for a in cp.artifacts:
            if a.summary.target_instance_id not in receipts:
                receipt, issue = await _transfer(d, a, True)
                if receipt:
                    receipts[receipt.target_instance_id] = receipt
                if issue:
                    issues.append(issue)
        trace = updated(cp.archive, receipts=[receipts[k] for k in sorted(receipts)])
        try:
            await archive.confirm_receipts(image, trace.receipts)
            return await _finish_and_publish(
                d, seal, trace, cp.context, cp.artifacts, issues
            )
        except ScoreWireArchiveError as exc:
            return _refused(image, exc.code.upper(), checkpoint_ref)
        except (OSError, LookupError, ValueError):
            return _refused(image, "PUBLICATION_MISMATCH", checkpoint_ref)


async def read_published_delivery(
    image: str, archive: ExecutionArchive, checkpoint_ref: str
) -> ImageInferenceResult | ImageExecutionProtocolFailure | None:
    """Verify a committed delivery without installing any live adapters."""
    cp = await archive.load_checkpoint(checkpoint_ref)
    seal = await archive.load_delivery_seal(image)
    if (
        seal is None
        or cp.image.image_execution_id != image
        or cp.archive.logical_archive_id != archive.logical_archive_id
        or cp.delivery_seal_digest != seal.seal_digest
        or seal != _seal_for(cp.image, cp.archive, cp.context, cp.artifacts)
    ):
        raise ValueError("checkpoint differs from the committed seal")
    receipts = await archive.confirmed_receipts(image)
    by_target = {a.summary.target_instance_id: a for a in cp.artifacts}
    for receipt in receipts:
        target = receipt.target_instance_id
        check_stored_ast(
            archive.logical_archive_id,
            receipt,
            by_target[target],
            await archive.get_ast((image, target)),
        )
    return await _cached(archive, seal, updated(cp.archive, receipts=receipts))
