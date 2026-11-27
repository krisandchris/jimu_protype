import json

import pytest
from pydantic import ValidationError

from jimu.contracts import (
    BundleImagePlan,
    ComparisonProtocolFailure,
    FinalToolOutcome,
    ImageTargetCatalog,
    RuntimeTargetReferenceCatalog,
    TargetASTExecution,
    TargetComparisonResult,
)
from jimu.contracts.canonical import digest
from jimu.runtime import adjudicate_bundle_target, plan_bundle_image
from jimu.runtime.n06_ranking import N06ImageFailure
from tests.ast_samples import fact, tool_record
from tests.bundle_samples import image_plan, materialize, release_sample, select_rules
from tests.control_plane.samples import asset, revise, sample_snapshot
from tests.samples import case_bytes, wire_target


def final_inputs(bundle, plan, *, target="O1", failed=(), visible=True):
    image = plan.target_catalog.image_execution_id
    question = bundle.n04_plan.question_catalog.entries[0].question_ref
    facts = [
        fact("visible", target=target, image=image, question=question, value=visible)
    ]
    outcomes = []
    templates = {s.template_step_id: s for s in bundle.n05_plan.steps}
    for entry in plan.tool_plan.entries:
        if entry.target_instance_id not in (None, target):
            continue
        template = templates[entry.template_step_id]
        run = "run/" + entry.entry_id
        ok = entry.entry_id not in failed
        outcomes.append(
            FinalToolOutcome(
                image_execution_id=image,
                n05_execution_id="execution-1",
                entry_id=entry.entry_id,
                tool_run_id=run,
                tool_ref=entry.tool_ref,
                target_instance_id=entry.target_instance_id,
                status="succeeded" if ok else "failed",
            )
        )
        if ok:
            facts.append(
                tool_record(
                    value=True,
                    scope=entry.tool_scope,
                    step=template.sources[0].step_key,
                    entry=entry.entry_id,
                    run=run,
                    tool=entry.tool_ref,
                    image=image,
                    target=target,
                )
            )
    return dict(
        plan=plan,
        target_instance_id=target,
        evidence_catalog=[],
        n04_final_attempt_id="attempt-2",
        n05_execution_id="execution-1",
        tool_outcomes=outcomes,
        facts=facts,
    )


def outputs(bundle, plan, violation=True):
    scores = (
        [
            (c.category_index, 0.98 - i * 0.01)
            for i, c in enumerate(bundle.category_catalog.entries)
        ]
        if violation
        else []
    )
    return json.dumps(
        {
            "results": [
                wire_target(t.target_ref_index, scores, 0.01 if scores else 1)
                for t in plan.target_catalog.entries
            ]
        }
    )


@pytest.mark.parametrize(
    ("visible", "expected"), [(True, "AGREE_TOP1"), (False, "AGREE_NON_VIOLATION")]
)
def test_bundle_json_drives_real_agreement_and_resolvable_archived_traces(
    visible, expected
):
    bundle = materialize(release_sample())
    plan = image_plan(bundle)
    records = []
    result = adjudicate_bundle_target(
        bundle,
        **final_inputs(bundle, plan, visible=visible),
        raw_n06=outputs(bundle, plan, visible),
        archive_ast=records.append,
    )
    assert (
        isinstance(result, TargetComparisonResult)
        and result.comparison_status == expected
    )
    assert result.provenance.bundle_digest == bundle.bundle_hash
    assert (
        result.provenance.compiled_tool_plan_digest
        == bundle.n05_plan.compiled_tool_plan_digest
    )
    assert (
        result.provenance.runtime_tool_plan_hash
        == plan.tool_plan.runtime_tool_plan_hash
    )
    assert (
        TargetComparisonResult.model_validate_json(result.model_dump_json()) == result
    )
    (archived,) = records
    restored = TargetASTExecution.model_validate_json(archived.model_dump_json())
    assert restored == archived
    for diff in result.per_category_diffs:
        row = restored.resolve(diff.rule_judgment_ref)
        assert row.judgment.category_id == diff.category_id
        assert row.judgment.rule_trace_ref == diff.rule_judgment_ref
        assert row.evidence.status == "COMPLETE" and row.trace.nodes


