"""WP-A2 two-stage validation, evidence resolution, ranking and policy mapping."""

from collections import defaultdict
from collections.abc import Collection
from operator import attrgetter

from pydantic import ValidationError

from jimu.contracts.base import AssetVersionRef, require_unique, revalidate
from jimu.contracts.wp_a2_runtime import (
    _SCORE_VERDICTS,
    BundleCategoryEntry,
    EvidenceRef,
    IsolatedCategoryRecord,
    N06RankingPolicy,
    NonViolationMappingAudit,
    NonViolationMappingPolicy,
    ObservationFactEvidenceRef,
    ResolvedCategoryCandidate,
    RuntimeRankedCategory,
    TargetJEVJudgment,
    TargetReferenceEntry,
    ToolFactEvidenceRef,
    TopVerdictValue,
    _evidence_by_identity,
    _score_order,
)
from jimu.contracts.wp_a2_validation import N06RequestContext, TargetValidationOutcome
from jimu.contracts.wp_a2_wire import (
    N06_ERROR_LEVELS,
    N06ErrorCode,
    N06RawEnvelope,
    RawCategoryEvidence,
    RawTargetJEVResult,
)


def rank_candidates(
    policy: N06RankingPolicy,
    candidates: list[ResolvedCategoryCandidate],
    active_ids: Collection[str],
) -> tuple[
    list[RuntimeRankedCategory],
    list[RuntimeRankedCategory],
    list[IsolatedCategoryRecord],
]:
    require_unique((c.category_index for c in candidates), "category_index")
    require_unique((c.category_id for c in candidates), "category_id")
    eligible = sorted(
        (c for c in candidates if c.category_id in active_ids),
        key=attrgetter("sort_key"),
    )
    raw = [
        RuntimeRankedCategory(rank=i, **c.model_dump())
        for i, c in enumerate(eligible, 1)
    ]
    active = [c for c in raw if c.score >= policy.min_candidate_score][: policy.top_k]
    isolated = [
        IsolatedCategoryRecord(
            category_index=c.category_index,
            category_id=c.category_id,
            score=c.score,
            model_position=c.model_position,
            reason_code="category_out_of_active_scope",
        )
        for c in candidates
        if c.category_id not in active_ids
    ]
    return raw, active, isolated


def aggregate_evidence(ranking: list[RuntimeRankedCategory]) -> list[EvidenceRef]:
    return list(
        _evidence_by_identity(
            ref for row in ranking for ref in row.evidence_refs
        ).values()
    )


def resolve_top_verdict(
    active_ranking: list[RuntimeRankedCategory],
    non_violation_score: float,
    policy: NonViolationMappingPolicy,
) -> tuple[TopVerdictValue, NonViolationMappingAudit]:
    top1 = active_ranking[0].score if active_ranking else None
    order = _score_order(
        top1,
        non_violation_score,
        policy.margin,
        policy.empty_ranking_non_violation_threshold,
    )
    verdict = _SCORE_VERDICTS[order]
    return verdict, NonViolationMappingAudit(
        top1_score=top1,
        non_violation_score=non_violation_score,
        margin=policy.margin,
        empty_ranking_non_violation_threshold=policy.empty_ranking_non_violation_threshold,
        active_ranking_empty=not active_ranking,
        resolved_verdict=verdict,
    )


class N06ImageFailure(ValueError):
    failure_code = "N06_FAILED"

    def __init__(self, error_code: N06ErrorCode) -> None:
        if "IMAGE" not in N06_ERROR_LEVELS[error_code]:
            raise ValueError(f"{error_code.value} is not an image-level error")
        super().__init__(error_code.value)
        self.error_code = error_code


