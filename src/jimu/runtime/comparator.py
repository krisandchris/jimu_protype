"""WP-A5 comparison against the policy revisions locked by the Bundle/Planner."""

from jimu.contracts import (
    ASTResultAvailability,
    CategoryEvidenceCompleteness,
    ComparatorPolicyLock,
    ComparisonProtocolFailure,
    ComparisonProvenance,
    ComparisonStatus,
    JEVResultAvailability,
    PerCategoryDiff,
    RuntimeRankedCategory,
    TargetASTSummary,
    TargetComparisonResult,
    TargetJEVJudgment,
    TopKMetrics,
)
from jimu.contracts.wp_a5_comparison import (
    AVAILABILITY_STATUS,
    CATEGORY_DIFF_TYPES,
    ComparisonErrorCode,
    _ast_status_constraint,
    _SourceMismatch,
    _validate_materialized_jev,
)

__all__ = ["compare_target"]


def _jev_semantics_valid(jev_judgment: TargetJEVJudgment) -> bool:
    try:
        _validate_materialized_jev(jev_judgment)
    except ValueError:
        return False
    return jev_judgment.top_verdict != "VIOLATION" or bool(jev_judgment.active_ranking)


def _compare_available_ast(
    jev: TargetJEVJudgment | None, ast: TargetASTSummary
) -> ComparisonStatus:
    ast_status = _ast_status_constraint(ast)
    if jev is None:
        return ast_status or "JEV_FAILED"
    if ast_status == "AST_FAILED" or ast_status == "AST_PARTIAL_FAILED":
        return ast_status
    if jev.top_verdict == "UNCERTAIN":
        return "BOTH_UNCERTAIN" if ast_status == "AST_UNCERTAIN" else "JEV_UNCERTAIN"
    if ast_status is not None:
        return ast_status

    triggered = set(ast.triggered_categories)
    ranked = {c.category_id for c in jev.effective_ranking}
    if not triggered or not ranked:
        return "EXISTENCE_CONFLICT" if triggered or ranked else "AGREE_NON_VIOLATION"
    if not triggered & ranked:
        return "CATEGORY_CONFLICT"
    if not triggered <= ranked:
        return "CATEGORY_SET_PARTIAL_MATCH"
    return "AGREE_TOP1" if triggered == ranked else "AGREE_TOPK_RANK_DIFF"


def _topk_metrics(
    ranking: list[RuntimeRankedCategory], triggered: list[str]
) -> TopKMetrics:
    a = set(triggered)
    j = {r.category_id for r in ranking}
    n = len(a & j)
    return TopKMetrics(
        top1_hit=(bool(ranking) and ranking[0].category_id in a) if a else None,
        topk_hit=a <= j if a else None,
        topk_coverage_ratio=n / len(a) if a else None,
        topk_precision_ratio=n / len(j) if j else None,
        ast_triggered_count=len(a),
        jev_active_count=len(j),
        intersection_count=n,
    )


def _category_diffs(
    availability: JEVResultAvailability,
    ranking: list[RuntimeRankedCategory],
    ast: TargetASTSummary | None,
    evidence: list[CategoryEvidenceCompleteness],
) -> list[PerCategoryDiff]:
    candidates = {r.category_id: r for r in ranking}
    statuses = ast.category_statuses if ast else {}
    traces = (
        dict(zip(sorted(statuses), ast.rule_judgment_refs, strict=True)) if ast else {}
    )
    completeness = {e.category_id: e.status for e in evidence}
    diffs = []
    for category in sorted(candidates.keys() | statuses.keys()):
        candidate, status = candidates.get(category), statuses.get(category)
        diffs.append(
            PerCategoryDiff(
                category_id=category,
                jev_rank=candidate.rank if candidate else None,
                jev_score=candidate.score if candidate else None,
                ast_status=status,
                rule_judgment_ref=traces.get(category),
                evidence_completeness_status=completeness.get(category),
                diff_type=CATEGORY_DIFF_TYPES[
                    availability == "AVAILABLE", candidate is not None, status
                ],
            )
        )
    return diffs


def _protocol_failure(
    provenance: ComparisonProvenance, code: ComparisonErrorCode, message: str
) -> ComparisonProtocolFailure:
    refs = [
        provenance.target_planning_snapshot_hash,
        provenance.jev_judgment_ref,
        provenance.ast_summary_ref,
        *provenance.evidence_completeness_refs,
    ]
    return ComparisonProtocolFailure(
        image_execution_id=provenance.image_execution_id,
        target_instance_id=provenance.target_instance_id,
        error_code=code,
        error_message=message,
        source_refs=[ref for ref in refs if ref is not None],
    )


def compare_target(
    *,
    policy_lock: ComparatorPolicyLock,
    provenance: ComparisonProvenance,
    jev_availability: JEVResultAvailability,
    ast_availability: ASTResultAvailability,
    jev_judgment: TargetJEVJudgment | None,
    ast_summary: TargetASTSummary | None,
    evidence_completeness_by_category: list[CategoryEvidenceCompleteness],
    request_policy_lock: ComparatorPolicyLock | None = None,
) -> TargetComparisonResult | ComparisonProtocolFailure:
    """Resolve one target after checking its P0 locks and source identities."""
    if not isinstance(policy_lock, ComparatorPolicyLock):
        raise TypeError("compare_target requires a locked ComparatorPolicyLock")
    if jev_judgment is not None and (
        jev_judgment.ranking_policy_ref != policy_lock.ranking_policy_ref
        or jev_judgment.non_violation_mapping_policy_ref
        != policy_lock.mapping_policy_ref
    ):
        return _protocol_failure(
            provenance,
            "PROVENANCE_MISMATCH",
            "JEV policy revisions differ from the locked snapshot",
        )
    if request_policy_lock is not None and request_policy_lock != policy_lock:
        return _protocol_failure(
            provenance,
            "PROVENANCE_MISMATCH",
            "N06 request policy revisions differ from the locked snapshot",
        )
    try:
        provenance.validate_sources(
            jev_availability,
            ast_availability,
            jev_judgment,
            ast_summary,
            evidence_completeness_by_category,
        )
    except _SourceMismatch as exc:
        return _protocol_failure(provenance, exc.code, str(exc))

    if jev_judgment is not None and not _jev_semantics_valid(jev_judgment):
        jev_availability, jev_judgment = "FAILED", None
        provenance = provenance.model_copy(update={"jev_judgment_ref": None})

    status = AVAILABILITY_STATUS[jev_availability, ast_availability]
    if status is None:
        assert ast_summary is not None
        status = _compare_available_ast(jev_judgment, ast_summary)

    ranking = jev_judgment.effective_ranking if jev_judgment else []
    metrics = None
    if (
        jev_judgment
        and ast_summary
        and ast_summary.aggregation_status == "ALL_SUCCEEDED"
    ):
        metrics = _topk_metrics(ranking, ast_summary.triggered_categories)
    return TargetComparisonResult(
        image_execution_id=provenance.image_execution_id,
        target_instance_id=provenance.target_instance_id,
        jev_availability=jev_availability,
        ast_availability=ast_availability,
        jev_judgment=jev_judgment,
        ast_summary=ast_summary,
        comparison_status=status,
        evidence_completeness_by_category=evidence_completeness_by_category,
        provenance=provenance,
        per_category_diffs=_category_diffs(
            jev_availability, ranking, ast_summary, evidence_completeness_by_category
        ),
        topk_metrics=metrics,
    )