@pytest.mark.parametrize("variant", ["shared", "precondition"])
def test_isolated_and_shared_global_entries_reach_evidence_judgment_and_trace(variant):
    bundle = materialize(release_sample(variant=variant))
    plan = image_plan(bundle, targets=(("O1", "OBJECT"), ("O2", "OBJECT")))
    expected = {
        r.category_id: r.tool_bindings[0].template_step_id for r in bundle.rules
    }
    by_template = {e.template_step_id: e for e in plan.tool_plan.entries}
    shared = variant == "shared"
    assert len(by_template) == (1 if shared else 2)
    assert all(e.target_instance_id is None for e in by_template.values())
    failed = [] if shared else [by_template[expected["blocked"]].entry_id]
    for target in ("O1", "O2"):
        records = []
        inputs = final_inputs(bundle, plan, target=target, failed=failed)
        assert len(inputs["tool_outcomes"]) == len(by_template)
        res = adjudicate_bundle_target(
            bundle, **inputs, raw_n06=outputs(bundle, plan), archive_ast=records.append
        )
        assert res.comparison_status == (
            "AGREE_TOP1" if shared else "AST_PARTIAL_FAILED"
        )
        for row in records[0].rule_results:
            category = row.judgment.category_id
            tool = next(f for f in row.trace.facts if f.tool_binding)
            physical = by_template[expected[category]]
            assert tool.tool_binding.rule_ref == row.judgment.rule_ref
            assert tool.tool_binding.step_key == "detect"
            assert (
                tool.tool_binding.entry_id
                == tool.tool_outcome.entry_id
                == physical.entry_id
            )
            assert tool.tool_binding.template_step_id == physical.template_step_id
            assert tool.tool_outcome.tool_run_id == "run/" + physical.entry_id
            ok = physical.entry_id not in failed
            assert row.judgment.status == ("TRIGGERED" if ok else "FAILED")
            assert row.evidence.status == ("COMPLETE" if ok else "UNAVAILABLE")
            assert tool.evidence.fact_status == ("KNOWN" if ok else "UNAVAILABLE")


def test_target_template_instantiates_once_per_evaluated_target_and_is_traceable():
    bundle = materialize(release_sample(tool_scope="TARGET"))
    targets = (("O1", "OBJECT"), ("O2", "OBJECT"), ("ignored", "OBJECT"))
    selected = {("O1", "blocked"), ("O2", "parking")}
    plan = image_plan(bundle, targets, selected=selected)
    entries = {e.target_instance_id: e for e in plan.tool_plan.entries}
    assert set(entries) == {"O1", "O2"}
    assert len({e.entry_id for e in entries.values()}) == 2
    assert len({e.template_step_id for e in entries.values()}) == 1
    assert {t.target_instance_id for t in plan.observation_tasks} == entries.keys()
    assert not {e.entry_id for e in entries.values()} & {
        e.entry_id
        for e in image_plan(
            bundle, targets, image="another", selected=selected
        ).tool_plan.entries
    }
    for target, physical in entries.items():
        archive = []
        res = adjudicate_bundle_target(
            bundle,
            **final_inputs(bundle, plan, target=target),
            raw_n06=outputs(bundle, plan),
            archive_ast=archive.append,
        )
        diff = next(d for d in res.per_category_diffs if d.rule_judgment_ref)
        row = archive[0].resolve(diff.rule_judgment_ref)
        source = next(f for f in row.trace.facts if f.tool_binding)
        assert source.tool_binding.entry_id == physical.entry_id
        assert source.record.entry_id == physical.entry_id
        assert source.tool_outcome.target_instance_id == target


