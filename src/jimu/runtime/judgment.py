"""Shared evidence indexes and a single N06 invocation for the issued target subset."""

from jimu.contracts import (
    AssetVersionRef,
    FinalFactRecord,
    GraphImagePlan,
    IndexedEvidence,
    JEVInput,
    LogicalNodeRequest,
    N06Observation,
    N06RequestContext,
    ObservationFactEvidenceRef,
    RuntimeTargetReferenceCatalog,
    ToolExecutionEnvelope,
    ToolFactEvidenceRef,
    VisualRegionRef,
    WireReply,
)
from jimu.contracts.adapter_io import ScopedJEVInput
from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.execution_archive import (
    ImageExecutionArchive,
    ObjectMatchObservation,
    ScopedObjectMatchObservation,
)
from jimu.contracts.object_matching import ScopedObjectMatchRequest
from jimu.contracts.observation_execution import (
    ObservationSummary,
    RuleObservationEvidence,
    rule_observation_evidence,
)
from jimu.contracts.wp_a2_runtime import EvidenceRef

from .adapters import ArchiveConflict, ExecutionArchive
from .dispatch import CallFailure, Dispatch
from .n06_ranking import N06ImageFailure, _validate_n06_output, validate_n06_output
from .object_matching import (
    MatchImageFailure,
    _reconcile_scores,
    execute_object_matching,
)
from .observation_executor import final_observations


def _observations_for_jev(
    d: Dispatch,
    plan: GraphImagePlan,
    n04: ObservationSummary,
) -> tuple[list[FinalFactRecord], list[RuleObservationEvidence] | None]:
    facts = final_observations(n04)
    if not d.bound.rule_scoped_n06:
        return facts, None
    rows = rule_observation_evidence(n04, d.bound, plan)
    scoped = {item.fact.fact_id: item.fact for row in rows for item in row.observations}
    indexed = {f.fact_id: f for f in facts if f.fact_id in scoped}
    indexed.update(scoped)
    return list(indexed.values()), rows


def request_context(
    d: Dispatch,
    plan: GraphImagePlan,
    n04: ObservationSummary,
    n05: ToolExecutionEnvelope,
) -> N06RequestContext:
    image = d.image.image_execution_id
    issued = {r.target_instance_id for r in plan.n06_request_catalog.entries}
    visual: list[EvidenceRef] = [
        VisualRegionRef(
            source="visual",
            image_execution_id=image,
            evidence_id=t.visual_anchor,
            bbox_xyxy=[float(v) for v in t.bbox],
        )
        for t in sorted(plan.grounding_catalog.rows, key=lambda t: t.visual_anchor)
        if t.bbox is not None and t.target_instance_id in issued
    ]
    observations: list[EvidenceRef] = []
    facts, _ = _observations_for_jev(d, plan, n04)
    for f in facts:
        ref = f.fact_ref
        if (
            f.status in ("KNOWN", "UNKNOWN", "NULL")
            and ref.target_instance_id
            and ref.question_ref
            and ref.field_key
        ):
            observations.append(
                ObservationFactEvidenceRef(
                    source="observation",
                    image_execution_id=image,
                    fact_id=f.fact_id,
                    target_instance_id=ref.target_instance_id,
                    question_ref=ref.question_ref,
                    field_key=ref.field_key,
                )
            )
    tools: list[EvidenceRef] = []
    for row in n05.entries:
        for f in row.facts:
            ref = f.fact_ref
            if (
                f.status in ("KNOWN", "UNKNOWN", "NULL")
                and ref.tool_ref
                and ref.step_key
                and ref.fact_key
            ):
                tools.append(
                    ToolFactEvidenceRef(
                        source="tool",
                        image_execution_id=image,
                        fact_id=f.fact_id,
                        target_instance_id=ref.target_instance_id,
                        scope=ref.scope,
                        tool_ref=ref.tool_ref,
                        step_key=ref.step_key,
                        fact_key=ref.fact_key,
                    )
                )
    indexed = [
        IndexedEvidence(evidence_index=i, evidence_ref=ref)
        for source in (visual, observations, tools)
        for i, ref in enumerate(source)
    ]
    return N06RequestContext(
        bundle_digest=d.bundle.bundle_digest,
        category_catalog=d.bundle.category_catalog,
        target_catalog=RuntimeTargetReferenceCatalog.model_validate(
            plan.n06_request_catalog.model_dump()
        ),
        active_evaluations=plan.base.active_evaluations,
        evidence_catalog=indexed,
        question_refs=[
            a.ref for a in d.bundle.source_assets if a.asset_type == "question"
        ],
        tool_refs=[a.ref for a in d.bundle.source_assets if a.asset_type == "tool"],
        ranking_policy=d.bundle.ranking_policy,
        non_violation_mapping_policy=d.bundle.mapping_policy,
    )


