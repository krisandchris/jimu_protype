"""Reconcile rule judgments against a target's active evaluations (WP-A4)."""

from jimu.contracts import (
    CategoryCoverage,
    RuleJudgment,
    RuleJudgmentStatus,
    RuleTargetEvaluation,
    TargetASTSummary,
)
from jimu.contracts.base import require_unique


def aggregate_judgments(
    image_execution_id: str,
    target_instance_id: str,
    evaluations: list[RuleTargetEvaluation],
    judgments: list[RuleJudgment],
) -> TargetASTSummary:
    require_unique((e.category_id for e in evaluations), "expected category")
    require_unique((e.rule_ref.asset_id for e in evaluations), "expected rule")
    if any(e.target_instance_id != target_instance_id for e in evaluations):
        raise ValueError("expected evaluation target mismatch")
    require_unique((j.category_id for j in judgments), "rule judgment")
    expected = {e.category_id: e.rule_ref for e in evaluations}
    if expected != {j.category_id: j.rule_ref for j in judgments}:
        raise ValueError("judgments do not match active category and rule versions")
    if any(
        (j.image_execution_id, j.target_instance_id)
        != (image_execution_id, target_instance_id)
        for j in judgments
    ):
        raise ValueError("rule judgment image or target identity mismatch")
    ordered = sorted(judgments, key=lambda j: j.category_id)
    partitions: dict[RuleJudgmentStatus, list[str]] = {
        "TRIGGERED": [],
        "NON_TRIGGERED": [],
        "UNCERTAIN": [],
        "FAILED": [],
    }
    for j in ordered:
        partitions[j.status].append(j.category_id)
    coverage = CategoryCoverage(
        active_count=len(ordered),
        triggered_count=len(partitions["TRIGGERED"]),
        non_triggered_count=len(partitions["NON_TRIGGERED"]),
        uncertain_count=len(partitions["UNCERTAIN"]),
        failed_count=len(partitions["FAILED"]),
    )
    return TargetASTSummary(
        image_execution_id=image_execution_id,
        target_instance_id=target_instance_id,
        aggregation_status=coverage.aggregation_status,
        triggered_categories=partitions["TRIGGERED"],
        non_triggered_categories=partitions["NON_TRIGGERED"],
        uncertain_categories=partitions["UNCERTAIN"],
        failed_categories=partitions["FAILED"],
        rule_judgment_refs=[j.rule_trace_ref for j in ordered],
        category_coverage=coverage,
    )