@pytest.mark.parametrize("scope", ["GLOBAL", "TARGET"])
def test_joint_image_results_are_projected_by_actual_rule_and_physical_entry(scope):
    bundle = materialize(release_sample(tool_scope=scope, variant="precondition"))
    targets = (("O1", "OBJECT"), ("O2", "OBJECT"))
    plan = image_plan(bundle, targets, selected={("O1", "blocked"), ("O2", "parking")})
    templates = {
        r.category_id: r.tool_bindings[0].template_step_id for r in bundle.rules
    }
    entries = {e.template_step_id: e.entry_id for e in plan.tool_plan.entries}
    failed = entries[templates["blocked"]]
    tool_facts, outcomes, observations = {}, {}, []
    for target, _ in targets:
        data = final_inputs(bundle, plan, target=target, failed=[failed])
        for row in data["facts"]:
            if row.entry_id is None:
                observations.append(row)
            else:
                tool_facts[row.entry_id] = row
        outcomes.update({o.entry_id: o for o in data["tool_outcomes"]})
    assert len(outcomes) == len(observations) == 2 and len(tool_facts) == 1
    for target, category in [("O1", "blocked"), ("O2", "parking")]:
        archive = []
        result = adjudicate_bundle_target(
            bundle,
            plan=plan,
            target_instance_id=target,
            facts=[*observations, *tool_facts.values()],
            tool_outcomes=list(outcomes.values()),
            n04_final_attempt_id="attempt-2",
            n05_execution_id="execution-1",
            evidence_catalog=[],
            raw_n06=outputs(bundle, plan),
            archive_ast=archive.append,
        )
        (row,) = archive[0].rule_results
        assert row.judgment.category_id == category
        assert row.judgment.status == ("FAILED" if target == "O1" else "TRIGGERED")
        source = next(f for f in row.trace.facts if f.tool_binding)
        assert source.tool_outcome.entry_id == entries[templates[category]]
        assert result.comparison_status == (
            "AST_FAILED" if target == "O1" else "AGREE_TOP1"
        )


def test_n04_task_dedup_preserves_rule_scope_and_isolates_other_rules_facts():
    bundle = materialize(release_sample(narrow=True))
    plan = image_plan(bundle, (("O1", "OBJECT"), ("G", "OBJECT_GROUP")))
    assert [
        (t.target_instance_id, [r.asset_id for r in t.source_rule_refs])
        for t in plan.observation_tasks
    ] == [("G", ["rule-parking"]), ("O1", ["rule-blocked"])]
    records = []
    res = adjudicate_bundle_target(
        bundle,
        **final_inputs(bundle, plan),
        raw_n06=outputs(bundle, plan),
        archive_ast=records.append,
    )
    assert res.comparison_status == "AST_PARTIAL_FAILED"
    parking = next(
        r for r in records[0].rule_results if r.judgment.category_id == "parking"
    )
    assert parking.evidence.missing_dependency_refs[0].target_scope == "OBJECT_GROUP"
    assert parking.trace.facts[0].record is None


def test_projection_rejects_foreign_image_outcome_even_when_target_does_not_use_it():
    bundle = materialize(release_sample(tool_scope="TARGET"))
    plan = image_plan(bundle, (("O1", "OBJECT"), ("O2", "OBJECT")))
    data = final_inputs(bundle, plan, target="O1")
    (other,) = final_inputs(bundle, plan, target="O2")["tool_outcomes"]
    data["tool_outcomes"].append(
        other.model_copy(update={"image_execution_id": "foreign"})
    )
    with pytest.raises(
        ValueError, match="final tool outcome differs from the image plan"
    ):
        adjudicate_bundle_target(
            bundle,
            **data,
            raw_n06=outputs(bundle, plan),
            archive_ast=[].append,
        )


def test_bad_image_json_preserves_all_traces_before_n06_failed():
    bundle = materialize(release_sample())
    plan = image_plan(bundle)
    records = []
    with pytest.raises(N06ImageFailure, match="n06_json_parse_failed"):
        adjudicate_bundle_target(
            bundle,
            **final_inputs(bundle, plan),
            raw_n06="{",
            archive_ast=records.append,
            policy_lock=bundle.policy_lock,
        )
    (archived,) = records
    restored = TargetASTExecution.model_validate_json(archived.model_dump_json())
    assert restored == archived and len(restored.rule_results) == 2
    for ref in restored.summary.rule_judgment_refs:
        result = restored.resolve(ref)
        assert (
            result.judgment.rule_trace_ref == ref
            and result.trace.nodes
            and result.evidence.status == "COMPLETE"
        )