def _observation_grants(
    rows: list[RuleObservationEvidence],
) -> dict[str, set[AssetVersionRef]]:
    grants: dict[str, set[AssetVersionRef]] = {}
    for row in rows:
        for item in row.observations:
            grants.setdefault(item.fact.fact_id, set()).add(row.rule_ref)
    return grants


async def execute_n06(
    d: Dispatch,
    plan: GraphImagePlan,
    n04: ObservationSummary,
    n05: ToolExecutionEnvelope,
    context: N06RequestContext,
) -> N06Observation | ObjectMatchObservation:
    if d.bound.object_rule_matching:
        return await execute_object_matching(d, plan, n04, n05)
    facts, rows = _observations_for_jev(d, plan, n04)
    issued = {t.target_instance_id for t in context.target_catalog.entries}
    payload = JEVInput(
        plan_digest=plan.plan_digest,
        context=context,
        candidates=d.manifest.selection,
        grounding=[
            r for r in plan.grounding_catalog.rows if r.target_instance_id in issued
        ],
        facts=facts + [f for r in n05.entries for f in r.facts],
        tool_execution=n05,
    )
    if rows is not None:
        payload = ScopedJEVInput(**payload.model_dump(), rule_observations=rows)
    req = d.request(payload)
    pre = None
    raw = None
    try:
        rendered = d.render(req)
        pre = d.capacity(rendered)
        if pre.exceeded:
            return N06Observation(
                failure_code="n06_capacity_exceeded",
                subcode=None,
                transport_reason=None,
                raw_response_ref=None,
                outcomes=[],
                preflight=pre,
                key=req.key,
            )
        reply = await d.call(rendered, WireReply)
        raw = d.archive.put_wire(reply.raw_text.encode())
        if rows is not None:
            outcomes = _validate_n06_output(
                reply.raw_text,
                context,
                _observation_grants(rows),
                output_truncated=reply.output_truncated,
            )
        else:
            outcomes = validate_n06_output(
                reply.raw_text, context, output_truncated=reply.output_truncated
            )
        return N06Observation(
            failure_code=None,
            subcode=None,
            transport_reason=None,
            raw_response_ref=raw,
            outcomes=outcomes,
            preflight=pre,
            key=req.key,
        )
    except (CallFailure, N06ImageFailure) as exc:
        return N06Observation(
            failure_code="n06_failed",
            subcode=exc.error_code.value if isinstance(exc, N06ImageFailure) else None,
            transport_reason=exc.reason if isinstance(exc, CallFailure) else None,
            raw_response_ref=raw,
            outcomes=[],
            preflight=pre,
            key=req.key,
        )


def verify_scoped_n06_archive(
    store: ExecutionArchive,
    archive: ImageExecutionArchive,
) -> None:
    """Verify durable rule assignments and replay the reconciled citation wire."""
    observation = archive.n06
    if not archive.bound.rule_scoped_n06 or observation is None:
        return
    plan, n04 = archive.plan, archive.n04
    assert plan is not None and n04 is not None
    request_ref = observation.key.logical_request_digest
    raw = store.get_wire(request_ref)
    if raw is None:
        raise ArchiveConflict("scoped N06 logical request is unreadable")
    request = LogicalNodeRequest.model_validate_json(raw)
    payload = request.payload
    if (
        canonical_bytes(request) != raw
        or request.deployment_digest != archive.deployment_digest
        or request.image.image_execution_id != archive.image_execution_id
        or request.image.image_input_digest != archive.image_input_digest
        or not isinstance(payload, (ScopedJEVInput, ScopedObjectMatchRequest))
        or payload.plan_digest != plan.plan_digest
        or payload.rule_observations
        != rule_observation_evidence(n04, archive.bound, plan)
    ):
        raise ArchiveConflict(
            "scoped N06 request differs from final exact rule evidence"
        )
    if isinstance(observation, ObjectMatchObservation) and payload != observation.task:
        raise ArchiveConflict(
            "archived scoring request differs from the issued request"
        )
    if observation.failure_code:
        return
    ref = observation.raw_response_ref
    response = store.get_wire(ref) if ref else None
    if response is None:
        raise ArchiveConflict("scoped N06 reply is unreadable")
    try:
        if isinstance(observation, N06Observation) and isinstance(
            payload, ScopedJEVInput
        ):
            outcomes = _validate_n06_output(
                response,
                payload.context,
                _observation_grants(payload.rule_observations),
            )
            matches = outcomes == observation.outcomes
        elif isinstance(observation, ScopedObjectMatchObservation) and isinstance(
            payload, ScopedObjectMatchRequest
        ):
            objects, citations = _reconcile_scores(
                response.decode(), payload, request_ref
            )
            matches = (objects, citations) == (
                observation.objects,
                observation.citations,
            )
        else:
            matches = False
    except (N06ImageFailure, MatchImageFailure, UnicodeError) as exc:
        raise ArchiveConflict("scoped N06 reply cannot reproduce disposition") from exc
    if not matches:
        raise ArchiveConflict("scoped N06 reply differs from archived disposition")
