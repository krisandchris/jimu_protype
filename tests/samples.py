"""Test-only request snapshots for the abbreviated frozen examples."""

import json
from collections.abc import Sequence
from pathlib import Path

from jimu.contracts import (
    AssetVersionRef,
    ASTResultAvailability,
    BundleCategoryCatalog,
    BundleCategoryEntry,
    ComparatorPolicyLock,
    ComparisonProvenance,
    IndexedEvidence,
    JEVResultAvailability,
    N06RankingPolicy,
    N06RequestContext,
    NonViolationMappingPolicy,
    ObservationFactEvidenceRef,
    RuleJudgment,
    RuleJudgmentStatus,
    RuleTargetEvaluation,
    RuntimeTargetReferenceCatalog,
    TargetASTSummary,
    TargetJEVJudgment,
    TargetReferenceEntry,
    VisualRegionRef,
)
from jimu.runtime.aggregation import aggregate_judgments
from jimu.runtime.n06_ranking import validate_n06_output

FIXTURES = Path(__file__).resolve().parents[1] / "docs/contracts/fixtures"


def sample_ref(asset_id: str) -> AssetVersionRef:
    return AssetVersionRef(
        asset_id=asset_id, version="fixture-v1", content_hash=f"fixture:{asset_id}"
    )


def sample_context(
    *,
    categories: Sequence[str] = ("category_b", "category_c", "category_d"),
    image: str = "fixture-image",
    target: str = "fixture-target",
    top_k: int = 2,
    min_score: float = 0.70,
    margin: float = 0.10,
    threshold: float = 0.80,
) -> N06RequestContext:
    """Fill the catalogs and policy locks omitted from the frozen projections."""
    entries = [
        BundleCategoryEntry(
            category_index=i,
            category_id=category,
            rule_ref=sample_ref("rule_" + category.removeprefix("category_")),
        )
        for i, category in enumerate(categories, 1)
    ]
    question = sample_ref("question")
    evidence = [
        IndexedEvidence(
            evidence_index=i,
            evidence_ref=VisualRegionRef(
                source="visual",
                image_execution_id=image,
                evidence_id=f"region-{i}",
                bbox_xyxy=[0.0, 0.0, 1.0, 1.0],
            ),
        )
        for i in range(3)
    ]
    evidence.extend(
        IndexedEvidence(
            evidence_index=i,
            evidence_ref=ObservationFactEvidenceRef(
                source="observation",
                image_execution_id=image,
                fact_id=f"fact-{i}",
                target_instance_id=target,
                question_ref=question,
                field_key="field",
            ),
        )
        for i in range(2)
    )
    return N06RequestContext(
        bundle_digest="fixture-bundle",
        category_catalog=BundleCategoryCatalog(
            entries=entries, catalog_digest="fixture-categories"
        ),
        target_catalog=RuntimeTargetReferenceCatalog(
            image_execution_id=image,
            catalog_digest="fixture-targets",
            entries=[
                TargetReferenceEntry(
                    target_ref_index=0, target_instance_id=target, target_kind="OBJECT"
                )
            ],
        ),
        active_evaluations=[
            RuleTargetEvaluation(
                rule_ref=e.rule_ref,
                category_id=e.category_id,
                target_instance_id=target,
                target_kind="OBJECT",
                applicable_subject_ref=sample_ref("subject"),
            )
            for e in entries
        ],
        evidence_catalog=evidence,
        question_refs=[question],
        tool_refs=[],
        ranking_policy=N06RankingPolicy(
            policy_id="fixture-ranking",
            version="1",
            content_hash=f"fixture:rank/{top_k}/{min_score}",
            policy_description="WP-A2 Case 01",
            top_k=top_k,
            min_candidate_score=min_score,
            tie_break_rule="score_desc_category_id_asc",
        ),
        non_violation_mapping_policy=NonViolationMappingPolicy(
            policy_id="fixture-mapping",
            version="1",
            content_hash=f"fixture:mapping/{margin}/{threshold}",
            policy_description="WP-A2 Case 02",
            mode="score_comparison",
            margin=margin,
            empty_ranking_non_violation_threshold=threshold,
        ),
    )


