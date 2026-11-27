import json
import os
import subprocess
import sys

import pytest

from jimu.compiler import compile_bundle
from jimu.contracts import BundleCompileResult
from jimu.contracts.canonical import digest
from jimu.control_plane import validate_declarative_snapshot
from tests.ast_samples import INT, definition, literal
from tests.bundle_samples import (
    engineering_locks,
    materialize,
    release_sample,
    select_rules,
    shuffled,
)
from tests.control_plane.samples import asset, revise, sample_snapshot, wire_asset


def test_n04_merges_required_by_concrete_scope_and_preserves_rule_paths():
    bundle = materialize(release_sample())
    obj, group = bundle.n04_plan.entries
    assert (obj.target_kind, group.target_kind) == ("OBJECT", "OBJECT_GROUP")
    assert obj.required and group.required
    assert [
        (s.category_id, s.rule_ref.asset_id, s.source_ast_path, s.rule_required)
        for s in obj.sources
    ] == [
        ("blocked", "rule-blocked", "$.root.left", False),
        ("parking", "rule-parking", "$.root.left", True),
    ]
    assert [s.category_id for s in group.sources] == ["parking"]
    (q,) = bundle.n04_plan.question_catalog.entries
    assert q.target_kinds == ["OBJECT", "OBJECT_GROUP"]
    assert [f.field_key for f in q.output_fields] == ["state", "visible"]
    assert [r.question_bindings[0].target_scope for r in bundle.rules] == [
        "OBJECT",
        "BOTH",
    ]
    assert obj.question_ref == group.question_ref == q.question_ref
    assert obj.query_digest == group.query_digest == q.query_digest


def test_rule_specific_question_scope_is_independent_of_rule_and_catalog_scope():
    bundle = materialize(release_sample(narrow=True))
    obj, group = bundle.n04_plan.entries
    assert not obj.required and group.required
    assert [s.category_id for s in obj.sources] == ["blocked"]
    assert [s.category_id for s in group.sources] == ["parking"]
    parking = bundle.rules[1]
    assert (
        parking.compiled_ast.target_scope,
        parking.compiled_ast.bindings[0].dependency.target_scope,
    ) == ("BOTH", "OBJECT_GROUP")


@pytest.mark.parametrize(
    ("variant", "count"),
    [("shared", 1), ("precondition", 2), ("params", 2), ("tool", 2), ("scope", 2)],
)
def test_o05_22_23_identity_is_exact_and_all_local_bindings_survive(variant, count):
    bundle = materialize(release_sample(variant=variant))
    steps = bundle.n05_plan.steps
    assert len(steps) == count
    assert {t.template_step_id for t in steps} == {
        r.tool_bindings[0].template_step_id for r in bundle.rules
    }
    assert sorted(
        (s.rule_ref.asset_id, s.step_key) for t in steps for s in t.sources
    ) == [("rule-blocked", "detect"), ("rule-parking", "detect")]
    if variant == "precondition":
        assert len({s.precondition_digest for s in steps}) == 2
        assert len({(s.param_digest, s.tool_ref, s.tool_scope) for s in steps}) == 1
    if variant == "tool":
        assert {s.tool_ref.asset_id for s in steps} == {"detection", "scanner"}
    if variant == "scope":
        assert {s.tool_scope for s in steps} == {"TARGET", "GLOBAL"}
        assert (
            len({(s.tool_ref, s.param_digest, s.precondition_digest) for s in steps})
            == 1
        )


def test_identical_prompts_and_field_keys_from_distinct_questions_stay_separate():
    base = release_sample()
    original = asset(base, "condition")
    other = revise(original, question_id="condition-other")
    rule = asset(base, "rule-blocked")
    ast = rule.ast_definition.model_dump()
    ast["root"]["left"]["declaration"]["fact_ref"]["question_ref"] = other.asset_ref
    changed = revise(
        rule,
        ast_definition=ast,
        question_dependencies=[
            {"question_ref": other.asset_ref, "target_scope": "OBJECT"}
        ],
    )
    release = select_rules(
        base,
        {rule.asset_id: changed},
        extra_assets=[other],
        question_refs=[original.asset_ref, other.asset_ref],
    )
    bundle = materialize(release)
    rows = [e for e in bundle.n04_plan.entries if e.target_kind == "OBJECT"]
    assert [e.question_ref for e in rows] == [original.asset_ref, other.asset_ref]
    assert len({(e.field_key, e.query_digest) for e in rows}) == 1
    assert [e.required for e in rows] == [True, False]


