"""Run a Planner target through A1/A4, N06 and the locked comparator."""

from collections.abc import Callable

from jimu.contracts import (
    ComparatorPolicyLock,
    ComparisonProtocolFailure,
    ComparisonProvenance,
    CompiledRuleFieldDependency,
    JEVResultAvailability,
    N06RequestContext,
    TargetComparisonResult,
)
from jimu.contracts.base import require_unique
from jimu.contracts.wp_a1_ast import CompiledRuleAST
from jimu.contracts.wp_a1_trace import FinalFactSnapshot, TargetASTExecution
from jimu.runtime.aggregation import aggregate_judgments
from jimu.runtime.ast_engine import evaluate_rule
from jimu.runtime.ast_engine.evaluator import content_ref
from jimu.runtime.comparator import compare_target
from jimu.runtime.n06_ranking import validate_n06_output


def adjudicate_target(
    *,
    context: N06RequestContext,
    policy_lock: ComparatorPolicyLock,
    snapshot: FinalFactSnapshot,
    rules: list[CompiledRuleAST],
    raw_n06: str | bytes,
    archive_ast: Callable[[TargetASTExecution], None],
    planner_version: str,
    target_planning_snapshot_hash: str,
    compiled_tool_plan_digest: str | None = None,
    runtime_tool_plan_hash: str | None = None,
    output_truncated: bool = False,
) -> TargetComparisonResult | ComparisonProtocolFailure | None:
    """Hand the completed AST to its archive before N06, then compare the target.

    A clean frame returns None. An image-level N06 failure propagates after handoff.
    """
    target = snapshot.target_instance_id
    if snapshot.image_execution_id != context.target_catalog.image_execution_id:
        raise ValueError("final snapshot and target catalog belong to different images")
    entries = [
        e for e in context.target_catalog.entries if e.target_instance_id == target
    ]
    if len(entries) != 1:
        raise ValueError("target absent or ambiguous in the locked catalog")
    evaluations = sorted(
        (e for e in context.active_evaluations if e.target_instance_id == target),
        key=lambda e: e.category_id,
    )
    require_unique((r.rule_ref.asset_id for r in rules), "compiled rule")
    compiled = {r.rule_ref.asset_id: r for r in rules}
    if {r.rule_ref for r in rules} != {e.rule_ref for e in evaluations}:
        raise ValueError(
            "compiled rule revisions differ from the target's active evaluation set"
        )
    if not evaluations:
        return None
    questions, tools = set(context.question_refs), set(context.tool_refs)
    for rule in rules:
        for binding in rule.bindings:
            dep = binding.dependency
            if isinstance(dep, CompiledRuleFieldDependency):
                locked = dep.question_ref in questions
            else:
                locked = dep.tool_ref in tools
            if not locked:
                raise ValueError(
                    "compiled fact producer is absent from the bundle locks"
                )
    results = [
        evaluate_rule(compiled[e.rule_ref.asset_id], e, snapshot) for e in evaluations
    ]
    ast = aggregate_judgments(
        snapshot.image_execution_id, target, evaluations, [r.judgment for r in results]
    )
    archive_ast(TargetASTExecution(summary=ast, rule_results=results))
    evidence = [r.evidence for r in results]

    outcomes = validate_n06_output(raw_n06, context, output_truncated=output_truncated)
    outcome = next(
        row for row in outcomes if row.target_ref_index == entries[0].target_ref_index
    )
    jev = outcome.jev_judgment
    availability: JEVResultAvailability = (
        "AVAILABLE"
        if jev
        else ("MISSING" if outcome.status == "JEV_MISSING_TARGET" else "FAILED")
    )
    provenance = ComparisonProvenance(
        image_execution_id=snapshot.image_execution_id,
        target_instance_id=target,
        bundle_digest=context.bundle_digest,
        category_catalog_digest=context.category_catalog.catalog_digest,
        planner_version=planner_version,
        target_planning_snapshot_hash=target_planning_snapshot_hash,
        jev_judgment_ref=content_ref("jev", jev) if jev else None,
        ast_summary_ref=content_ref("ast", ast),
        evidence_completeness_refs=[content_ref("evidence", item) for item in evidence],
        n04_final_attempt_id=snapshot.n04_final_attempt_id,
        n05_execution_id=snapshot.n05_execution_id,
        compiled_tool_plan_digest=compiled_tool_plan_digest,
        runtime_tool_plan_hash=runtime_tool_plan_hash,
    )
    return compare_target(
        policy_lock=policy_lock,
        request_policy_lock=ComparatorPolicyLock(
            ranking_policy_ref=context.ranking_policy.asset_ref,
            mapping_policy_ref=context.non_violation_mapping_policy.asset_ref,
        ),
        provenance=provenance,
        jev_availability=availability,
        ast_availability="AVAILABLE",
        jev_judgment=jev,
        ast_summary=ast,
        evidence_completeness_by_category=evidence,
    )
