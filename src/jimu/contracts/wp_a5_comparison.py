"""WP-A5 target comparison, protocol failures and audit provenance."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal, Self, TypeAlias

from pydantic import (
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from .base import (
    AssetVersionRef,
    FiniteScore,
    NonNegativeInt,
    StrictModel,
)
from .wp_a2_runtime import TargetJEVJudgment
from .wp_a3_evidence import CategoryEvidenceCompleteness, EvidenceCompletenessStatus
from .wp_a4_ast import RuleJudgmentStatus, TargetASTSummary

JEVResultAvailability: TypeAlias = Literal["AVAILABLE", "MISSING", "FAILED"]
ASTResultAvailability: TypeAlias = Literal["AVAILABLE", "MISSING"]
CategoryDiffType: TypeAlias = Literal[
    "AGREED_TRIGGERED",
    "JEV_CANDIDATE_AST_NON_TRIGGERED",
    "JEV_CANDIDATE_AST_UNCERTAIN",
    "AST_TRIGGERED_JEV_MISSED",
    "AST_NON_TRIGGERED_NOT_RANKED",
    "AST_UNCERTAIN_NOT_RANKED",
    "AST_FAILED",
    "JEV_ONLY",
    "AST_ONLY_JEV_UNAVAILABLE",
    "NO_ACTIVE_JUDGMENT",
]
ComparisonStatus: TypeAlias = Literal[
    "AGREE_TOP1",
    "AGREE_NON_VIOLATION",
    "AGREE_TOPK_RANK_DIFF",
    "CATEGORY_CONFLICT",
    "EXISTENCE_CONFLICT",
    "AST_PARTIAL_FAILED",
    "AST_FAILED",
    "JEV_MISSING_TARGET",
    "JEV_FAILED",
    "AST_MISSING",
    "BOTH_MISSING",
    "JEV_UNCERTAIN",
    "AST_UNCERTAIN",
    "BOTH_UNCERTAIN",
    "CATEGORY_SET_PARTIAL_MATCH",
]

# None means the AST summary is needed to determine the status.
AVAILABILITY_STATUS: Mapping[
    tuple[JEVResultAvailability, ASTResultAvailability], ComparisonStatus | None
] = MappingProxyType(
    {
        ("MISSING", "MISSING"): "BOTH_MISSING",
        ("AVAILABLE", "MISSING"): "AST_MISSING",
        ("FAILED", "MISSING"): "JEV_FAILED",
        ("FAILED", "AVAILABLE"): None,
        ("MISSING", "AVAILABLE"): "JEV_MISSING_TARGET",
        ("AVAILABLE", "AVAILABLE"): None,
    }
)


def _ast_status_constraint(
    ast: TargetASTSummary,
) -> Literal["AST_FAILED", "AST_PARTIAL_FAILED", "AST_UNCERTAIN"] | None:
    """The P3/P4 tag supported by the AST partitions alone."""
    if ast.aggregation_status == "ALL_FAILED":
        return "AST_FAILED"
    if ast.aggregation_status == "PARTIAL_FAILED":
        return "AST_PARTIAL_FAILED"
    if not ast.triggered_categories and ast.uncertain_categories:
        return "AST_UNCERTAIN"
    return None


ComparisonErrorCode: TypeAlias = Literal[
    "IMAGE_EXECUTION_MISMATCH",
    "TARGET_IDENTITY_MISMATCH",
    "BUNDLE_DIGEST_MISMATCH",
    "CATEGORY_CATALOG_MISMATCH",
    "RULE_VERSION_MISMATCH",
    "PROVENANCE_MISMATCH",
]


class _SourceMismatch(ValueError):
    def __init__(self, code: ComparisonErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


def _validate_materialized_jev(jev_judgment: TargetJEVJudgment) -> None:
    checked = TargetJEVJudgment.model_validate(jev_judgment.model_dump(mode="python"))
    if checked != jev_judgment:
        raise ValueError("JEV judgment contains unvalidated field values")


class ComparatorPolicyLock(StrictModel):
    """Expected policy revisions supplied by the locked Bundle/Planner snapshot."""

    ranking_policy_ref: AssetVersionRef
    mapping_policy_ref: AssetVersionRef


class ComparatorInput(StrictModel):
    image_execution_id: StrictStr
    target_instance_id: StrictStr
    bundle_digest: StrictStr
    jev_judgment_ref: StrictStr | None
    ast_summary_ref: StrictStr | None
    evidence_completeness_refs: list[StrictStr]


# Key: (JEV available, category ranked, AST status). No unavailable JEV is ranked.
CATEGORY_DIFF_TYPES: Mapping[
    tuple[bool, bool, RuleJudgmentStatus | None], CategoryDiffType
] = MappingProxyType(
    {
        (False, False, "FAILED"): "AST_FAILED",
        (False, False, "TRIGGERED"): "AST_ONLY_JEV_UNAVAILABLE",
        (False, False, "NON_TRIGGERED"): "AST_ONLY_JEV_UNAVAILABLE",
        (False, False, "UNCERTAIN"): "AST_ONLY_JEV_UNAVAILABLE",
        (False, False, None): "NO_ACTIVE_JUDGMENT",
        (True, False, "FAILED"): "AST_FAILED",
        (True, False, "TRIGGERED"): "AST_TRIGGERED_JEV_MISSED",
        (True, False, "NON_TRIGGERED"): "AST_NON_TRIGGERED_NOT_RANKED",
        (True, False, "UNCERTAIN"): "AST_UNCERTAIN_NOT_RANKED",
        (True, False, None): "NO_ACTIVE_JUDGMENT",
        (True, True, "FAILED"): "AST_FAILED",
        (True, True, "TRIGGERED"): "AGREED_TRIGGERED",
        (True, True, "NON_TRIGGERED"): "JEV_CANDIDATE_AST_NON_TRIGGERED",
        (True, True, "UNCERTAIN"): "JEV_CANDIDATE_AST_UNCERTAIN",
        (True, True, None): "JEV_ONLY",
    }
)


class PerCategoryDiff(StrictModel):
    category_id: StrictStr
    jev_rank: StrictInt | None = Field(default=None, ge=1)
    jev_score: FiniteScore | None = None
    ast_status: RuleJudgmentStatus | None
    evidence_completeness_status: EvidenceCompletenessStatus | None
    rule_judgment_ref: StrictStr | None
    diff_type: CategoryDiffType


class TopKMetrics(StrictModel):
    top1_hit: StrictBool | None
    topk_hit: StrictBool | None
    topk_coverage_ratio: FiniteScore | None = None
    topk_precision_ratio: FiniteScore | None = None
    ast_triggered_count: NonNegativeInt
    jev_active_count: NonNegativeInt
    intersection_count: NonNegativeInt

    @model_validator(mode="after")
    def validate_metrics(self) -> Self:
        a, j, n = (
            self.ast_triggered_count,
            self.jev_active_count,
            self.intersection_count,
        )
        if n > min(a, j):
            raise ValueError("intersection exceeds an input set")
        if (self.top1_hit is None) != (a == 0) or self.topk_hit != (
            n == a if a else None
        ):
            raise ValueError("hit flags inconsistent with AST coverage")
        if self.top1_hit and not n:
            raise ValueError("a top-1 hit requires an intersection")
        if self.top1_hit is False and j and n == j:
            raise ValueError("top-1 must hit when all ranked categories are triggered")
        for denominator, ratio in (
            (a, self.topk_coverage_ratio),
            (j, self.topk_precision_ratio),
        ):
            if denominator == 0:
                if ratio is not None:
                    raise ValueError("a ratio with an empty denominator must be null")
            else:
                expected = n / denominator
                # §5 Case 04 publishes one third as 0.3333333333.
                if ratio not in (expected, round(expected, 10)):
                    raise ValueError("ratio inconsistent with set counts")
        return self


class ComparisonProvenance(StrictModel):
    image_execution_id: StrictStr
    target_instance_id: StrictStr
    bundle_digest: StrictStr
    category_catalog_digest: StrictStr
    planner_version: StrictStr
    target_planning_snapshot_hash: StrictStr
    jev_judgment_ref: StrictStr | None
    ast_summary_ref: StrictStr | None
    evidence_completeness_refs: list[StrictStr]
    n04_final_attempt_id: StrictStr | None
    n05_execution_id: StrictStr | None
    compiled_tool_plan_digest: StrictStr | None
    runtime_tool_plan_hash: StrictStr | None

    def validate_sources(
        self,
        jev_availability: JEVResultAvailability,
        ast_availability: ASTResultAvailability,
        jev: TargetJEVJudgment | None,
        ast: TargetASTSummary | None,
        evidence: list[CategoryEvidenceCompleteness],
    ) -> None:
        """Check resolved source identities against this provenance record."""
        if (jev_availability, ast_availability) not in AVAILABILITY_STATUS:
            raise _SourceMismatch("PROVENANCE_MISMATCH", "invalid result availability")
        for availability, obj, ref in (
            (jev_availability, jev, self.jev_judgment_ref),
            (ast_availability, ast, self.ast_summary_ref),
        ):
            available = availability == "AVAILABLE"
            if (
                (obj is not None) != available
                or (ref is not None) != available
                or ref == ""
            ):
                raise _SourceMismatch(
                    "PROVENANCE_MISMATCH", "availability, object and reference disagree"
                )
        for source in (jev, ast, *evidence):
            if source is None:
                continue
            if self.image_execution_id != source.image_execution_id:
                raise _SourceMismatch(
                    "IMAGE_EXECUTION_MISMATCH", "comparison image identity mismatch"
                )
            if self.target_instance_id != source.target_instance_id:
                raise _SourceMismatch(
                    "TARGET_IDENTITY_MISMATCH", "comparison target identity mismatch"
                )
        if jev is not None:
            if jev.bundle_digest != self.bundle_digest:
                raise _SourceMismatch(
                    "BUNDLE_DIGEST_MISMATCH", "comparison bundle mismatch"
                )
            if jev.category_catalog_digest != self.category_catalog_digest:
                raise _SourceMismatch(
                    "CATEGORY_CATALOG_MISMATCH", "comparison category catalog mismatch"
                )
            # P0 compares any identifiable rule lock independently of JEV validity.
            # The model recheck handles unreadable rows before diff construction.
            if evidence and isinstance(jev.raw_ranking, list):
                rules = {e.category_id: e.rule_ref for e in evidence}
                for row in jev.raw_ranking:
                    category = getattr(row, "category_id", None)
                    rule = getattr(row, "rule_ref", None)
                    if isinstance(category, str) and isinstance(rule, AssetVersionRef):
                        expected = rules.get(category)
                        if expected is not None and rule != expected:
                            raise _SourceMismatch(
                                "RULE_VERSION_MISMATCH",
                                "JEV and evidence rule versions disagree",
                            )
        ids = [e.category_id for e in evidence]
        refs = self.evidence_completeness_refs
        if (
            ids != sorted(set(ids))
            or len(refs) != len(ids)
            or len(set(refs)) != len(refs)
            or "" in refs
        ):
            raise _SourceMismatch(
                "PROVENANCE_MISMATCH",
                "evidence order, identity or reference count mismatch",
            )


class TargetComparisonResult(StrictModel):
    image_execution_id: StrictStr
    target_instance_id: StrictStr
    jev_availability: JEVResultAvailability
    ast_availability: ASTResultAvailability
    comparison_status: ComparisonStatus
    ast_summary: TargetASTSummary | None
    jev_judgment: TargetJEVJudgment | None
    evidence_completeness_by_category: list[CategoryEvidenceCompleteness]
    topk_metrics: TopKMetrics | None
    per_category_diffs: list[PerCategoryDiff]
    provenance: ComparisonProvenance

    @field_validator("jev_judgment", mode="before")
    @classmethod
    def validate_materialized_judgment(cls, value: object) -> object:
        if isinstance(value, TargetJEVJudgment):
            _validate_materialized_jev(value)
        return value

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        ast, jev, provenance = self.ast_summary, self.jev_judgment, self.provenance
        if (provenance.image_execution_id, provenance.target_instance_id) != (
            self.image_execution_id,
            self.target_instance_id,
        ):
            raise ValueError("result and provenance identity mismatch")
        provenance.validate_sources(
            self.jev_availability,
            self.ast_availability,
            jev,
            ast,
            self.evidence_completeness_by_category,
        )
        status = self.comparison_status
        forced = AVAILABILITY_STATUS[self.jev_availability, self.ast_availability]
        if self.jev_availability == "FAILED" and ast is not None:
            forced = _ast_status_constraint(ast) or "JEV_FAILED"
        if forced is not None:
            if status != forced:
                raise ValueError("comparison status contradicts result availability")
        elif ast is not None:
            if status in AVAILABILITY_STATUS.values():
                raise ValueError("both available sides require a business comparison")
            if (status == "AST_FAILED") != (ast.aggregation_status == "ALL_FAILED") or (
                (status == "AST_PARTIAL_FAILED")
                != (ast.aggregation_status == "PARTIAL_FAILED")
            ):
                raise ValueError("comparison status contradicts AST aggregation")
        needs_metrics = (
            jev is not None
            and ast is not None
            and ast.aggregation_status == "ALL_SUCCEEDED"
        )
        if (self.topk_metrics is not None) != needs_metrics:
            raise ValueError("TopKMetrics presence contradicts the available judgments")

        evidence = {e.category_id: e for e in self.evidence_completeness_by_category}
        ranking = {row.category_id: row for row in jev.effective_ranking} if jev else {}
        statuses = ast.category_statuses if ast else {}
        if [d.category_id for d in self.per_category_diffs] != sorted(
            ranking.keys() | statuses.keys()
        ):
            raise ValueError(
                "diffs must cover the sorted union of JEV and AST categories"
            )
        traces = (
            dict(zip(sorted(statuses), ast.rule_judgment_refs, strict=True))
            if ast
            else {}
        )
        for diff in self.per_category_diffs:
            c = diff.category_id
            row, ast_status, item = ranking.get(c), statuses.get(c), evidence.get(c)
            if (
                diff.diff_type
                != CATEGORY_DIFF_TYPES[
                    self.jev_availability == "AVAILABLE", row is not None, ast_status
                ]
            ):
                raise ValueError(
                    "category diff type inconsistent with available judgments"
                )
            if (diff.ast_status, diff.jev_rank, diff.jev_score) != (
                ast_status,
                row.rank if row else None,
                row.score if row else None,
            ):
                raise ValueError("category diff does not match its source judgments")
            if diff.rule_judgment_ref != traces.get(
                c
            ) or diff.evidence_completeness_status != (item.status if item else None):
                raise ValueError("category diff trace or evidence mismatch")
        metrics = self.topk_metrics
        if metrics is not None and ast is not None and jev is not None:
            triggered = set(ast.triggered_categories)
            top1 = next(iter(ranking), None)
            if (
                metrics.ast_triggered_count,
                metrics.jev_active_count,
                metrics.intersection_count,
                metrics.top1_hit,
            ) != (
                len(triggered),
                len(ranking),
                len(triggered.intersection(ranking)),
                top1 in triggered if triggered else None,
            ):
                raise ValueError("metrics do not describe the resolved judgments")
            # These are constraints on the published tag and its counts.
            # Only the runtime comparator chooses a tag or evaluates priority.
            a, j, n = len(triggered), len(ranking), metrics.intersection_count
            uncertain = not triggered and bool(ast.uncertain_categories)
            if (jev.top_verdict == "UNCERTAIN") != (
                status in {"BOTH_UNCERTAIN", "JEV_UNCERTAIN"}
            ) or uncertain != (status in {"BOTH_UNCERTAIN", "AST_UNCERTAIN"}):
                raise ValueError("comparison status disagrees with uncertainty flags")
            count_constraints = {
                "AGREE_NON_VIOLATION": j == a == 0
                and jev.top_verdict == "NON_VIOLATION",
                "EXISTENCE_CONFLICT": bool(a) != bool(j),
                "CATEGORY_CONFLICT": a > 0 and j > 0 and n == 0,
                "CATEGORY_SET_PARTIAL_MATCH": 0 < n < a,
                "AGREE_TOP1": a == j == n and n > 0,
                "AGREE_TOPK_RANK_DIFF": 0 < a == n < j,
            }
            if not count_constraints.get(status, True):
                raise ValueError("comparison status disagrees with category counts")
        return self


class ComparisonProtocolFailure(StrictModel):
    image_execution_id: StrictStr
    target_instance_id: StrictStr
    error_code: ComparisonErrorCode
    error_message: StrictStr
    source_refs: list[StrictStr]