@pytest.mark.parametrize(
    ("asset_id", "ref_list", "code"),
    [
        ("condition", "question_refs", "question_version_conflict"),
        ("detection", "tool_refs", "tool_version_conflict"),
    ],
)
def test_o03_06_and_tool_version_conflicts_block_even_fully_resealed_releases(
    asset_id, ref_list, code
):
    snapshot = release_sample()
    old = asset(snapshot, asset_id)
    new = revise(old, version="2")
    rule = asset(snapshot, "rule-parking")
    ast = rule.ast_definition.model_dump()
    if asset_id == "condition":
        ast["root"]["left"]["declaration"]["fact_ref"]["question_ref"] = new.asset_ref
        change = {
            "question_dependencies": [
                {"question_ref": new.asset_ref, "target_scope": "BOTH"}
            ]
        }
    else:
        ast["root"]["right"]["declaration"]["fact_ref"]["tool_ref"] = new.asset_ref
        change = {
            "tool_plan_steps": [
                rule.tool_plan_steps[0].model_dump() | {"tool_ref": new.asset_ref}
            ]
        }
    other = revise(rule, ast_definition=ast, **change)
    snapshot = select_rules(
        snapshot,
        {rule.rule_id: other},
        extra_assets=[new],
        **{ref_list: [new.asset_ref, old.asset_ref]},
    )
    result = compile_bundle(snapshot, engineering_manifest=engineering_locks())
    assert result.bundle is None and [(i.code, i.detail) for i in result.errors] == [
        (code, "1.0, 2")
    ]
    assert (
        compile_bundle(
            shuffled(snapshot), engineering_manifest=engineering_locks()
        ).model_dump_json()
        == result.model_dump_json()
    )


def test_full_catalog_stays_fixed_with_inactive_and_empty_scope():
    snapshot = sample_snapshot()
    one = materialize(snapshot)
    none = materialize(select_rules(snapshot, {}, active=[]))
    assert [e.category_id for e in one.category_catalog.entries] == [
        "blocked",
        "parking",
    ]
    assert none.category_catalog == one.category_catalog
    assert [r.category_id for r in one.rules] == ["parking"]
    assert none.rules == none.n05_plan.steps == none.n04_plan.entries == []
    assert none.bundle_hash != one.bundle_hash


def test_cycle_created_by_cross_rule_merge_blocks_both_valid_local_dags():
    snapshot = release_sample()
    changed = {}
    for name in ("blocked", "parking"):
        rule = asset(snapshot, "rule-" + name)
        detect = rule.tool_plan_steps[0].model_dump()
        auxiliary = {**detect, "step_key": "measure", "input_binding": {"value": 3}}
        if name == "blocked":
            detect["depends_on_step_keys"] = ["measure"]
        else:
            auxiliary["depends_on_step_keys"] = ["detect"]
        changed[rule.rule_id] = revise(rule, tool_plan_steps=[detect, auxiliary])
    snapshot = select_rules(snapshot, changed)
    assert validate_declarative_snapshot(snapshot) == []
    result = compile_bundle(snapshot, engineering_manifest=engineering_locks())
    assert [i.code for i in result.errors] == ["TOOL_PLAN_CYCLE"]
    assert (
        compile_bundle(
            shuffled(snapshot), engineering_manifest=engineering_locks()
        ).model_dump_json()
        == result.model_dump_json()
    )