def case_bytes(case: str, side: str = "input", suite: str = "wp_a2") -> bytes:
    return (FIXTURES / suite / f"case_{case}.{side}.json").read_bytes()


def wire_target(
    index: int = 0, scores: Sequence[tuple[int, float]] = (), v: float = 1
) -> dict:
    return {
        "target_ref_index": index,
        "non_violation_score": v,
        "ranked_categories": [
            {
                "category_index": i,
                "score": score,
                "reasoning": "",
                "evidence": {
                    "visual_evidence_indices": [],
                    "observation_evidence_indices": [],
                    "tool_evidence_indices": [],
                },
            }
            for i, score in scores
        ],
    }


def sample_jev(
    ctx: N06RequestContext, scores: Sequence[tuple[int, float]], v: float
) -> TargetJEVJudgment:
    (outcome,) = validate_n06_output(
        json.dumps({"results": [wire_target(0, scores, v)]}), ctx
    )
    assert outcome.jev_judgment is not None, outcome.error_codes
    return outcome.jev_judgment


def rule_judgments(
    ctx: N06RequestContext, statuses: Sequence[RuleJudgmentStatus]
) -> list[RuleJudgment]:
    return [
        RuleJudgment(
            rule_ref=e.rule_ref,
            category_id=e.category_id,
            target_instance_id=e.target_instance_id,
            status=status,
            consumed_fact_refs=[],
            unavailable_fact_refs=[],
            rule_trace_ref=f"trace/{e.category_id}",
            image_execution_id=ctx.target_catalog.image_execution_id,
            error_code="REQUIRED_FACT_UNAVAILABLE" if status == "FAILED" else None,
        )
        for e, status in zip(
            ctx.active_evaluations[: len(statuses)], statuses, strict=True
        )
    ]


def ast_summary(
    *statuses: RuleJudgmentStatus, ctx: N06RequestContext | None = None
) -> TargetASTSummary:
    ctx = ctx or sample_context()
    return aggregate_judgments(
        ctx.target_catalog.image_execution_id,
        ctx.target_catalog.entries[0].target_instance_id,
        ctx.active_evaluations[: len(statuses)],
        rule_judgments(ctx, statuses),
    )


def comparison_inputs(
    ctx: N06RequestContext,
    jev: TargetJEVJudgment | None,
    ast: TargetASTSummary | None,
    *,
    jev_availability: JEVResultAvailability = "AVAILABLE",
    ast_availability: ASTResultAvailability = "AVAILABLE",
    target_index: int = 0,
) -> dict:
    target = ctx.target_catalog.entries[target_index].target_instance_id
    return {
        "policy_lock": ComparatorPolicyLock(
            ranking_policy_ref=ctx.ranking_policy.asset_ref,
            mapping_policy_ref=ctx.non_violation_mapping_policy.asset_ref,
        ),
        "provenance": ComparisonProvenance(
            image_execution_id=ctx.target_catalog.image_execution_id,
            target_instance_id=target,
            bundle_digest=ctx.bundle_digest,
            category_catalog_digest=ctx.category_catalog.catalog_digest,
            planner_version="v1",
            target_planning_snapshot_hash="snapshot",
            jev_judgment_ref=f"jev/{target}" if jev is not None else None,
            ast_summary_ref=f"ast/{target}" if ast is not None else None,
            evidence_completeness_refs=[],
            n04_final_attempt_id=None,
            n05_execution_id=None,
            compiled_tool_plan_digest=None,
            runtime_tool_plan_hash=None,
        ),
        "jev_judgment": jev,
        "ast_summary": ast,
        "jev_availability": jev_availability,
        "ast_availability": ast_availability,
        "evidence_completeness_by_category": [],
    }


def case_02_wire() -> tuple[N06RequestContext, str]:
    projection = json.loads(case_bytes("02"))
    (row,) = projection["active_ranking"]
    ctx = sample_context(
        categories=[row["category_id"], "ast_only"],
        min_score=0,
        margin=projection["margin"],
        threshold=projection["empty_ranking_non_violation_threshold"],
    )
    wire = wire_target(0, [(1, row["score"])], projection["non_violation_score"])
    return ctx, json.dumps({"results": [wire]})