def test_case_02_preserves_audit_candidate_and_isolates_inactive_catalog_category():
    projection = json.loads(case_bytes("02"))
    (row,) = projection["active_ranking"]
    snapshot = release_sample()
    rule = revise(asset(snapshot, "rule-parking"), category_id=row["category_id"])
    ranking = revise(asset(snapshot, "ranking"), min_candidate_score=0.5)
    mapping = revise(
        asset(snapshot, "mapping"),
        margin=projection["margin"],
        empty_ranking_non_violation_threshold=projection[
            "empty_ranking_non_violation_threshold"
        ],
    )
    release = select_rules(
        snapshot,
        {a.asset_id: a for a in (rule, ranking, mapping)},
        active=[row["category_id"]],
        ranking_policy_ref=ranking.asset_ref,
        mapping_policy_ref=mapping.asset_ref,
    )
    bundle = materialize(release)
    plan = image_plan(bundle)
    inactive, active = bundle.category_catalog.entries
    wire = wire_target(
        0,
        [(inactive.category_index, 0.99), (active.category_index, row["score"])],
        projection["non_violation_score"],
    )
    archive = []
    res = adjudicate_bundle_target(
        bundle,
        **final_inputs(bundle, plan, visible=False),
        raw_n06=json.dumps({"results": [wire]}),
        archive_ast=archive.append,
    )
    assert res.comparison_status == "AGREE_NON_VIOLATION"
    jev = res.jev_judgment
    assert jev.top_verdict == "NON_VIOLATION" and res.topk_metrics.jev_active_count == 0
    assert [(r.category_id, r.score) for r in jev.active_ranking] == [
        (active.category_id, 0.55)
    ]
    assert [r.category_id for r in jev.isolated_categories] == [inactive.category_id]
    assert [r.judgment.rule_ref for r in archive[0].rule_results] == [rule.asset_ref]


@pytest.mark.parametrize("side", ["ranking_policy_ref", "mapping_policy_ref"])
@pytest.mark.parametrize("n06", ["valid", "missing_target", "bad_json"])
def test_conflicting_policy_lock_stops_before_archiving_or_parsing_n06(side, n06):
    bundle = materialize(release_sample())
    plan = image_plan(bundle, (("O1", "OBJECT"), ("O2", "OBJECT")))
    ref = getattr(bundle.policy_lock, side).model_copy(
        update={"content_hash": "sha256:" + "0" * 64}
    )
    wrong = bundle.policy_lock.model_copy(update={side: ref})
    records = []
    result = adjudicate_bundle_target(
        bundle,
        **final_inputs(bundle, plan),
        raw_n06={
            "bad_json": "{",
            "missing_target": json.dumps({"results": [wire_target(1, [], 1)]}),
            "valid": outputs(bundle, plan),
        }[n06],
        archive_ast=records.append,
        policy_lock=wrong,
    )
    assert (
        isinstance(result, ComparisonProtocolFailure)
        and result.error_code == "PROVENANCE_MISMATCH"
    )
    assert (
        ComparisonProtocolFailure.model_validate_json(result.model_dump_json())
        == result
    )
    assert not records
    assert (result.image_execution_id, result.target_instance_id) == ("image", "O1")


def test_external_lock_is_checked_before_final_fact_execution_identity():
    bundle = materialize(release_sample())
    plan = image_plan(bundle)
    inputs = final_inputs(bundle, plan) | {"n04_final_attempt_id": "unrelated"}
    records = []
    lock = bundle.policy_lock.model_copy(
        update={
            "ranking_policy_ref": bundle.policy_lock.ranking_policy_ref.model_copy(
                update={"content_hash": digest("different ranking policy")}
            )
        }
    )
    result = adjudicate_bundle_target(
        bundle, **inputs, raw_n06="{", archive_ast=records.append, policy_lock=lock
    )
    assert isinstance(result, ComparisonProtocolFailure)
    assert result.error_code == "PROVENANCE_MISMATCH" and not records
    with pytest.raises(
        ValueError, match="observation differs from the planned task or final attempt"
    ):
        adjudicate_bundle_target(
            bundle,
            **inputs,
            raw_n06="{",
            archive_ast=records.append,
            policy_lock=bundle.policy_lock,
        )


