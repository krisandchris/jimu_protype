import json

import pytest

from jimu.contracts import (
    ComparatorPolicyLock,
    ComparisonProtocolFailure,
    TargetComparisonResult,
)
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
    tool_binding,
)
from tests.samples import case_02_wire, sample_context, wire_target


def lock(ctx):
    return ComparatorPolicyLock(
        ranking_policy_ref=ctx.ranking_policy.asset_ref,
        mapping_policy_ref=ctx.non_violation_mapping_policy.asset_ref,
    )


def execute(ctx, raw, rules, final, policy=None, *, archive=None):
    if archive is None:
        archive = []
    return adjudicate_target(
        context=ctx,
        policy_lock=policy or lock(ctx),
        snapshot=final,
        rules=rules,
        raw_n06=raw,
        archive_ast=archive.append,
        planner_version="v1",
        target_planning_snapshot_hash="locked-plan",
    )


def test_real_evidence_rule_aggregation_and_jev_agree_on_violation():
    ctx = sample_context(categories=["a"])
    (evaluation,) = ctx.active_evaluations
    art = compiled(observation(), [field("flag")], evaluation=evaluation)
    raw = json.dumps({"results": [wire_target(0, [(1, 0.97)], 0.1)]})
    final = snapshot(fact(value=True))
    archive = []
    res = execute(ctx, raw, [art], final, archive=archive)
    assert isinstance(res, TargetComparisonResult)
    assert (res.comparison_status, res.ast_summary.triggered_categories) == (
        "AGREE_TOP1",
        ["a"],
    )
    assert res.topk_metrics.top1_hit and res.jev_judgment.top_verdict == "VIOLATION"
    (execution,) = archive
    rule = execution.resolve(res.per_category_diffs[0].rule_judgment_ref)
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
        facts=[tool_record(step="tool_b", image=image, entry="entry-b")],
        tool_bindings=[
            tool_binding(
                ctx.active_evaluations[0], step="tool_a", entry="entry-a", target=target
            ),
            tool_binding(
                ctx.active_evaluations[1],
                step="tool_b",
                entry="entry-b",
                template="template-b",
            ),
        ],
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


@pytest.mark.parametrize(
    ("mode", "alias"),
    [
        ("separate_outcomes", "detect"),
        ("separate_facts", "detect"),
        ("shared", "detect"),
        ("shared", "recognize"),
    ],
)
def test_rule_local_steps_follow_their_locked_entry_and_final_run(mode, alias):
    from jimu.contracts import FinalToolOutcome, RuleToolStep
    from tests.ast_samples import IMAGE, TOOL, producer, tool_fact, tool_record

    configured = sample_context(categories=["a", "b"])
    ctx = type(configured).model_validate(
        configured.model_dump() | {"tool_refs": [TOOL]}
    )
    shared = mode == "shared"
    steps = ["detect", alias]
    rules = [
        compiled(
            tool_fact(step=step),
            evaluation=ev,
            tools=[producer(TOOL, [field("flag")])],
            steps=[RuleToolStep(step_key=step, tool_ref=TOOL, tool_scope="GLOBAL")],
        )
        for ev, step in zip(ctx.active_evaluations, steps, strict=True)
    ]
    bindings = [
        tool_binding(
            ev,
            step=step,
            entry="first" if shared or i == 0 else "second",
            template="template1" if shared or i == 0 else "template2",
        )
        for i, (ev, step) in enumerate(zip(ctx.active_evaluations, steps, strict=True))
    ]

    def outcome(entry, status):
        return FinalToolOutcome(
            image_execution_id=IMAGE,
            n05_execution_id="execution-1",
            entry_id=entry,
            tool_run_id="run-" + entry,
            tool_ref=TOOL,
            target_instance_id=None,
            status=status,
        )

    raw = json.dumps({"results": [wire_target()]})
    if mode == "separate_outcomes":
        rows = []
        outcomes = [outcome("first", "failed"), outcome("second", "succeeded_no_fact")]
    else:
        physical_entries = ["first"] if shared else ["first", "second"]
        rows = [
            tool_record(
                step="detect",
                entry=entry,
                run="run-" + entry,
                value=shared or entry == "second",
            )
            for entry in physical_entries
        ]
        outcomes = [outcome(entry, "succeeded") for entry in physical_entries]
    archive = []
    res = execute(
        ctx,
        raw,
        rules,
        snapshot(*rows, bindings=bindings, outcomes=outcomes),
        archive=archive,
    )
    assert isinstance(res, TargetComparisonResult)
    (execution,) = archive
    round_trip(execution)
    a, b = [execution.resolve(d.rule_judgment_ref) for d in res.per_category_diffs]
    assert [r.evidence for r in [a, b]] == res.evidence_completeness_by_category
    if shared:
        assert [r.evidence.status for r in [a, b]] == ["COMPLETE", "COMPLETE"]
        assert [r.judgment.status for r in [a, b]] == ["TRIGGERED", "TRIGGERED"]
        assert a.trace.facts[0].record == b.trace.facts[0].record == rows[0]
        assert (
            a.judgment.consumed_fact_refs
            == b.judgment.consumed_fact_refs
            == [rows[0].fact_id]
        )
    elif mode == "separate_facts":
        assert rows[0].fact_ref == rows[1].fact_ref
        assert [r.evidence.status for r in [a, b]] == ["COMPLETE", "COMPLETE"]
        assert [r.judgment.status for r in [a, b]] == ["NON_TRIGGERED", "TRIGGERED"]
        assert [r.trace.facts[0].record for r in [a, b]] == rows
        assert [r.judgment.consumed_fact_refs for r in [a, b]] == [
            [row.fact_id] for row in rows
        ]
        reversed_archive = []
        execute(
            ctx,
            raw,
            rules[::-1],
            snapshot(*rows[::-1], bindings=bindings[::-1], outcomes=outcomes[::-1]),
            archive=reversed_archive,
        )
        assert reversed_archive[0].model_dump_json() == execution.model_dump_json()
    else:
        assert [r.evidence.status for r in [a, b]] == ["UNAVAILABLE", "COMPLETE"]
        assert [r.judgment.status for r in [a, b]] == ["FAILED", "UNCERTAIN"]
        assert b.trace.facts[0].evidence.fact_status == "UNKNOWN"
    for r, binding in zip([a, b], bindings, strict=True):
        (source,) = r.trace.facts
        assert (
            source.tool_binding == binding
            and source.tool_binding.rule_ref == r.judgment.rule_ref
        )
        assert (source.tool_outcome.entry_id, source.tool_outcome.tool_run_id) == (
            binding.entry_id,
            "run-" + binding.entry_id,
        )
        assert source.fact_ref.step_key == binding.step_key

    if mode == "separate_outcomes":
        # The second planned entry has no final outcome. Its neighbor cannot fill it.
        archive = []
        execute(
            ctx,
            raw,
            rules,
            snapshot(bindings=bindings, outcomes=outcomes[:1]),
            archive=archive,
        )
        missing = archive[0].rule_results[1]
        assert missing.evidence.missing_dependency_refs[0].fact_status == "MISSING"
        assert missing.trace.facts[0].tool_outcome is None
        with pytest.raises(ValueError, match="missing locked binding"):
            execute(
                ctx, raw, rules, snapshot(bindings=bindings[:1], outcomes=outcomes[:1])
            )


