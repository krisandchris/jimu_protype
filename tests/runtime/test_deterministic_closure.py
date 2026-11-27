import json

import pytest

from jimu.contracts import (
    ComparatorPolicyLock,
    ComparisonProtocolFailure,
    TargetComparisonResult,
)
from jimu.runtime.ast_engine import evaluate_rule
from jimu.runtime.n06_ranking import N06ImageFailure
from jimu.runtime.target_adjudication import adjudicate_target
from tests.ast_samples import (
    binary,
    compiled,
    fact,
    field,
    literal,
    observation,
    round_trip,
    snapshot,
)
from tests.samples import case_02_wire, sample_context, wire_target


def lock(ctx):
    return ComparatorPolicyLock(
        ranking_policy_ref=ctx.ranking_policy.asset_ref,
        mapping_policy_ref=ctx.non_violation_mapping_policy.asset_ref,
    )


def execute(ctx, raw, rules, final, policy=None):
    return adjudicate_target(
        context=ctx,
        policy_lock=policy or lock(ctx),
        snapshot=final,
        rules=rules,
        raw_n06=raw,
        planner_version="v1",
        target_planning_snapshot_hash="locked-plan",
    )


def test_real_evidence_rule_aggregation_and_jev_agree_on_violation():
    ctx = sample_context(categories=["a"])
    (evaluation,) = ctx.active_evaluations
    art = compiled(observation(), [field("flag")], evaluation=evaluation)
    raw = json.dumps({"results": [wire_target(0, [(1, 0.97)], 0.1)]})
    final = snapshot(fact(value=True))
    res = execute(ctx, raw, [art], final)
    assert isinstance(res, TargetComparisonResult)
    assert (res.comparison_status, res.ast_summary.triggered_categories) == (
        "AGREE_TOP1",
        ["a"],
    )
    assert res.topk_metrics.top1_hit and res.jev_judgment.top_verdict == "VIOLATION"
    rule = evaluate_rule(art, evaluation, final)
    assert rule.judgment.rule_trace_ref == res.per_category_diffs[0].rule_judgment_ref
    assert res.evidence_completeness_by_category == [rule.evidence]
    round_trip(res)


@pytest.mark.parametrize(
    ("flag", "status"), [(False, "AGREE_NON_VIOLATION"), (True, "EXISTENCE_CONFLICT")]
)
def test_wp_a2_case_02_audit_ranking_against_real_ast(flag, status):
    ctx, raw = case_02_wire()
    a, b = ctx.active_evaluations
    rules = [
        compiled(observation(), [field("flag")], evaluation=a),
        compiled(literal(False), evaluation=b),
    ]
    res = execute(ctx, raw, rules, snapshot(fact(value=flag)))
    assert isinstance(res, TargetComparisonResult) and res.comparison_status == status
    jev = res.jev_judgment
    assert jev.top_verdict == "NON_VIOLATION"
    assert [(r.category_id, r.score) for r in jev.active_ranking] == [
        ("goods_blocking_road", 0.55)
    ]
    assert res.topk_metrics.jev_active_count == 0
    round_trip(res)


def test_false_and_unknown_absorbs_with_complete_evidence():
    ctx = sample_context(categories=["a"])
    (evaluation,) = ctx.active_evaluations
    art = compiled(
        binary("and", literal(False), observation()),
        [field("flag")],
        evaluation=evaluation,
    )
    final = snapshot(fact(status="UNKNOWN"))
    res = execute(ctx, json.dumps({"results": [wire_target()]}), [art], final)
    assert isinstance(res, TargetComparisonResult)
    assert res.comparison_status == "AGREE_NON_VIOLATION"
    assert res.ast_summary.non_triggered_categories == ["a"]
    assert res.evidence_completeness_by_category[0].status == "COMPLETE"
    round_trip(res)


def test_required_failure_isolated_with_all_success_partitions_and_stable_json():
    ctx = sample_context(categories=["unknown", "failed", "triggered", "clear"])
    rules = [
        compiled(observation(e.category_id), [field(e.category_id)], evaluation=e)
        for e in ctx.active_evaluations
    ]
    facts = [
        fact("unknown", "UNKNOWN"),
        fact("triggered", "KNOWN", True),
        fact("clear", "KNOWN", False),
    ]
    raw = json.dumps({"results": [wire_target(0, [(3, 0.95)], 0)]})
    res = execute(ctx, raw, rules, snapshot(*facts))
    assert isinstance(res, TargetComparisonResult)
    assert res.comparison_status == "AST_PARTIAL_FAILED" and res.topk_metrics is None
    ast = res.ast_summary
    assert (
        ast.failed_categories,
        ast.triggered_categories,
        ast.uncertain_categories,
        ast.non_triggered_categories,
    ) == (["failed"], ["triggered"], ["unknown"], ["clear"])
    evidence = {e.category_id: e for e in res.evidence_completeness_by_category}
    assert evidence["failed"].missing_dependency_refs[0].source_ast_paths == ["$.root"]
    assert evidence["unknown"].status == "COMPLETE"
    assert len({d.rule_judgment_ref for d in res.per_category_diffs}) == 4
    again = execute(ctx, raw, list(reversed(rules)), snapshot(*reversed(facts)))
    assert res.model_dump_json() == again.model_dump_json()
    round_trip(res)


