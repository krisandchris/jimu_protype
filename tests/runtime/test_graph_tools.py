"""B01/B07/B08 and X05/X06. Physical runs, data edges and proof provenance."""

import asyncio
import json
from collections import Counter
from pathlib import Path

import pytest

from jimu.contracts import (
    ImageInferenceResult,
    PreconditionEvaluationProof,
    TargetASTExecution,
    ToolOutputValue,
)
from jimu.contracts.canonical import digest
from jimu.runtime.conditions import ConditionEvaluator
from tests.ast_samples import binary, definition, observation, tool_fact
from tests.bundle_samples import release_sample, select_rules
from tests.control_plane.samples import asset, revise
from tests.graph_samples import graph_bundle
from tests.runtime.graph_host import Host, candidate, failed, jev
from tests.runtime.graph_scenarios import data_edge, optional_rule, paired_release


def test_b01_b08_aliases_share_one_physical_fact_per_target():
    h = Host(graph_bundle(paired_release()))
    out = asyncio.run(h.run())
    assert (out.target_count, out.rule_evaluation_count) == (2, 4)
    assert h.calls == Counter(
        n01=1, n02=1, n03=1, n04=1, n05=3, n06=1, scene_hook=1, render=4
    )
    assert [r.comparison_status for r in out.comparisons] == [
        "AGREE_TOP1",
        "AGREE_NON_VIOLATION",
    ]
    assert out.comparisons[1].jev_judgment.active_ranking[0].score == 0.65
    plan = out.archive.plan.base.tool_plan
    (glob,) = [e for e in plan.entries if e.tool_scope == "GLOBAL"]
    targets = [e for e in plan.entries if e.tool_scope == "TARGET"]
    assert len({e.entry_id for e in targets}) == 2 and all(
        e.dependency_entry_ids == [glob.entry_id] for e in targets
    )
    for comparison in out.comparisons:
        target = comparison.target_instance_id
        receipt, artifact = asyncio.run(
            h.archive.get_ast((out.image_execution_id, target))
        )
        assert (
            TargetASTExecution.model_validate_json(artifact.model_dump_json())
            == artifact
        )
        assert receipt.content_digest == digest(artifact)
        records = [
            artifact.resolve(ref) for ref in comparison.ast_summary.rule_judgment_refs
        ]
        assert len(records) == 2 and all(
            r.trace.nodes and r.evidence.status == "COMPLETE" for r in records
        )
        facts = [f for r in records for f in r.trace.facts if f.tool_binding]
        assert {f.tool_binding.step_key for f in facts} == {"detect", "scan"}
        assert (
            len(
                {
                    (f.record.entry_id, f.record.tool_run_id, f.record.fact_id)
                    for f in facts
                }
            )
            == 1
        )
        t = next(e for e in targets if e.target_instance_id == target)
        assert facts[0].record.entry_id == t.entry_id
        assert facts[0].record.tool_run_id == "tool-run:" + digest(
            ["M3.1/tool-run/1", out.image_execution_id, t.entry_id, 1]
        )
    assert ImageInferenceResult.model_validate_json(out.model_dump_json()) == out


def test_x05_data_edge_vs_order_edge_and_recomputed_proof():
    release = paired_release(split=True)
    h = Host(graph_bundle(release, edges=[data_edge(release)]))
    h.override["n05"] = lambda q, r: (
        failed(q, r) if q.logical.payload.entry.tool_scope == "GLOBAL" else r
    )
    out = asyncio.run(h.run())
    ns = out.archive.n05
    assert ns.summary.final_status == "partial_failed"
    (global_run,) = [r for r in ns.entries if r.outcome.target_instance_id is None]
    assert global_run.outcome.status == "failed"
    direct = [r for r in ns.entries if r.outcome.target_instance_id]
    assert (
        sorted((r.provider_called, r.outcome.status) for r in direct)
        == [(False, "failed")] * 2 + [(True, "succeeded")] * 2
    )
    assert all(
        r.issues[0].code == "PREDECESSOR_UNAVAILABLE"
        for r in direct
        if not r.provider_called
    )
    assert h.calls["n05"] == 3
    for c in out.comparisons:
        assert (
            c.comparison_status == "AST_PARTIAL_FAILED"
            and c.ast_summary.failed_categories == ["blocked"]
        )
        assert (
            c.ast_summary.triggered_categories + c.ast_summary.non_triggered_categories
            == ["parking"]
        )


