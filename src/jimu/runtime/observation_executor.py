"""N04 joint request, isolated field reconciliation and final attempt admission."""

import json
from collections import defaultdict
from typing import Literal

from jimu.contracts import (
    CompiledQuestionField,
    ExecutionIssue,
    FactAvailability,
    FinalFactRecord,
    GraphImagePlan,
    ImageQualityAssessment,
    MatchedRuleSet,
    ModelObservationAttemptRecord,
    N04RetrySummary,
    NodeAdapterRequest,
    ObservationAttemptRecord,
    ObservationEnvelope,
    ObservationInput,
    ObservationTaskOutcome,
    RawFieldResult,
    ResolvedFactRef,
    WireReply,
    ZeroTaskReconciliationRecord,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.graph_engineering import CompactExecutionConfig
from jimu.contracts.observation_execution import (
    CompactN04RetrySummary,
    ObservationSummary,
)
from jimu.contracts.wp_a1_trace import FinalFactSnapshot
from jimu.contracts.wp_a1_types import matches_canonical_value

from .dispatch import CallFailure, Dispatch
from .graph_plan import plan_graph_image
from .observation_shards import admit_shards, execute_shards, shard_inputs
from .observation_visual import build_visual
from .wire_json import WireObject, has_duplicate


def zero_record(d: Dispatch, plan: GraphImagePlan) -> ZeroTaskReconciliationRecord:
    if plan.base.observation_tasks or not plan.base.active_evaluations:
        raise ValueError("INVALID_ZERO_TASK_RECONCILIATION")
    ids = (
        d.image.image_execution_id,
        d.bound.deployment_digest,
        d.bundle.bundle_digest,
        plan.plan_digest,
    )
    return ZeroTaskReconciliationRecord(
        kind="zero_task_reconciliation",
        image_execution_id=ids[0],
        deployment_digest=ids[1],
        bundle_digest=ids[2],
        plan_digest=ids[3],
        active_evaluation_count=len(plan.base.active_evaluations),
        expected_task_ids=[],
        task_outcomes=[],
        facts=[],
        attempt_index=0,
        final_attempt_id=ZeroTaskReconciliationRecord.identity(*ids),
        provider_called=False,
        retry_state="converged",
        final_reconciliation_status="completed",
        final_invocation_status=None,
        retry_exhausted=False,
    )


def _observation_input(
    d: Dispatch, plan: GraphImagePlan, quality: ImageQualityAssessment
) -> ObservationInput:
    visual = build_visual(
        plan.grounding_catalog,
        quality,
        d.image.image_input_digest,
        d.manifest.graph.execution_config.som_rendering_version,
    )
    return ObservationInput(
        plan_digest=plan.plan_digest,
        question_catalog=d.bundle.n04_plan.question_catalog,
        target_catalog=plan.base.target_catalog,
        visual=visual,
        tasks=sorted(
            plan.base.observation_tasks,
            key=lambda t: (t.target_index, t.question_index),
        ),
    )


def admit_observation(
    d: Dispatch,
    matched: MatchedRuleSet,
    plan: GraphImagePlan,
    summary: ObservationSummary,
    quality: ImageQualityAssessment,
) -> None:
    checked = plan_graph_image(
        d, matched, plan.grounding_catalog, evaluations=plan.base.active_evaluations
    )
    if checked != plan:
        raise ValueError("GRAPH_PLAN_PROJECTION_MISMATCH")
    if summary.retry_state != "converged" or not plan.base.active_evaluations:
        raise ValueError("joint judgment gate is closed")
    config = d.manifest.graph.execution_config
    if isinstance(summary, CompactN04RetrySummary):
        if not isinstance(config, CompactExecutionConfig):
            raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")
        admit_shards(d, plan, quality, config, summary)
        return
    summary = revalidate(N04RetrySummary, summary)
    record = summary.attempts[-1]
    if isinstance(record, ZeroTaskReconciliationRecord):
        if record != zero_record(d, checked) or (
            isinstance(config, CompactExecutionConfig)
            and shard_inputs(d.bundle, plan, quality.width, quality.height, config)
        ):
            raise ValueError("INVALID_ZERO_TASK_RECONCILIATION")
    elif (
        isinstance(config, CompactExecutionConfig)
        or not checked.base.observation_tasks
        or not record.envelope
        or (
            record.deployment_digest != d.bound.deployment_digest
            or record.plan_digest != checked.plan_digest
            or record.image_execution_id != d.image.image_execution_id
            or record.envelope.expected_task_catalog
            != sorted(
                checked.base.observation_tasks,
                key=lambda t: (t.target_index, t.question_index),
            )
        )
    ):
        raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")
    else:
        body = _observation_input(d, checked, quality)
        if (
            record.envelope.visual != body.visual
            or not summary.preflight
            or summary.preflight.observation_visual != body.visual
        ):
            raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")
        request = d.request(
            body,
            index=record.attempt_index,
            archive_request=False,
        )
        if (
            request.key.attempt_id != record.final_attempt_id
            or request.key.logical_request_digest != record.logical_request_digest
            or record.envelope.question_catalog != d.bundle.n04_plan.question_catalog
            or record.envelope.target_catalog != checked.base.target_catalog
        ):
            raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")


def _field_status(
    f: CompiledQuestionField, values: list[RawFieldResult]
) -> FactAvailability:
    if not values:
        return "MISSING"
    if len(values) != 1:
        return "ERROR"
    v = values[0]
    if v.status == "unknown":
        return "UNKNOWN" if f.unknown_allowed and v.value is None else "ERROR"
    if v.value is None:
        return "NULL" if f.nullable else "ERROR"
    return "KNOWN" if matches_canonical_value(f.value_type, v.value) else "ERROR"


def _reconcile(req: NodeAdapterRequest, text: str, raw_ref: str) -> ObservationEnvelope:
    body = req.logical.payload
    assert isinstance(body, ObservationInput) and req.key.attempt_id
    tasks = {(t.target_index, t.question_index): t for t in body.tasks}
    # Route on the unambiguous indices before validating a task's individual fields.
    # Malformed extra supplier fields cannot invalidate an unrelated issued task.
    try:
        wire = json.loads(text, object_pairs_hook=WireObject)
    except RecursionError as exc:
        raise ValueError("N04 wire exceeds JSON nesting limit") from exc
    if (
        not isinstance(wire, WireObject)
        or wire.duplicates
        or set(wire) != {"results"}
        or not isinstance(wire["results"], list)
    ):
        raise ValueError("invalid N04 wire envelope")
    by_task: dict[tuple[int, int], list[WireObject]] = defaultdict(list)
    issues = []

    def warn(code: str, path: str) -> None:
        issues.append(
            ExecutionIssue(
                stage="n04",
                code=code,
                source_ref=req.key.attempt_id or "",
                path=path,
                severity="warning",
            )
        )

    for r in wire["results"]:
        if not isinstance(r, WireObject):
            raise ValueError("unaddressable N04 response")
        target_index, question_index = r.get("target_index"), r.get("question_index")
        if type(target_index) is not int or type(question_index) is not int:
            raise ValueError("missing or ambiguous N04 task identity")
        k = (target_index, question_index)
        if k not in tasks:
            warn("UNKNOWN_TASK_INDEX", str(k))
        else:
            by_task[k].append(r)
    outcomes = []
    for k, t in tasks.items():
        found = by_task[k]
        fields = body.question_catalog.entries[t.question_index].output_fields
        values: dict[str, list[RawFieldResult]] = defaultdict(list)
        bad_fields: set[str] = set()
        damaged_task = len(found) > 1
        if len(found) == 1:
            row = found[0]
            field_rows = row.get("fields")
            if row.duplicates:
                warn("DUPLICATE_TASK_MEMBER", t.task_id)
            damaged_task = (
                bool(row.duplicates)
                or set(row)
                != {
                    "target_index",
                    "question_index",
                    "fields",
                }
                or not isinstance(field_rows, list)
            )
            if not damaged_task and isinstance(field_rows, list):
                known = {f.field_key for f in fields}
                for item in field_rows:
                    if isinstance(item, WireObject) and "field_key" in item.duplicates:
                        warn("AMBIGUOUS_FIELD_IDENTITY", t.task_id)
                        damaged_task = True
                        continue
                    key = (
                        item.get("field_key") if isinstance(item, WireObject) else None
                    )
                    if not isinstance(key, str) or not key:
                        warn("INVALID_FIELD_KEY", t.task_id)
                    elif key not in known:
                        warn("UNKNOWN_FIELD_KEY", t.task_id + "/" + key)
                    elif has_duplicate(item):
                        warn("DUPLICATE_FIELD_MEMBER", t.task_id + "/" + key)
                        bad_fields.add(key)
                    else:
                        try:
                            values[key].append(RawFieldResult.model_validate(item))
                        except ValueError:
                            bad_fields.add(key)
        facts = []
        for f in fields:
            status: FactAvailability = (
                "ERROR"
                if damaged_task or f.field_key in bad_fields
                else _field_status(f, values[f.field_key])
            )
            fact_ref = ResolvedFactRef(
                source="observation",
                scope="TARGET",
                image_execution_id=req.key.image_execution_id,
                target_instance_id=t.target_instance_id,
                question_ref=t.question_ref,
                field_key=f.field_key,
            )
            facts.append(
                FinalFactRecord(
                    fact_ref=fact_ref,
                    execution_ref=req.key.attempt_id,
                    fact_id="obs:"
                    + digest([req.key.attempt_id, t.task_id, f.field_key]),
                    status=status,
                    value=values[f.field_key][0].value if status == "KNOWN" else None,
                )
            )
        outcomes.append(
            ObservationTaskOutcome(
                task_id=t.task_id,
                facts=facts,
                status="missing"
                if not found
                else "error"
                if damaged_task
                else "partial"
                if any(f.status in ("ERROR", "MISSING") for f in facts)
                else "complete",
            )
        )
    return ObservationEnvelope(
        schema_version="M3.1/1",
        image_execution_id=req.key.image_execution_id,
        invocation_id=req.key.attempt_id,
        attempt_id=req.key.attempt_id,
        question_catalog=body.question_catalog,
        target_catalog=body.target_catalog,
        expected_task_catalog=body.tasks,
        visual=body.visual,
        raw_response_ref=raw_ref,
        task_outcomes=outcomes,
        issues=sorted(issues, key=lambda i: i.sort_key),
    )


def _preparation_failure(
    code: str, source_ref: str, *, details: list[str] | None = None
) -> N04RetrySummary:
    return N04RetrySummary(
        attempts=[],
        final_attempt_id=None,
        retry_state="exhausted",
        retry_exhausted=False,
        preflight=None,
        preparation_issue=ExecutionIssue(
            stage="n04", code=code, source_ref=source_ref, details=details or []
        ),
    )


async def execute_observations(
    d: Dispatch, plan: GraphImagePlan, quality: ImageQualityAssessment
) -> ObservationSummary:
    attempts: list[ObservationAttemptRecord] = []
    config = d.manifest.graph.execution_config
    if isinstance(config, CompactExecutionConfig):
        compact = await execute_shards(d, plan, quality, config)
        if compact is not None:
            return compact
    if not plan.base.observation_tasks:
        zero = zero_record(d, plan)
        return N04RetrySummary(
            attempts=[zero],
            final_attempt_id=zero.final_attempt_id,
            retry_state="converged",
            retry_exhausted=False,
            preflight=None,
        )
    body = _observation_input(d, plan, quality)
    overlay_bytes = body.visual.overlay_svg.encode("utf-8")
    try:
        stored_ref = d.archive.put_wire(overlay_bytes)
    except Exception:
        return _preparation_failure(
            "SOM_ARCHIVE_WRITE_FAILED", body.visual.artifact_ref
        )
    if stored_ref != body.visual.artifact_ref:
        return _preparation_failure(
            "SOM_ARCHIVE_DIGEST_MISMATCH", body.visual.artifact_ref
        )
    first = d.request(body)
    try:
        prepared = d.render(first)
    except CallFailure as exc:
        return _preparation_failure(
            exc.reason, first.key.logical_request_digest, details=exc.details
        )
    pre = d.capacity(prepared)
    if pre.exceeded:
        return N04RetrySummary(
            attempts=[],
            final_attempt_id=None,
            retry_state="capacity_exceeded",
            retry_exhausted=False,
            preflight=pre,
        )
    for index in range(1, config.n04_max_attempts + 1):
        req = d.request(body, index=index)
        attempt = req.key.attempt_id
        assert attempt
        envelope = None
        raw_ref = None
        issues = []
        retryable = False
        inv: Literal["succeeded", "request_failed", "parse_failed"] = "succeeded"
        status: Literal[
            "completed", "partial_completed", "unavailable", "reconciliation_failed"
        ] = "completed"
        try:
            rendered = NodeAdapterRequest(
                key=req.key, logical=req.logical, rendered=prepared.rendered
            )
            reply = await d.call(rendered, WireReply)
            raw_ref = d.archive.put_wire(reply.raw_text.encode())
            if (
                reply.output_truncated
                or reply.catalog_digest != body.question_catalog.catalog_digest
            ):
                raise CallFailure(
                    "OUTPUT_TRUNCATED"
                    if reply.output_truncated
                    else "CATALOG_MISMATCH",
                    retryable=True,
                )
            envelope = _reconcile(req, reply.raw_text, raw_ref)
            if any(t.status != "complete" for t in envelope.task_outcomes):
                status = "partial_completed"
                retryable = config.retry_partial
        except (CallFailure, ValueError) as exc:
            reason = (
                exc.reason
                if isinstance(exc, CallFailure)
                else "INVALID_OBSERVATION_WIRE"
            )
            if reason in ("unavailable", "request_failed", "timeout"):
                inv, status = "request_failed", "unavailable"
            else:
                inv, status = "parse_failed", "reconciliation_failed"
            retryable = exc.retryable if isinstance(exc, CallFailure) else True
            issues.append(
                ExecutionIssue(
                    stage="n04", code=reason, source_ref=attempt, attempt_index=index
                )
            )
        record = ModelObservationAttemptRecord(
            kind="model_observation_attempt",
            image_execution_id=d.image.image_execution_id,
            deployment_digest=d.bound.deployment_digest,
            plan_digest=plan.plan_digest,
            attempt_index=index,
            final_attempt_id=attempt,
            logical_request_digest=req.key.logical_request_digest,
            provider_called=True,
            invocation_status=inv,
            final_reconciliation_status=status,
            envelope=envelope,
            raw_response_ref=raw_ref,
            retryable=retryable,
            issues=issues,
        )
        attempts.append(record)
        if not retryable or index == config.n04_max_attempts:
            return N04RetrySummary(
                attempts=attempts,
                final_attempt_id=attempt,
                retry_state="converged" if envelope else "exhausted",
                retry_exhausted=not envelope
                and retryable
                and index == config.n04_max_attempts,
                preflight=pre,
            )
    raise AssertionError("positive N04 attempt budget")


def final_observations(summary: ObservationSummary) -> list[FinalFactRecord]:
    return [fact for fact in summary.final_facts if isinstance(fact, FinalFactRecord)]


def with_global_views(
    snapshot: FinalFactSnapshot, views: list[FinalFactRecord]
) -> FinalFactSnapshot:
    if not views:
        return snapshot
    keys = {(f.fact_ref.question_ref, f.fact_ref.field_key) for f in views}
    return revalidate(
        FinalFactSnapshot,
        snapshot.model_copy(
            update={
                "facts": [
                    f
                    for f in snapshot.facts
                    if (f.fact_ref.question_ref, f.fact_ref.field_key) not in keys
                ]
                + views
            }
        ),
    )