def test_replaced_policy_in_loaded_bundle_is_rejected_at_the_runtime_boundary():
    bundle = materialize(release_sample())
    plan = image_plan(bundle)
    inputs = final_inputs(bundle, plan)
    bad = bundle.model_copy(
        update={
            "ranking_policy": bundle.ranking_policy.model_copy(
                update={"content_hash": "sha256:" + "0" * 64}
            )
        }
    )
    result = adjudicate_bundle_target(
        bad, **inputs, raw_n06=outputs(bundle, plan), archive_ast=[].append
    )
    assert (
        isinstance(result, ComparisonProtocolFailure)
        and result.error_code == "PROVENANCE_MISMATCH"
    )


def test_clean_frame_and_runtime_dependency_edges_use_only_activated_sources():
    bundle = materialize(sample_snapshot())
    targets = (("O1", "OBJECT"), ("O2", "OBJECT"))
    plan = image_plan(bundle, targets, selected={("O1", "parking")})
    entries = {e.tool_scope: e for e in plan.tool_plan.entries}
    assert entries["TARGET"].target_instance_id == "O1"
    assert entries["TARGET"].dependency_entry_ids == [entries["GLOBAL"].entry_id]
    empty = image_plan(bundle, targets, selected=set())
    archive = []
    assert empty.tool_plan.entries == empty.observation_tasks == []
    assert (
        adjudicate_bundle_target(
            bundle,
            plan=empty,
            target_instance_id="O1",
            facts=[],
            tool_outcomes=[],
            n04_final_attempt_id=None,
            n05_execution_id=None,
            evidence_catalog=[],
            raw_n06="{",
            archive_ast=archive.append,
        )
        is None
    )
    assert not archive


def test_image_plan_bytes_ignore_target_and_evaluation_order_without_reindexing():
    bundle = materialize(release_sample(tool_scope="TARGET"))
    plan = image_plan(bundle, targets=(("O2", "OBJECT"), ("O1", "OBJECT")))
    entries = plan.target_catalog.entries
    assert [(e.target_ref_index, e.target_instance_id) for e in entries] == [
        (0, "O2"),
        (1, "O1"),
    ]
    evaluations = plan.active_evaluations
    assert {(e.target_instance_id, e.category_id) for e in evaluations} == {
        (t, c) for t in ("O1", "O2") for c in ("blocked", "parking")
    }
    reversed_catalog = plan.target_catalog.model_copy(
        update={"entries": list(reversed(entries))}
    )
    permuted = plan_bundle_image(
        bundle,
        target_catalog=reversed_catalog,
        active_evaluations=list(reversed(evaluations)),
    )
    assert permuted.model_dump_json().encode() == plan.model_dump_json().encode()


def test_zero_n03_targets_yield_a_clean_image_plan_and_n06_stays_nonempty():
    bundle = materialize(release_sample())
    catalog = ImageTargetCatalog(
        image_execution_id="empty", catalog_digest="targets", entries=[]
    )
    plan = plan_bundle_image(bundle, target_catalog=catalog, active_evaluations=[])
    assert (
        plan.target_catalog.entries
        == plan.active_evaluations
        == plan.observation_tasks
        == plan.tool_plan.entries
        == []
    )
    assert BundleImagePlan.model_validate_json(plan.model_dump_json()) == plan
    with pytest.raises(ValidationError) as err:
        RuntimeTargetReferenceCatalog.model_validate(catalog.model_dump())
    assert [(e["loc"], e["type"]) for e in err.value.errors()] == [
        (("entries",), "too_short")
    ]