def _schema_errors(exc: ValidationError) -> list[N06ErrorCode]:
    codes = []
    for err in exc.errors():
        loc, value = err["loc"], err["input"]
        if (
            ("score" in loc or "non_violation_score" in loc)
            and type(value) in (int, float)
            and not 0 <= value <= 1
        ):
            codes.append(N06ErrorCode.N06_SCORE_OUT_OF_RANGE)
        elif "category_index" in loc:
            codes.append(N06ErrorCode.N06_CATEGORY_INDEX_INVALID)
        elif "evidence" in loc and err["type"] != "extra_forbidden":
            codes.append(N06ErrorCode.N06_EVIDENCE_REFERENCE_INVALID)
        else:
            codes.append(N06ErrorCode.N06_SCHEMA_VALIDATION_FAILED)
    return codes


def _category_errors(
    item: dict[str, object], categories: dict[int, BundleCategoryEntry]
) -> list[N06ErrorCode]:
    # This check is independent of score validation. §9 Case 04 records both causes.
    rows = item.get("ranked_categories")
    if not isinstance(rows, list):
        return []
    indices = [
        r["category_index"]
        for r in rows
        if isinstance(r, dict) and type(r.get("category_index")) is int
    ]
    codes = []
    if any(i not in categories for i in indices):
        codes.append(N06ErrorCode.N06_CATEGORY_INDEX_INVALID)
    if len(indices) != len(set(indices)):
        codes.append(N06ErrorCode.N06_DUPLICATE_CATEGORY)
    return codes


def _resolve_evidence(
    wire: RawCategoryEvidence,
    catalog: dict[tuple[str, int], list[EvidenceRef]],
    target_id: str,
    context: N06RequestContext,
    rule_ref: AssetVersionRef,
    grants: dict[str, set[AssetVersionRef]] | None,
) -> list[EvidenceRef]:
    refs: list[EvidenceRef] = []
    for source, indices in (
        ("visual", wire.visual_evidence_indices),
        ("observation", wire.observation_evidence_indices),
        ("tool", wire.tool_evidence_indices),
    ):
        require_unique(indices, "evidence index")
        for index in indices:
            matches = catalog.get((source, index), [])
            if len(matches) != 1:
                raise ValueError("evidence index does not resolve uniquely")
            ref = matches[0]
            if ref.image_execution_id != context.target_catalog.image_execution_id:
                raise ValueError("evidence image mismatch")
            if isinstance(ref, ObservationFactEvidenceRef):
                if (
                    ref.target_instance_id != target_id
                    or ref.question_ref not in context.question_refs
                    or (
                        grants is not None
                        and rule_ref not in grants.get(ref.fact_id, set())
                    )
                ):
                    raise ValueError("observation target or producer version mismatch")
            if isinstance(ref, ToolFactEvidenceRef):
                if (
                    ref.target_instance_id not in (None, target_id)
                    or ref.tool_ref not in context.tool_refs
                ):
                    raise ValueError("tool target or producer version mismatch")
            refs.append(ref)
    return refs