def test_x05_proof_binds_image_entry_condition_evaluator_and_consumed_run():
    release = paired_release(
        split=True, condition={"eq": [{"input": "/source"}, False]}
    )
    h = Host(
        graph_bundle(
            release,
            edges=[
                data_edge(release, use="condition"),
                data_edge(release, "parking", use="condition"),
            ],
        )
    )
    out = asyncio.run(h.run())
    g = out.archive.plan
    records = {r.outcome.entry_id: r for r in out.archive.n05.entries}
    t = next(e for e in g.base.tool_plan.entries if e.target_instance_id is not None)
    rec = records[t.entry_id]
    proof = rec.proof
    assert proof.result == "not_satisfied" and not rec.provider_called
    assert (
        rec.outcome.not_applicable_proof_ref
        == "precondition-proof:" + proof.proof_digest
    )
    consumed = next(i for i in proof.inputs if i.source == "predecessor")
    assert (
        records[consumed.predecessor_run.entry_id].outcome.tool_run_id
        == consumed.predecessor_run.tool_run_id
    )
    assert (
        consumed.source_ref
        == records[consumed.predecessor_run.entry_id].facts[0].fact_id
    )
    assert all(
        r.evidence.status == "COMPLETE"
        for r in asyncio.run(h.archive.get_ast((h.image.image_execution_id, "O0")))[
            1
        ].rule_results
    )
    evaluator = ConditionEvaluator()
    evaluator.verify(proof, g, t, records)
    for k in (
        "entry_id",
        "image_execution_id",
        "precondition_digest",
        "image_plan_digest",
        "run",
        "evaluator",
    ):
        wire = proof.model_dump(exclude={"proof_digest"})
        if k == "run":
            next(i for i in wire["inputs"] if i["source"] == "predecessor")[
                "predecessor_run"
            ]["tool_run_id"] = "foreign"
        elif k == "evaluator":
            wire["evaluator_version_ref"]["version"] = "2"
        else:
            wire[k] = digest("other") if k.endswith("digest") else "other"
        swapped = PreconditionEvaluationProof.model_validate(
            wire | {"proof_digest": digest(wire)}
        )
        with pytest.raises(ValueError, match="INVALID_PRECONDITION_PROOF"):
            evaluator.verify(swapped, g, t, records)


@pytest.mark.parametrize(
    ("condition", "global_condition", "fail", "summary", "statuses"),
    [
        (
            {"literal": False},
            {"literal": False},
            False,
            "completed",
            {"skipped_precondition_unmet"},
        ),
        (
            {"literal": False},
            None,
            True,
            "partial_failed",
            {"failed", "skipped_precondition_unmet"},
        ),
        (None, None, True, "failed", {"failed"}),
        (
            {"all": [False, {"bad": "syntax"}]},
            None,
            False,
            "partial_failed",
            {"succeeded", "plan_error"},
        ),
        (
            {"unsupported": "op"},
            None,
            False,
            "partial_failed",
            {"succeeded", "plan_error"},
        ),
    ],
)
def test_x05_aggregate_skip_failure_and_invalid_expression(
    condition, global_condition, fail, summary, statuses
):
    h = Host(
        graph_bundle(paired_release(condition=condition, predicate=global_condition))
    )
    if fail:
        h.override["n05"] = failed
    out = asyncio.run(h.run())
    assert out.archive.n05.summary.final_status == summary
    assert {r.outcome.status for r in out.archive.n05.entries} == statuses
    if statuses == {"skipped_precondition_unmet"}:
        assert h.calls["n05"] == 0


def test_x05_mixed_success_skip_failure_and_unknown_data():
    release = paired_release(split=True)
    old = asset(release, "rule-blocked")
    steps = [s.model_dump() for s in old.tool_plan_steps]
    next(s for s in steps if s["step_key"] == "detect")["precondition_expression"] = {
        "literal": False
    }
    release = select_rules(release, {old.rule_id: revise(old, tool_plan_steps=steps)})
    h = Host(graph_bundle(release))
    h.override["n05"] = lambda q, r: (
        failed(q, r) if q.logical.payload.entry.target_instance_id == "O1" else r
    )
    out = asyncio.run(h.run())
    assert out.archive.n05.summary.final_status == "partial_failed"
    assert {r.outcome.status for r in out.archive.n05.entries} == {
        "succeeded",
        "failed",
        "skipped_precondition_unmet",
    }
    release = paired_release(split=True, condition={"input": "/source"})
    h = Host(
        graph_bundle(
            release,
            edges=[
                data_edge(release, use="condition"),
                data_edge(release, "parking", use="condition"),
            ],
        )
    )
    h.override["n05"] = failed
    out = asyncio.run(h.run())
    assert h.calls["n05"] == 1
    assert all(
        r.proof.result == "unknown"
        and r.outcome.status == "failed"
        and not r.provider_called
        for r in out.archive.n05.entries
        if r.outcome.target_instance_id
    )