@pytest.mark.parametrize("side", ["ranking_policy_ref", "mapping_policy_ref"])
def test_p0_full_policy_lock_precedes_partial_failure(side):
    ctx, raw = case_02_wire()
    a, b = ctx.active_evaluations
    rules = [
        compiled(observation(), [field("flag")], evaluation=a),
        compiled(literal(True), evaluation=b),
    ]
    policy = lock(ctx)
    policy = policy.model_copy(
        update={
            side: getattr(policy, side).model_copy(update={"content_hash": "tampered"})
        }
    )
    res = execute(ctx, raw, rules, snapshot(), policy)
    assert isinstance(res, ComparisonProtocolFailure)
    assert res.error_code == "PROVENANCE_MISMATCH"
    round_trip(res)


def test_empty_active_set_skips_ast_and_n06_and_image_errors_keep_their_scope():
    configured = sample_context(categories=["a"])
    ctx = type(configured).model_validate(
        configured.model_dump() | {"active_evaluations": []}
    )
    assert execute(ctx, "unparseable", [], snapshot()) is None
    ctx = sample_context(categories=["a"])
    art = compiled(literal(True), evaluation=ctx.active_evaluations[0])
    with pytest.raises(N06ImageFailure):
        execute(ctx, "unparseable", [art], snapshot())
    with pytest.raises(ValueError, match="active evaluation"):
        execute(ctx, "unparseable", [], snapshot())


def test_wp_a345_case01_failed_target_tool_and_successful_global_tool():
    from jimu.contracts import FinalFactSnapshot, FinalToolOutcome, RuleToolStep
    from tests.ast_samples import TOOL, producer, tool_fact, tool_record
    from tests.samples import case_bytes

    raw_case = json.loads(case_bytes("01", suite="wp_a345"))
    expected = json.loads(case_bytes("01", "expected", suite="wp_a345"))["results"]
    categories = raw_case["categories"]
    image, target = raw_case["image_execution_id"], raw_case["target_instance_id"]
    configured = sample_context(
        categories=[c["category_id"] for c in categories], target=target, image=image
    )
    ctx = type(configured).model_validate(
        configured.model_dump() | {"tool_refs": [TOOL]}
    )
    rules = []
    for ev, cat in zip(ctx.active_evaluations, categories, strict=True):
        (dep,) = cat["required_dependencies"]
        step = RuleToolStep(
            step_key=dep["dependency_id"], tool_ref=TOOL, tool_scope=dep["scope"]
        )
        rules.append(
            compiled(
                tool_fact(step=step.step_key, scope=step.tool_scope),
                evaluation=ev,
                tools=[producer(TOOL, [field("flag")])],
                steps=[step],
            )
        )
    failed = FinalToolOutcome(
        image_execution_id=image,
        n05_execution_id="execution-1",
        entry_id="entry-a",
        tool_run_id="run-a",
        tool_ref=TOOL,
        step_key="tool_a",
        target_instance_id=target,
        status="failed",
    )
    final = FinalFactSnapshot(
        image_execution_id=image,
        target_instance_id=target,
        n04_final_attempt_id=None,
        n05_execution_id="execution-1",
        facts=[tool_record(step="tool_b", image=image)],
        tool_outcomes=[failed],
    )
    res = execute(ctx, json.dumps({"results": [wire_target()]}), rules, final)
    assert (
        isinstance(res, TargetComparisonResult)
        and res.comparison_status == "AST_PARTIAL_FAILED"
    )
    assert [
        (e.category_id, e.status) for e in res.evidence_completeness_by_category
    ] == [(e["category_id"], e["status"]) for e in expected]
    assert res.ast_summary.failed_categories == [
        "category_a"
    ] and res.ast_summary.triggered_categories == ["category_b"]
    round_trip(res)


def test_compiled_dependency_must_belong_to_same_bundle_as_n06():
    from tests.ast_samples import QUESTION

    ctx = sample_context(categories=["a"])
    revision = QUESTION.model_copy(update={"version": "other"})
    ctx = type(ctx).model_validate(ctx.model_dump() | {"question_refs": [revision]})
    art = compiled(observation(), [field("flag")], evaluation=ctx.active_evaluations[0])
    with pytest.raises(ValueError, match="bundle locks"):
        execute(
            ctx,
            json.dumps({"results": [wire_target()]}),
            [art],
            snapshot(fact(value=True)),
        )