def _outcome(
    item: dict[str, object],
    target: TargetReferenceEntry,
    context: N06RequestContext,
    categories: dict[int, BundleCategoryEntry],
    evidence: dict[tuple[str, int], list[EvidenceRef]],
    grants: dict[str, set[AssetVersionRef]] | None,
) -> TargetValidationOutcome:
    codes: list[N06ErrorCode] = []
    try:
        wire = RawTargetJEVResult.model_validate(item)
    except ValidationError as exc:
        codes.extend(_schema_errors(exc))
        wire = None
    codes.extend(_category_errors(item, categories))
    candidates = []
    if wire is not None and not codes:
        for position, entry in enumerate(wire.ranked_categories):
            category = categories[entry.category_index]
            try:
                refs = _resolve_evidence(
                    entry.evidence,
                    evidence,
                    target.target_instance_id,
                    context,
                    category.rule_ref,
                    grants,
                )
            except ValueError:
                codes.append(N06ErrorCode.N06_EVIDENCE_REFERENCE_INVALID)
                break
            candidates.append(
                ResolvedCategoryCandidate(
                    **category.model_dump(),
                    score=entry.score,
                    model_position=position,
                    reasoning=entry.reasoning,
                    evidence_refs=refs,
                )
            )
    if wire is None or codes:
        return TargetValidationOutcome(
            target_ref_index=target.target_ref_index,
            status="JEV_FAILED",
            jev_judgment=None,
            error_codes=list(dict.fromkeys(codes)),
        )

    active_ids = {
        e.category_id
        for e in context.active_evaluations
        if e.target_instance_id == target.target_instance_id
    }
    policy = context.ranking_policy
    mapping = context.non_violation_mapping_policy
    raw, active, isolated = rank_candidates(policy, candidates, active_ids)
    verdict, audit = resolve_top_verdict(active, wire.non_violation_score, mapping)
    try:
        aggregate = aggregate_evidence(raw)
    except ValueError:
        return TargetValidationOutcome(
            target_ref_index=target.target_ref_index,
            status="JEV_FAILED",
            jev_judgment=None,
            error_codes=[N06ErrorCode.N06_EVIDENCE_REFERENCE_INVALID],
        )
    judgment = TargetJEVJudgment(
        image_execution_id=context.target_catalog.image_execution_id,
        target_instance_id=target.target_instance_id,
        target_kind=target.target_kind,
        bundle_digest=context.bundle_digest,
        category_catalog_digest=context.category_catalog.catalog_digest,
        ranking_policy_ref=policy.asset_ref,
        non_violation_mapping_policy_ref=mapping.asset_ref,
        raw_ranking=raw,
        active_ranking=active,
        isolated_categories=isolated,
        non_violation_score=wire.non_violation_score,
        top_verdict=verdict,
        mapping_audit=audit,
        evidence_refs=aggregate,
    )
    return TargetValidationOutcome(
        target_ref_index=target.target_ref_index,
        status="SUCCEEDED",
        jev_judgment=judgment,
        error_codes=[],
    )


def validate_n06_output(
    raw_text: str | bytes,
    context: N06RequestContext,
    *,
    output_truncated: bool = False,
) -> list[TargetValidationOutcome]:
    return _validate_n06_output(
        raw_text,
        context,
        None,
        output_truncated=output_truncated,
    )


def _validate_n06_output(
    raw_text: str | bytes,
    context: N06RequestContext,
    grants: dict[str, set[AssetVersionRef]] | None,
    *,
    output_truncated: bool = False,
) -> list[TargetValidationOutcome]:
    context = revalidate(N06RequestContext, context)
    if output_truncated:
        raise N06ImageFailure(N06ErrorCode.N06_OUTPUT_TRUNCATED)
    try:
        envelope = N06RawEnvelope.model_validate_json(raw_text)
    except ValidationError as exc:
        code = (
            N06ErrorCode.N06_JSON_PARSE_FAILED
            if exc.errors()[0]["type"] == "json_invalid"
            else N06ErrorCode.N06_SCHEMA_VALIDATION_FAILED
        )
        raise N06ImageFailure(code) from exc
    expected = {t.target_ref_index: t for t in context.target_catalog.entries}
    by_target: dict[int, list[dict[str, object]]] = defaultdict(list)
    for item in envelope.results:
        index = item.get("target_ref_index")
        if type(index) is not int or index not in expected:
            raise N06ImageFailure(N06ErrorCode.N06_TARGET_REFERENCE_INVALID)
        by_target[index].append(item)

    categories = {c.category_index: c for c in context.category_catalog.entries}
    evidence: dict[tuple[str, int], list[EvidenceRef]] = defaultdict(list)
    for entry in context.evidence_catalog:
        evidence[entry.evidence_ref.source, entry.evidence_index].append(
            entry.evidence_ref
        )
    outcomes = []
    for index, target in sorted(expected.items()):
        rows = by_target[index]
        if len(rows) == 1:
            outcomes.append(
                _outcome(rows[0], target, context, categories, evidence, grants)
            )
        else:
            outcomes.append(
                TargetValidationOutcome(
                    target_ref_index=index,
                    jev_judgment=None,
                    status="JEV_FAILED" if rows else "JEV_MISSING_TARGET",
                    error_codes=[
                        N06ErrorCode.N06_DUPLICATE_TARGET
                        if rows
                        else N06ErrorCode.N06_TARGET_MISSING
                    ],
                )
            )
    return outcomes