@pytest.mark.parametrize(
    ("kind", "status", "evidence"),
    [
        ("empty", "UNKNOWN", "COMPLETE"),
        ("unknown", "UNKNOWN", "COMPLETE"),
        ("null", "ERROR", "UNAVAILABLE"),
        ("missing", "MISSING", "UNAVAILABLE"),
        ("bad_skip", "UNAVAILABLE", "UNAVAILABLE"),
        ("error", "ERROR", "UNAVAILABLE"),
    ],
)
def test_b07_n05_empty_unknown_null_and_unverified_skip(kind, status, evidence):
    h = Host()

    def handler(q, r):
        if kind == "empty":
            return r.model_copy(update={"status": "succeeded_no_fact", "outputs": []})
        if kind == "bad_skip":
            return r.model_copy(
                update={"status": "skipped_precondition_unmet", "outputs": []}
            )
        fields = (
            []
            if kind == "missing"
            else [
                ToolOutputValue(
                    fact_key="flag",
                    status="unknown" if kind == "unknown" else "known",
                    value="bad" if kind == "error" else None,
                )
            ]
        )
        return r.model_copy(update={"outputs": fields})

    h.override["n05"] = handler
    out = asyncio.run(h.run())
    row = asyncio.run(h.archive.get_ast((out.image_execution_id, "O0")))[
        1
    ].rule_results[0]
    assert row.evidence.status == evidence
    trace = next(f for f in row.trace.facts if f.tool_binding)
    assert trace.evidence.fact_status == status
    if kind == "bad_skip":
        assert out.archive.n05.entries[0].issues[0].code == "INVALID_PRECONDITION_PROOF"


def test_b07_optional_failure_absorbed_while_required_category_fails():
    h = Host(graph_bundle(optional_rule()))
    h.override["n05"] = failed
    out = asyncio.run(h.run())
    c = out.comparisons[1]
    assert c.ast_summary.non_triggered_categories == [
        "blocked"
    ] and c.ast_summary.failed_categories == ["parking"]
    assert c.comparison_status == "AST_PARTIAL_FAILED"
    assert [(e.category_id, e.status) for e in c.evidence_completeness_by_category] == [
        ("blocked", "PARTIAL"),
        ("parking", "UNAVAILABLE"),
    ]


def test_x06_swapped_live_entry_responses_cannot_cross_feed():
    async def exercise():
        h = Host(graph_bundle(paired_release()))
        pending = {}
        barrier = asyncio.Barrier(2)

        async def swap(q, r):
            t = q.logical.payload.entry.target_instance_id
            if t is None:
                return r
            pending[t] = r
            await barrier.wait()
            return pending["O1" if t == "O0" else "O0"]

        h.override["n05"] = swap
        out = await asyncio.wait_for(h.run(), 5)
        a = out.archive.n05
        assert a.summary.final_status == "partial_failed"
        for r in a.entries:
            if r.outcome.target_instance_id is None:
                assert r.outcome.status == "succeeded" and len(r.facts) == 1
            else:
                assert r.outcome.status == "failed" and not r.facts
                assert r.issues[0].code == "RESPONSE_IDENTITY_MISMATCH"

    asyncio.run(exercise())


@pytest.mark.parametrize("as_dict", [False, True])
def test_x06_invalid_nested_grounding_instance_is_rejected_before_planner(as_dict):
    h = Host()

    def corrupt(q, r):
        original = r.grounding.rows[0]
        row = original.model_copy(
            update={
                "subject_ref": original.subject_ref.model_copy(update={"version": ""})
            }
        )
        invalid = r.model_copy(
            update={"grounding": r.grounding.model_copy(update={"rows": [row]})}
        )
        return invalid.model_dump() if as_dict else invalid

    h.override["n03"] = corrupt
    out = asyncio.run(h.run())
    assert (
        out.failure_code == "n03_failed"
        and out.failure_reason == "INVALID_ADAPTER_RESPONSE"
    )
    assert out.archive.plan is None and not h.calls["n04"] and not h.calls["n05"]


def test_b08_target_to_global_fanin_waits_for_all_actual_predecessors():
    async def exercise():
        h = Host(graph_bundle(paired_release(reverse_edge=True)))
        barrier = asyncio.Barrier(2)
        completed = set()

        async def gated(q, r):
            t = q.logical.payload.entry.target_instance_id
            if t:
                await barrier.wait()
                completed.add(t)
            else:
                assert completed == {"O0", "O1"}
            return r

        h.override["n05"] = gated
        out = await asyncio.wait_for(h.run(), 5)
        entry = next(
            e
            for e in out.archive.plan.base.tool_plan.entries
            if e.target_instance_id is None
        )
        assert (
            len(entry.dependency_entry_ids) == 2
            and out.archive.n05.summary.final_status == "completed"
        )

    asyncio.run(exercise())