def test_different_rule_local_keys_resolve_to_the_same_physical_fact_and_run():
    bundle = materialize(release_sample(variant="aliased"))
    plan = image_plan(bundle)
    (physical,) = plan.tool_plan.entries
    data = final_inputs(bundle, plan)
    (fact,) = [r for r in data["facts"] if r.entry_id]
    (outcome,) = data["tool_outcomes"]
    archive = []
    result = adjudicate_bundle_target(
        bundle, **data, raw_n06=outputs(bundle, plan), archive_ast=archive.append
    )
    assert result.comparison_status == "AGREE_TOP1"
    (execution,) = archive
    restored = TargetASTExecution.model_validate_json(execution.model_dump_json())
    local_keys = {}
    for diff in result.per_category_diffs:
        row = restored.resolve(diff.rule_judgment_ref)
        source = next(f for f in row.trace.facts if f.tool_binding)
        local_keys[row.judgment.category_id] = source.tool_binding.step_key
        assert source.fact_ref.step_key == source.tool_binding.step_key
        assert source.tool_binding.rule_ref == row.judgment.rule_ref
        assert source.tool_binding.template_step_id == physical.template_step_id
        assert source.tool_binding.entry_id == physical.entry_id
        assert source.record == fact and source.tool_outcome == outcome
        assert source.record.tool_run_id == outcome.tool_run_id
        assert row.evidence.status == "COMPLETE" and row.judgment.status == "TRIGGERED"
    assert local_keys == {"blocked": "detect", "parking": "scan"}


@pytest.mark.parametrize(
    "defect", ["question_index", "missing_task", "extra_entry", "missing_edge"]
)
def test_resealed_image_plan_must_match_the_bundle_projection(defect):
    base = sample_snapshot()
    rule = asset(base, "rule-blocked")
    steps = [s.model_dump() for s in rule.tool_plan_steps]
    next(s for s in steps if s["step_key"] == "detect")["input_binding"] = {
        "threshold": 0.9
    }
    bundle = materialize(
        select_rules(base, {rule.rule_id: revise(rule, tool_plan_steps=steps)})
    )
    plan = image_plan(bundle, selected={("O1", "parking")})
    raw = plan.model_dump()
    tool_plan = raw["tool_plan"]
    if defect == "question_index":
        raw["observation_tasks"][0]["question_index"] += 1
    elif defect == "missing_task":
        raw["observation_tasks"].pop()
    elif defect == "extra_entry":
        issued = {e.entry_id for e in plan.tool_plan.entries}
        extra = next(
            e for e in image_plan(bundle).tool_plan.entries if e.entry_id not in issued
        )
        tool_plan["entries"].append(extra.model_dump())
        tool_plan["entries"].sort(key=lambda e: e["entry_id"])
    else:
        child = next(e for e in tool_plan["entries"] if e["tool_scope"] == "TARGET")
        parent = next(e for e in tool_plan["entries"] if e["tool_scope"] == "GLOBAL")
        assert child["dependency_entry_ids"] == [parent["entry_id"]]
        child["dependency_entry_ids"] = []
    tool_plan["runtime_tool_plan_hash"] = digest(
        [
            tool_plan["compiled_tool_plan_digest"],
            tool_plan["image_execution_id"],
            tool_plan["entries"],
        ]
    )
    raw["target_planning_snapshot_hash"] = digest(
        {k: v for k, v in raw.items() if k != "target_planning_snapshot_hash"}
    )
    forged = BundleImagePlan.model_validate_json(json.dumps(raw))
    archive = []
    result = adjudicate_bundle_target(
        bundle,
        **(final_inputs(bundle, plan) | {"plan": forged}),
        raw_n06="{",
        archive_ast=archive.append,
    )
    assert (
        isinstance(result, ComparisonProtocolFailure)
        and result.error_code == "PROVENANCE_MISMATCH"
    )
    assert forged.target_planning_snapshot_hash in result.source_refs
    assert plan.target_planning_snapshot_hash in result.source_refs
    assert not archive
