"""M3.1 image execution. All physical I/O crosses an injected, locked port."""

import asyncio
from collections.abc import Mapping
from typing import Literal

from pydantic import ValidationError

from jimu.contracts import (
    BoundDeployment,
    ComparatorPolicyLock,
    CompiledBundle,
    DeploymentBindFailure,
    ExecutionIssue,
    GraphImagePlan,
    GroundingInput,
    GroundingReply,
    GroundingResult,
    ImageExecutionArchive,
    ImageExecutionInput,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    ImageQualityAssessment,
    MatchedRuleSet,
    ModelObservationAttemptRecord,
    N01TaskContext,
    N01TechnicalFailure,
    N02JointSelection,
    N02SubjectSelection,
    N02TaskSubjectSelection,
    NodeExecutionRecord,
    ObjectMatchWireArchiveFailure,
    QualityInput,
    QualityReply,
    RuleMatch,
    RuleTargetEvaluation,
    ScoringToolExecution,
    TaskImageExecutionArchive,
    TaskImageExecutionInput,
    ToolExecutionEnvelope,
    TriggerInput,
    TriggerReply,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.image_execution import Stage
from jimu.contracts.n02_task import check_task_selection
from jimu.contracts.observation_execution import (
    CompactN04RetrySummary,
    ObservationSummary,
)

from .adapters import AdapterRegistry, ExecutionArchive
from .bindings import bind_deployment, graph_manifest
from .delivery import (
    deliver,
    evaluate_and_archive,
    result,
    resume_delivery,
    terminal_hooks,
    updated,
)
from .dispatch import CallFailure, Dispatch
from .graph_plan import index_grounding, plan_graph_image, verify_matches
from .judgment import execute_n06, request_context
from .observation_executor import admit_observation, execute_observations
from .tool_executor import execute_tools, verify_tool_execution

__all__ = ["run_image", "resume_delivery", "prepare_graph_plan", "admit_judgment"]


def prepare_graph_plan(
    d: Dispatch,
    matched: MatchedRuleSet,
    grounding: GroundingResult,
    *,
    evaluations: list[RuleTargetEvaluation] | None = None,
) -> GraphImagePlan | ImageExecutionProtocolFailure:
    try:
        return plan_graph_image(d, matched, grounding, evaluations=evaluations)
    except ValueError as exc:
        return ImageExecutionProtocolFailure(
            image_execution_id=d.image.image_execution_id,
            stage="planner",
            code="PROVENANCE_MISMATCH",
            issues=[
                ExecutionIssue(
                    stage="planner",
                    code="GRAPH_PLAN_PROJECTION_MISMATCH",
                    source_ref=d.image.image_execution_id,
                    details=[str(exc)],
                )
            ],
        )


def admit_judgment(
    d: Dispatch,
    matched: MatchedRuleSet,
    plan: GraphImagePlan,
    summary: ObservationSummary,
    tools: ToolExecutionEnvelope,
    quality: ImageQualityAssessment,
) -> ImageExecutionProtocolFailure | None:
    stage: Literal["n04", "n05"] = "n04"
    try:
        admit_observation(d, matched, plan, summary, quality)
        stage = "n05"
        verify_tool_execution(d, plan, tools)
    except ValueError as exc:
        code = str(exc)
        if code not in {
            "INVALID_ZERO_TASK_RECONCILIATION",
            "GRAPH_PLAN_PROJECTION_MISMATCH",
            "INVALID_MODEL_OBSERVATION_ATTEMPT",
            "INVALID_PRECONDITION_PROOF",
            "INVALID_TOOL_EXECUTION",
        }:
            code = (
                "INVALID_TOOL_EXECUTION"
                if stage == "n05"
                else "INVALID_MODEL_OBSERVATION_ATTEMPT"
            )
        return ImageExecutionProtocolFailure(
            image_execution_id=d.image.image_execution_id,
            stage=stage,
            code="PROVENANCE_MISMATCH",
            issues=[
                ExecutionIssue(stage=stage, code=code, source_ref=plan.plan_digest)
            ],
        )
    return None


async def run_image(
    image: ImageExecutionInput,
    *,
    bundle: CompiledBundle | Mapping[str, object],
    bound: BoundDeployment,
    expected_bundle_digest: str,
    policy_lock: ComparatorPolicyLock,
    registry: AdapterRegistry,
    archive: ExecutionArchive,
    n01_context: N01TaskContext | Mapping[str, object] | None = None,
) -> ImageInferenceResult | ImageExecutionProtocolFailure | N01TechnicalFailure:
    verified = bind_deployment(
        bundle,
        expected_bundle_digest=expected_bundle_digest,
        policy_lock=policy_lock,
        registry=registry,
    )
    try:
        matching = (
            not isinstance(verified, DeploymentBindFailure)
            and revalidate(BoundDeployment, bound) == verified
        )
    except ValueError:
        matching = False
    if isinstance(verified, DeploymentBindFailure) or not matching:
        code = (
            verified.code
            if isinstance(verified, DeploymentBindFailure)
            else "ENGINEERING_LOCK_MISMATCH"
        )
        return ImageExecutionProtocolFailure(
            image_execution_id=image.image_execution_id,
            stage="preflight",
            code=code,
            issues=[
                ExecutionIssue(
                    stage="preflight",
                    code=code,
                    source_ref=expected_bundle_digest,
                    details=verified.issues
                    if isinstance(verified, DeploymentBindFailure)
                    else ["bound deployment"],
                )
            ],
        )
    version = registry.slots["n02", "n02"].descriptor.io_version
    checked_bundle = revalidate(CompiledBundle, bundle)
    try:
        if version == "stage1-n02-selection/4":
            if (
                image.scene_ref is not None
                and image.scene_ref != checked_bundle.source_snapshot_ref.asset_id
            ):
                raise ValueError("task scene differs from the issued bundle")
            if isinstance(image, TaskImageExecutionInput):
                if n01_context is not None:
                    raise ValueError("task context appears twice")
                image = revalidate(TaskImageExecutionInput, image)
            else:
                context = (
                    N01TaskContext()
                    if n01_context is None
                    else revalidate(N01TaskContext, n01_context)
                )
                image = TaskImageExecutionInput.model_validate(
                    revalidate(ImageExecutionInput, image).model_dump()
                    | {"n01_context": context}
                )
            check_task_selection(graph_manifest(checked_bundle), image.n01_context)
        elif n01_context is not None or isinstance(image, TaskImageExecutionInput):
            raise ValueError("deployment cannot switch N02 modes")
        else:
            image = revalidate(ImageExecutionInput, image)
    except ValueError as exc:
        details = [str(exc)]
        if isinstance(exc, ValidationError):
            details = [
                ".".join(map(str, problem["loc"])) + " " + problem["type"]
                for problem in exc.errors(
                    include_url=False, include_context=False, include_input=False
                )
            ]
        return ImageExecutionProtocolFailure(
            image_execution_id=image.image_execution_id,
            stage="preflight",
            code="INVALID_TASK_CONTEXT",
            issues=[
                ExecutionIssue(
                    stage="preflight",
                    code="INVALID_TASK_CONTEXT",
                    source_ref=expected_bundle_digest,
                    details=details,
                )
            ],
        )
    if isinstance(image, TaskImageExecutionInput) and not await archive.claim_execution(
        image.image_execution_id, digest([verified.deployment_digest, image])
    ):
        return ImageExecutionProtocolFailure(
            image_execution_id=image.image_execution_id,
            stage="preflight",
            code="EXECUTION_ID_CONFLICT",
            issues=[
                ExecutionIssue(
                    stage="preflight",
                    code="EXECUTION_ID_CONFLICT",
                    source_ref=digest(image),
                )
            ],
        )
    return await _execute(Dispatch(image, checked_bundle, verified, registry, archive))


async def _execute(
    d: Dispatch,
) -> ImageInferenceResult | ImageExecutionProtocolFailure | N01TechnicalFailure:
    image = d.image.image_execution_id
    manifest = d.manifest
    archive_fields = dict(
        logical_archive_id=d.archive.logical_archive_id,
        source_snapshot_ref=d.bundle.source_snapshot_ref,
        image_ref=d.image.image_ref,
        bound=d.bound,
        image_execution_id=image,
        image_input_digest=d.image.image_input_digest,
        bundle_digest=d.bundle.bundle_digest,
        deployment_digest=d.bound.deployment_digest,
        nodes=[],
        issues=[],
        receipts=[],
    )
    trace: ImageExecutionArchive
    if isinstance(d.image, TaskImageExecutionInput):
        trace = TaskImageExecutionArchive.model_validate(
            archive_fields
            | {
                "n01_context": d.image.n01_context,
                "execution_input_digest": digest(d.image),
                "issued_bundle": d.bundle,
            }
        )
    else:
        trace = ImageExecutionArchive.model_validate(archive_fields)
    nodes: list[NodeExecutionRecord] = []

    def skip(stages: list[str], reason: str) -> None:
        nodes.extend(
            NodeExecutionRecord(
                stage=s, status="skipped", source_ref=image, reason=reason
            )
            for s in stages
        )

    req = d.request(QualityInput(policy=manifest.image_quality_policy))
    try:
        quality = (await d.call(req, QualityReply)).quality
    except CallFailure as exc:
        return N01TechnicalFailure(
            image_execution_id=image,
            deployment_digest=d.bound.deployment_digest,
            attempt_id=req.key.attempt_id or "",
            logical_request_digest=req.key.logical_request_digest,
            issue=ExecutionIssue(
                stage="n01", code=exc.reason, source_ref=req.key.logical_request_digest
            ),
            trace_refs=[req.key.logical_request_digest],
        )
    nodes.append(
        NodeExecutionRecord(
            stage="n01",
            status=quality.status,
            key=req.key,
            source_ref=manifest.image_quality_policy.content_hash,
        )
    )
    trace = updated(trace, quality=quality, nodes=nodes)
    if quality.status == "rejected" or (
        quality.status == "degraded"
        and manifest.image_quality_policy.degraded_action == "reject"
    ):
        skip(
            ["n02", "n03", "planner", "n04", "n05", "n06", "ast", "comparator"],
            "image_quality_rejected",
        )
        return await terminal_hooks(
            d,
            result(
                updated(trace, nodes=nodes),
                status="rejected",
                code="image_quality_rejected",
                reason="image_quality_rejected",
            ),
        )
    if isinstance(d.image, TaskImageExecutionInput) and not manifest.selection:
        skip(
            ["n02", "n03", "n04", "n05", "n06", "ast", "comparator"], "NO_ACTIVE_RULES"
        )
        empty = GroundingResult(image_execution_id=image, rows=[])
        plan = prepare_graph_plan(d, MatchedRuleSet(matches=[]), empty)
        if isinstance(plan, ImageExecutionProtocolFailure):
            return plan
        return await terminal_hooks(
            d,
            result(
                updated(trace, nodes=nodes, plan=plan),
                status="succeeded",
                outcome="clean_frame",
                reason="NO_ACTIVE_RULES",
            ),
        )
    stage: Stage = "n02"
    try:
        req = d.request(
            TriggerInput(
                rules=manifest.selection, profiles=manifest.graph.grounding_profiles
            )
        )
        matched = (await d.call(d.render(req), TriggerReply)).matched
        n02_version = d.registry.slots["n02", "n02"].descriptor.io_version
        task_mode = (
            d.image.n01_context.n02_mode
            if isinstance(d.image, TaskImageExecutionInput)
            else None
        )
        if isinstance(d.image, TaskImageExecutionInput):
            try:
                check_task_selection(manifest, d.image.n01_context, matched)
            except ValueError as exc:
                raise CallFailure("N02_POLICY_MISMATCH") from exc
        if (
            n02_version in ("stage1-n02-selection/3", "stage1-n02-selection/4")
        ) != isinstance(matched, (N02JointSelection, N02SubjectSelection)):
            raise CallFailure("INVALID_MATCHED_RULE")
        if isinstance(matched, N02JointSelection) and task_mode is None:
            expected = {
                r.rule_ref: r.applicable_subject_refs for r in manifest.selection
            }
            policies = [
                p.prompt
                for p in manifest.prompts
                if p.prompt.get("purpose") == "n02_selection"
            ]
            if (
                {r.rule_ref: r.applicable_subject_refs for r in matched.rule_scores}
                != expected
                or len(policies) != 1
                or any(
                    policies[0].get(field) != getattr(matched, field)
                    for field in (
                        "protocol",
                        "mode",
                        "subject_threshold",
                        "rule_threshold",
                        "subject_calibration",
                        "rule_calibration",
                    )
                )
            ):
                raise CallFailure("INVALID_MATCHED_RULE")
        if isinstance(matched, N02SubjectSelection):
            policies = [
                p.prompt
                for p in manifest.prompts
                if p.prompt.get("purpose") == "n02_selection"
            ]
            expected_matches = [
                RuleMatch(rule_ref=rule.rule_ref, subject_refs=subjects)
                for rule in manifest.selection
                if (
                    subjects := [
                        s
                        for s in rule.applicable_subject_refs
                        if s in matched.detected_subjects
                    ]
                )
            ]
            covered = {
                lock.ref
                for lock in d.bundle.source_assets
                if lock.asset_type == "subject"
            }
            if not set(matched.detected_subjects) <= covered:
                raise CallFailure("INVALID_MATCHED_RULE")
            if task_mode is not None:
                if matched.matches or isinstance(matched, N02TaskSubjectSelection):
                    raise CallFailure("INVALID_MATCHED_RULE")
                assigned = {row.rule_ref for row in expected_matches}
                matched = N02TaskSubjectSelection.model_validate(
                    matched.model_dump()
                    | {
                        "scene_rules": manifest.selection,
                        "matches": expected_matches,
                        "rules_without_detected_subject": sorted(
                            (
                                rule.rule_ref
                                for rule in manifest.selection
                                if rule.rule_ref not in assigned
                            ),
                            key=lambda ref: ref.asset_id,
                        ),
                    }
                )
            elif (
                len(policies) != 1
                or policies[0].get("mode") != matched.mode
                or matched.matches != MatchedRuleSet(matches=expected_matches).matches
            ):
                raise CallFailure("INVALID_MATCHED_RULE")
        verify_matches(d, matched)
        nodes.append(
            NodeExecutionRecord(
                stage="n02",
                status="completed",
                key=req.key,
                source_ref=req.key.logical_request_digest,
            )
        )
        trace = updated(trace, matched=matched, nodes=nodes)
        if matched.matches:
            stage = "n03"
            profiles = manifest.graph.grounding_profiles
            if n02_version in (
                "stage1-n02-selection/2",
                "stage1-n02-selection/3",
                "stage1-n02-selection/4",
            ):
                detected_for_grounding = {
                    subject
                    for match in matched.matches
                    for subject in match.subject_refs
                }
                profiles = [
                    p for p in profiles if p.subject_ref in detected_for_grounding
                ]
            req = d.request(
                GroundingInput(
                    matched=MatchedRuleSet(matches=matched.matches), profiles=profiles
                )
            )
            grounding = index_grounding(
                (await d.call(d.render(req), GroundingReply)).grounding
            )
            allowed = {
                p.subject_ref
                for p in (
                    profiles
                    if task_mode is not None
                    else manifest.graph.grounding_profiles
                )
            }
            if grounding.image_execution_id != image or any(
                t.subject_ref not in allowed
                or (
                    t.bbox is not None
                    and (t.bbox[2] > quality.width or t.bbox[3] > quality.height)
                )
                for t in grounding.rows
            ):
                raise CallFailure("INVALID_GROUNDING")
            nodes.append(
                NodeExecutionRecord(
                    stage="n03",
                    status="completed",
                    key=req.key,
                    source_ref=grounding.catalog_digest,
                )
            )
        else:
            grounding = GroundingResult(image_execution_id=image, rows=[])
            skip(["n03"], "SKIPPED_CLEAN_FRAME")
    except (CallFailure, ValueError) as exc:
        reason = (
            exc.reason
            if isinstance(exc, CallFailure)
            else ("INVALID_GROUNDING" if stage == "n03" else "INVALID_MATCHED_RULE")
        )
        nodes.append(
            NodeExecutionRecord(
                stage=stage,
                status="failed",
                reason=reason,
                key=req.key,
                source_ref=req.key.logical_request_digest,
            )
        )
        skip(
            (["n03"] if stage == "n02" else [])
            + ["planner", "n04", "n05", "n06", "ast", "comparator"],
            reason,
        )
        issue = ExecutionIssue(
            stage=stage, code=reason, source_ref=req.key.logical_request_digest
        )
        return result(
            updated(trace, nodes=nodes, issues=[issue]),
            status="failed",
            code="n02_failed" if stage == "n02" else "n03_failed",
            reason=reason,
        )
    plan = prepare_graph_plan(d, matched, grounding)
    if isinstance(plan, ImageExecutionProtocolFailure):
        return plan
    nodes.append(
        NodeExecutionRecord(
            stage="planner", status="completed", source_ref=plan.plan_digest
        )
    )
    trace = updated(trace, plan=plan, nodes=nodes)
    if not plan.base.active_evaluations:
        reason = "NO_MATCHED_RULES_OR_NO_ACTIVE_EVALUATIONS"
        skip(["n04", "n05", "n06", "ast", "comparator"], reason)
        return await terminal_hooks(
            d,
            result(
                updated(trace, nodes=nodes),
                status="succeeded",
                outcome="clean_frame",
                reason=reason,
            ),
        )
    n04, n05 = await asyncio.gather(
        execute_observations(d, plan, quality), execute_tools(d, plan)
    )
    if d.bound.requires_score_tool_proof:
        n05 = ScoringToolExecution(
            summary=n05.summary, entries=n05.entries, issued_bundle=d.bundle
        )
    issues = [i for r in n05.entries for i in r.issues]
    if n04.preparation_issue:
        issues.append(n04.preparation_issue)
    if isinstance(n04, CompactN04RetrySummary):
        issues.extend(
            ExecutionIssue(
                stage="n04",
                code=attempt.issue,
                source_ref=attempt.attempt_id,
                attempt_index=attempt.index,
                path=f"shards/{shard.shard.ordinal}",
            )
            for shard in n04.shards
            for attempt in shard.attempts
            if attempt.issue
        )
    else:
        for attempt in n04.attempts:
            if isinstance(attempt, ModelObservationAttemptRecord):
                issues.extend(attempt.issues)
                if attempt.envelope:
                    issues.extend(attempt.envelope.issues)
    nodes.extend(
        [
            NodeExecutionRecord(
                stage="n04",
                status=n04.retry_state,
                source_ref=n04.final_attempt_id or plan.plan_digest,
            ),
            NodeExecutionRecord(
                stage="n05",
                status=n05.summary.final_status,
                source_ref=n05.summary.execution_id,
            ),
        ]
    )
    trace = updated(
        trace,
        nodes=nodes,
        n04=n04,
        n05=n05,
        issues=sorted(issues, key=lambda i: i.sort_key),
    )
    if n04.retry_state != "converged":
        skip(["n06", "ast", "comparator"], n04.retry_state)
        if isinstance(n04, CompactN04RetrySummary):
            failed = [
                shard.attempts[-1].issue
                for shard in n04.shards
                if shard.attempts[-1].issue
            ]
            unavailable = not failed or all(
                reason in ("unavailable", "request_failed", "timeout")
                for reason in failed
            )
        else:
            final = n04.attempts[-1] if n04.attempts else None
            unavailable = (
                final is None or final.final_reconciliation_status == "unavailable"
            )
        return result(
            updated(trace, nodes=nodes),
            status="failed",
            code="n04_capacity_exceeded"
            if n04.retry_state == "capacity_exceeded"
            else "n04_unavailable"
            if unavailable
            else "n04_reconciliation_failed",
            reason=n04.retry_state,
        )
    rejected = admit_judgment(d, matched, plan, n04, n05, quality)
    if rejected:
        return updated(rejected, archive=trace)
    context = request_context(d, plan, n04, n05)
    targets = sorted({e.target_instance_id for e in plan.base.active_evaluations})
    async with asyncio.TaskGroup() as group:
        n06_job = group.create_task(execute_n06(d, plan, n04, n05, context))
        ast_jobs = [
            group.create_task(evaluate_and_archive(d, trace, context, t))
            for t in targets
        ]
    n06 = n06_job.result()
    transferred = [j.result() for j in ast_jobs]
    receipts = [r for _, r, _ in transferred if r is not None]
    errors = [i for _, _, i in transferred if i is not None]
    nodes.extend(
        [
            NodeExecutionRecord(
                stage="ast", status="completed", source_ref=plan.plan_digest
            ),
            NodeExecutionRecord(
                stage="n06",
                status=n06.failure_code or "completed",
                key=n06.key,
                source_ref=n06.raw_response_ref or n06.key.logical_request_digest,
            ),
        ]
    )
    if d.bound.object_rule_matching:
        skip(["comparator"], "OBJECT_RULE_MATCH_PROTOCOL")
    if isinstance(n06, ObjectMatchWireArchiveFailure):
        issues.append(
            ExecutionIssue(
                stage="n06", code=n06.subcode, source_ref=n06.key.logical_request_digest
            )
        )
    trace = updated(trace, nodes=nodes, n06=n06, receipts=receipts, issues=issues)
    return await deliver(d, trace, context, [a for a, _, _ in transferred], errors)