def damaged_rules():
    snapshot = release_sample()
    bad = asset(snapshot, "rule-blocked")
    orphan = asset(snapshot, "rule-parking")
    extra = orphan.tool_plan_steps[0].model_dump() | {"step_key": "unused"}
    return select_rules(
        snapshot,
        {
            bad.rule_id: revise(bad, ast_definition=definition(literal(3, INT))),
            orphan.rule_id: revise(
                orphan, tool_plan_steps=[*orphan.tool_plan_steps, extra]
            ),
        },
    )


def test_independent_static_and_plan_errors_are_all_returned():
    snapshot = damaged_rules()
    assert validate_declarative_snapshot(snapshot) == []
    result = compile_bundle(snapshot, engineering_manifest=engineering_locks())
    assert result.bundle is None
    assert [(e.stage, e.asset_id, e.code) for e in result.errors] == [
        ("ast", "rule-blocked", "root_type_not_boolean"),
        ("planning", "rule-parking", "orphan_tool_step"),
    ]


def test_reordered_invalid_template_keys_have_identical_compile_diagnostics():
    snapshot = release_sample().model_dump()
    step = wire_asset(snapshot, "rule-parking")["tool_plan_steps"][0]
    step["input_binding"] = {"tool_run_id": "run", "entry_id": "entry"}
    first = compile_bundle(snapshot, engineering_manifest=engineering_locks())
    step["input_binding"] = dict(reversed(list(step["input_binding"].items())))
    assert first.bundle is None
    assert any("'entry_id', 'tool_run_id'" in e.detail for e in first.errors)
    assert (
        first.model_dump_json()
        == compile_bundle(
            snapshot, engineering_manifest=engineering_locks()
        ).model_dump_json()
    )


def test_invalid_external_lock_is_reported_alongside_rule_errors():
    locks = engineering_locks()
    invalid = locks.model_copy(update={"adapter_refs": []})
    result = compile_bundle(damaged_rules(), engineering_manifest=invalid)
    assert result.bundle is None
    assert [
        (e.code, e.path)
        for e in result.errors
        if e.code == "invalid_engineering_manifest"
    ] == [("invalid_engineering_manifest", "engineering_manifest.adapter_refs")]
    assert {"orphan_tool_step", "root_type_not_boolean"} < {
        e.code for e in result.errors
    }


@pytest.mark.parametrize("as_model", [False, True], ids=["dictionary", "model"])
def test_manifest_mapping_rejects_empty_adapter_version(as_model):
    manifest = engineering_locks()
    bad_ref = manifest.adapter_refs[0].model_copy(update={"version": ""})
    fields = manifest.model_dump()
    fields["adapter_refs"] = [bad_ref if as_model else bad_ref.model_dump()]

    result = compile_bundle(release_sample(), engineering_manifest=fields)

    assert result.compile_status == "blocked" and result.bundle is None
    (issue,) = result.errors
    assert issue.code == "invalid_engineering_manifest"
    assert issue.path == "engineering_manifest.adapter_refs.[*].version"


@pytest.mark.parametrize(
    ("field", "value", "error_path"),
    [
        ("minimum_resolution", [0, 240], "minimum_resolution.[*]"),
        ("allowed_blur_range", [1], "allowed_blur_range"),
    ],
)
def test_manifest_mapping_revalidates_resealed_quality_policy_instance(
    field, value, error_path
):
    manifest = engineering_locks()
    policy = manifest.image_quality_policy
    body = policy.model_dump(exclude={"content_hash"})
    body[field] = value
    fields = manifest.model_dump()
    fields["image_quality_policy"] = policy.model_copy(
        update={field: value, "content_hash": digest(body)}
    )

    result = compile_bundle(release_sample(), engineering_manifest=fields)

    assert result.compile_status == "blocked" and result.bundle is None
    (issue,) = result.errors
    assert issue.code == "invalid_engineering_manifest"
    assert issue.path == f"engineering_manifest.image_quality_policy.{error_path}"


