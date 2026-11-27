"""WP-A4 rule judgments, evaluation reconciliation and AST summaries."""

from typing import Literal, Self, TypeAlias

from pydantic import StrictStr, model_validator

from .base import AssetVersionRef, NonNegativeInt, StrictModel, require_unique

RuleJudgmentStatus: TypeAlias = Literal[
    "TRIGGERED", "NON_TRIGGERED", "UNCERTAIN", "FAILED"
]
ASTAggregationStatus: TypeAlias = Literal[
    "ALL_SUCCEEDED", "PARTIAL_FAILED", "ALL_FAILED"
]


class RuleJudgment(StrictModel):
    rule_ref: AssetVersionRef
    category_id: StrictStr
    target_instance_id: StrictStr
    status: RuleJudgmentStatus
    consumed_fact_refs: list[StrictStr]
    unavailable_fact_refs: list[StrictStr]
    rule_trace_ref: StrictStr
    error_code: StrictStr | None
    image_execution_id: StrictStr

    @model_validator(mode="after")
    def validate_error(self) -> Self:
        if self.status == "FAILED" and not self.error_code:
            raise ValueError("a failed judgment requires an error code")
        if self.status != "FAILED" and self.error_code is not None:
            raise ValueError("only a failed judgment can carry an error code")
        return self


class CategoryCoverage(StrictModel):
    active_count: NonNegativeInt
    triggered_count: NonNegativeInt
    non_triggered_count: NonNegativeInt
    uncertain_count: NonNegativeInt
    failed_count: NonNegativeInt

    @model_validator(mode="after")
    def validate_counts(self) -> Self:
        if not self.active_count:
            raise ValueError("zero evaluations use the Clean Frame path")
        if self.active_count != sum(
            (
                self.triggered_count,
                self.non_triggered_count,
                self.uncertain_count,
                self.failed_count,
            )
        ):
            raise ValueError("active count must equal the sum of the four partitions")
        return self

    @property
    def aggregation_status(self) -> ASTAggregationStatus:
        if not self.failed_count:
            return "ALL_SUCCEEDED"
        if self.failed_count == self.active_count:
            return "ALL_FAILED"
        return "PARTIAL_FAILED"


class TargetASTSummary(StrictModel):
    image_execution_id: StrictStr
    target_instance_id: StrictStr
    aggregation_status: ASTAggregationStatus
    triggered_categories: list[StrictStr]
    non_triggered_categories: list[StrictStr]
    uncertain_categories: list[StrictStr]
    failed_categories: list[StrictStr]
    rule_judgment_refs: list[StrictStr]
    category_coverage: CategoryCoverage

    @property
    def category_statuses(self) -> dict[str, RuleJudgmentStatus]:
        statuses: dict[str, RuleJudgmentStatus] = {}
        for status, categories in self._partitions():
            statuses.update((category, status) for category in categories)
        return statuses

    def _partitions(self) -> list[tuple[RuleJudgmentStatus, list[str]]]:
        return [
            ("TRIGGERED", self.triggered_categories),
            ("NON_TRIGGERED", self.non_triggered_categories),
            ("UNCERTAIN", self.uncertain_categories),
            ("FAILED", self.failed_categories),
        ]

    @model_validator(mode="after")
    def validate_partitions(self) -> Self:
        partitions = [categories for _, categories in self._partitions()]
        require_unique(
            (c for categories in partitions for c in categories), "AST category"
        )
        if any(categories != sorted(categories) for categories in partitions):
            raise ValueError("each category partition must be sorted")
        coverage = self.category_coverage
        if [len(p) for p in partitions] != [
            coverage.triggered_count,
            coverage.non_triggered_count,
            coverage.uncertain_count,
            coverage.failed_count,
        ]:
            raise ValueError("category partitions do not match coverage")
        if self.aggregation_status != coverage.aggregation_status:
            raise ValueError("AST aggregation status does not match failed partition")
        if len(self.rule_judgment_refs) != coverage.active_count:
            raise ValueError("one trace reference is required for each active category")
        require_unique(self.rule_judgment_refs, "rule trace reference")
        return self