@pytest.mark.parametrize("bad_json", [False, True])
def test_same_call_archives_resolvable_ast_before_n06(bad_json):
    from jimu.contracts import TargetASTExecution

    ctx = sample_context(categories=["a", "b"])
    a, b = ctx.active_evaluations
    rules = [
        compiled(
            binary("and", observation(), literal(True)), [field("flag")], evaluation=a
        ),
        compiled(observation("absent"), [field("absent")], evaluation=b),
    ]
    archive = []
    final = snapshot(fact(value=True))
    if bad_json:
        with pytest.raises(N06ImageFailure) as exc:
            execute(ctx, "{", rules, final, archive=archive)
        assert exc.value.failure_code == "N06_FAILED"
        assert exc.value.error_code.value == "n06_json_parse_failed"
        (artifact,) = archive
        refs = artifact.summary.rule_judgment_refs
    else:
        res = execute(
            ctx, json.dumps({"results": [wire_target()]}), rules, final, archive=archive
        )
        assert isinstance(res, TargetComparisonResult)
        (artifact,) = archive
        assert artifact.summary == res.ast_summary
        refs = [d.rule_judgment_ref for d in res.per_category_diffs]
    stored = TargetASTExecution.model_validate_json(artifact.model_dump_json())
    assert stored == artifact
    first, failed = [stored.resolve(ref) for ref in refs]
    assert (
        first.trace.nodes[-1].operator == "and"
        and first.trace.nodes[-1].truth.value == "true"
    )
    assert first.trace.facts[0].record.fact_id == "field/flag"
    assert first.judgment.status == "TRIGGERED" and first.evidence.status == "COMPLETE"
    assert (
        failed.judgment.status == "FAILED" and failed.evidence.status == "UNAVAILABLE"
    )
    assert failed.trace.facts[0].fact_ref.field_key == "absent"
    with pytest.raises(KeyError):
        stored.resolve("unknown")


def test_out_of_range_integer_product_isolated_at_its_node():
    from tests.ast_samples import INT

    ctx = sample_context(categories=["large", "healthy"])
    large, healthy = ctx.active_evaluations
    operand = 10**2200
    product = binary("multiply", literal(operand, INT), literal(operand, INT))
    rules = [
        compiled(binary("gt", product, literal(0, INT)), evaluation=large),
        compiled(literal(True), evaluation=healthy),
    ]
    archive = []
    res = execute(
        ctx,
        json.dumps({"results": [wire_target()]}),
        rules,
        snapshot(),
        archive=archive,
    )
    assert isinstance(res, TargetComparisonResult)
    assert res.comparison_status == "AST_PARTIAL_FAILED"
    assert res.ast_summary.failed_categories == [
        "large"
    ] and res.ast_summary.triggered_categories == ["healthy"]
    (artifact,) = archive
    round_trip(artifact)
    round_trip(res)
    ok, failed = [artifact.resolve(ref) for ref in res.ast_summary.rule_judgment_refs]
    node = failed.trace.nodes[-1]
    assert ok.judgment.status == "TRIGGERED" and failed.judgment.status == "FAILED"
    assert failed.evidence.status == "COMPLETE"
    assert node.source_ast_path == "$.root.left" and node.operator == "multiply"
    assert (
        node.error_code
        == failed.judgment.error_code
        == "ARITHMETIC_INTEGER_OUT_OF_RANGE"
    )
    assert node.value is None and [n.value for n in failed.trace.nodes[:-1]] == [
        operand,
        operand,
    ]