def test_missing_engineering_manifest_blocks_public_compilation():
    snapshot = release_sample()
    assert validate_declarative_snapshot(snapshot) == []
    result = compile_bundle(snapshot)
    assert result.compile_status == "blocked" and result.bundle is None
    assert [(e.stage, e.code, e.path) for e in result.errors] == [
        ("planning", "missing_engineering_manifest", "engineering_manifest")
    ]
    assert (
        compile_bundle(shuffled(snapshot), engineering_manifest=None).model_dump_json()
        == result.model_dump_json()
    )


def test_publication_view_bytes_are_canonical_across_declaration_orders():
    snapshot = release_sample(variant="aliased")
    first = validate_declarative_snapshot(snapshot, read_version=1).published_inputs
    second = validate_declarative_snapshot(
        shuffled(snapshot), read_version=1
    ).published_inputs
    wire = first.model_dump_json()
    assert second.model_dump_json() == wire
    assert '"scale":1e+20' in wire and '"zero":0.0' in wire
    assert type(first).model_validate_json(wire).model_dump_json() == wire


def test_different_local_step_keys_share_one_template_with_both_bindings():
    bundle = materialize(release_sample(variant="aliased"))
    (template,) = bundle.n05_plan.steps
    sources = [(s.rule_ref, s.step_key) for s in template.sources]
    bindings = [
        (r.rule_ref, b.step_key, b.template_step_id)
        for r in bundle.rules
        for b in r.tool_bindings
    ]
    assert [s for _, s in sources] == ["detect", "scan"]
    assert bindings == [(ref, key, template.template_step_id) for ref, key in sources]


@pytest.mark.parametrize(
    ("defect", "code"),
    [
        ("malformed", "invalid_declaration"),
        ("undeclared_step", "undeclared_producer"),
        ("missing_policy", "missing_reference"),
        ("tampered_lock", "reference_hash_mismatch"),
    ],
)
def test_invalid_declarations_never_issue_a_bundle(defect, code):
    data = release_sample().model_dump()
    if defect == "undeclared_step":
        wire_asset(data, "rule-blocked")["ast_definition"]["root"]["right"][
            "declaration"
        ]["fact_ref"]["step_key"] = "absent"
    elif defect == "missing_policy":
        data["assets"] = [
            a for a in data["assets"] if a["asset_type"] != "mapping_policy"
        ]
    elif defect == "tampered_lock":
        data["release"]["ranking_policy_ref"]["content_hash"] = "sha256:" + "0" * 64
    result = compile_bundle(
        "{" if defect == "malformed" else json.dumps(data),
        engineering_manifest=engineering_locks(),
    )
    assert result.bundle is None and code in {e.code for e in result.errors}
    assert all(e.stage == "declaration" for e in result.errors)


@pytest.mark.parametrize("invalid", [False, True], ids=["bundle", "diagnostics"])
def test_compiled_bytes_across_input_permutations_and_hash_seeds(invalid):
    snapshot = damaged_rules() if invalid else release_sample()
    expected = (
        compile_bundle(snapshot, engineering_manifest=engineering_locks())
        .model_dump_json()
        .encode()
    )
    assert (
        BundleCompileResult.model_validate_json(expected).model_dump_json().encode()
        == expected
    )
    assert (BundleCompileResult.model_validate_json(expected).bundle is None) == invalid
    script = (
        "import sys\nfrom jimu.compiler import compile_bundle\n"
        "from jimu.contracts import BundleEngineeringManifest\n"
        "locks=BundleEngineeringManifest.model_validate_json(sys.argv[1])\n"
        "result=compile_bundle(sys.stdin.buffer.read(), engineering_manifest=locks)\n"
        "sys.stdout.buffer.write(result.model_dump_json().encode())"
    )
    for seed in ("7", "53"):
        for wire in (snapshot.model_dump_json(), json.dumps(shuffled(snapshot))):
            actual = subprocess.check_output(
                [sys.executable, "-c", script, engineering_locks().model_dump_json()],
                input=wire.encode(),
                env={**os.environ, "PYTHONHASHSEED": seed},
            )
            assert actual == expected
