"""Shared evidence indexes and a single N06 invocation for the issued target subset."""

from jimu.contracts import (
    GraphImagePlan,
    IndexedEvidence,
    JEVInput,
    N06Observation,
    N06RequestContext,
    ObservationFactEvidenceRef,
    RuntimeTargetReferenceCatalog,
    ToolExecutionEnvelope,
    ToolFactEvidenceRef,
    VisualRegionRef,
    WireReply,
)
from jimu.contracts.execution_archive import ObjectMatchObservation
from jimu.contracts.observation_execution import (
    CompactN04RetrySummary,
    ObservationSummary,
)
from jimu.contracts.wp_a2_runtime import EvidenceRef
from jimu.contracts.wp_a2_validation import (
    GlobalObservationGrant,
    ScopedN06RequestContext,
)

from .dispatch import CallFailure, Dispatch
from .n06_ranking import N06ImageFailure, validate_n06_output
from .object_matching import execute_object_matching
from .observation_executor import final_observations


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
    for f in final_observations(n04):
        ref = f.fact_ref
        if (
            f.status in ("KNOWN", "UNKNOWN", "NULL")
            and (
                ref.target_instance_id is not None
                or isinstance(n04, CompactN04RetrySummary)
            )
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
    context = dict(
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
    if isinstance(n04, CompactN04RetrySummary) and n04.global_rules:
        return ScopedN06RequestContext.model_validate(
            {
                **context,
                "global_observation_grants": [
                    GlobalObservationGrant(
                        question_ref=n04.catalog[key].ref,
                        rule_refs=rows,
                    )
                    for key, rows in sorted(n04.global_rules.items())
                ],
            }
        )
    return N06RequestContext.model_validate(context)


async def execute_n06(
    d: Dispatch,
    plan: GraphImagePlan,
    n04: ObservationSummary,
    n05: ToolExecutionEnvelope,
    context: N06RequestContext,
) -> N06Observation | ObjectMatchObservation:
    if d.bound.object_rule_matching:
        return await execute_object_matching(d, plan, n04, n05)
    issued = {t.target_instance_id for t in context.target_catalog.entries}
    req = d.request(
        JEVInput(
            plan_digest=plan.plan_digest,
            context=context,
            candidates=d.manifest.selection,
            grounding=[
                r for r in plan.grounding_catalog.rows if r.target_instance_id in issued
            ],
            facts=final_observations(n04) + [f for r in n05.entries for f in r.facts],
            tool_execution=n05,
        )
    )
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