def test_b01_wp_a2_case_02_audit_survives_graph_comparison():
    case = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "docs/contracts/fixtures/wp_a2/case_02.input.json"
        ).read_text()
    )
    release = paired_release()
    ranking = revise(asset(release, "ranking"), min_candidate_score=0.5)
    mapping = revise(
        asset(release, "mapping"),
        margin=case["margin"],
        empty_ranking_non_violation_threshold=case[
            "empty_ranking_non_violation_threshold"
        ],
    )
    release = select_rules(
        release,
        {"ranking": ranking, "mapping": mapping},
        ranking_policy_ref=ranking.asset_ref,
        mapping_policy_ref=mapping.asset_ref,
    )
    h = Host(graph_bundle(release))
    score = case["active_ranking"][0]["score"]

    def jev_reply(req, reply):
        rows = json.loads(reply.raw_text)["results"]
        rows[1] = jev(1, [candidate(0, score)], case["non_violation_score"])
        return reply.model_copy(update={"raw_text": json.dumps({"results": rows})})

    h.override["n06"] = jev_reply
    out = asyncio.run(h.run())
    c = out.comparisons[1]
    assert (
        c.comparison_status == "AGREE_NON_VIOLATION"
        and c.jev_judgment.top_verdict == "NON_VIOLATION"
    )
    assert [v.score for v in c.jev_judgment.active_ranking] == [0.55]
    assert c.topk_metrics.jev_active_count == 0


def test_b07_nullable_tool_null_is_valid_complete_evidence():
    release = release_sample(variant="aliased")
    old_tool = asset(release, "detection")
    tool = revise(
        old_tool,
        output_schema=[old_tool.output_schema[0].model_dump() | {"nullable": True}],
    )
    changes = {tool.tool_id: tool}
    for cat in ("parking", "blocked"):
        rule = asset(release, "rule-" + cat)
        step = rule.tool_plan_steps[0]
        expr = binary(
            "and",
            observation("visible", producer=rule.question_dependencies[0].question_ref),
            tool_fact(step=step.step_key, producer=tool.asset_ref),
        )
        changes[rule.rule_id] = revise(
            rule,
            tool_plan_steps=[step.model_dump() | {"tool_ref": tool.asset_ref}],
            ast_definition=definition(expr),
        )
    h = Host(graph_bundle(select_rules(release, changes, tool_refs=[tool.asset_ref])))
    h.override["n05"] = lambda q, r: r.model_copy(
        update={
            "outputs": [ToolOutputValue(fact_key="flag", status="known", value=None)]
        }
    )
    out = asyncio.run(h.run())
    assert out.archive.n05.entries[0].facts[0].status == "NULL"
    _, art = asyncio.run(h.archive.get_ast((out.image_execution_id, "O0")))
    assert all(r.evidence.status == "COMPLETE" for r in art.rule_results)
    assert [
        f.evidence.fact_status
        for r in art.rule_results
        for f in r.trace.facts
        if f.tool_binding
    ] == ["NULL", "NULL"]


def test_b07_timeout_locks_run_and_late_tool_output_never_enters_facts():
    async def exercise():
        h = Host(graph_bundle(paired_release(), config={"timeout_ms": 250}))
        release = asyncio.Event()
        returned = asyncio.Event()

        async def execute(req, reply):
            if req.logical.payload.entry.target_instance_id == "O1":
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    await release.wait()
                returned.set()
            return reply

        h.override["n05"] = execute
        out = await asyncio.wait_for(h.run(), 5)
        sealed = out.model_dump_json()
        ns = out.archive.n05
        assert ns.summary.final_status == "partial_failed"
        by_target = {r.outcome.target_instance_id: r for r in ns.entries}
        timed = by_target["O1"]
        assert (
            timed.issues[0].code == "timeout"
            and timed.outcome.status == "failed"
            and timed.facts == []
        )
        assert (
            by_target["O0"].outcome.status == "succeeded"
            and out.comparisons[0].comparison_status == "AGREE_TOP1"
        )
        release.set()
        await returned.wait()
        await asyncio.sleep(0)
        assert out.model_dump_json() == sealed
        assert any(
            k.tool_run_id == timed.outcome.tool_run_id and late
            for k, _, late, _ in h.archive.operations
        )

    asyncio.run(exercise())
