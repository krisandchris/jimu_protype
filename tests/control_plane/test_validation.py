import copy
import json

import pytest

from jimu.contracts import RuleASTDefinition
from jimu.control_plane import (
    DeclarativeSnapshot,
    SnapshotIssue,
    asset_version_ref,
    validate_declarative_snapshot,
    verify_asset_ref,
)
from tests.ast_samples import INT, definition, literal
from tests.control_plane.samples import asset, revise, sample_snapshot, wire_asset


def codes(data):
    return {issue.code for issue in validate_declarative_snapshot(data)}


@pytest.mark.parametrize(
    ("kind", "field"),
    [
        ("rule", "rule_ref"),
        ("tool", "tool_refs"),
        ("question", "question_refs"),
        ("subject", "subject_refs"),
        ("ranking_policy", "ranking_policy_ref"),
        ("mapping_policy", "mapping_policy_ref"),
        ("shared_component", "component_refs"),
    ],
)
def test_all_reference_kinds_require_an_exact_selected_body(kind, field):
    data = sample_snapshot().model_dump()
    data["assets"] = [a for a in data["assets"] if a["asset_type"] != kind]
    missing = [
        i for i in validate_declarative_snapshot(data) if i.code == "missing_reference"
    ]
    assert any(
        i.asset_type == "scenario" and field in i.path and i.reference for i in missing
    )
    if kind == "tool":
        assert any(
            i.asset_type == "rule" and i.path.startswith("ast_definition")
            for i in missing
        )
    if kind == "shared_component":
        assert any(i.asset_type == "prompt_master" for i in missing)


@pytest.mark.parametrize(
    ("identifier", "field", "replacement"),
    [
        ("condition", "observation_definition", "new prompt meaning"),
        ("detection", "implementation_version", "other binary"),
        ("ranking", "min_candidate_score", 0.66),
        ("mapping", "margin", 0.45),
        ("rule-parking", "candidate_definition", {"semantic": "new"}),
    ],
)
def test_tampered_bodies_fail_own_hash_and_external_reference(
    identifier, field, replacement
):
    data = sample_snapshot().model_dump()
    row = wire_asset(data, identifier)
    row[field] = replacement
    issues = validate_declarative_snapshot(data)
    assert any(
        i.code == "content_hash_mismatch" and i.asset_id == identifier for i in issues
    )
    assert any(
        i.code == "reference_hash_mismatch" and i.reference.asset_id == identifier
        for i in issues
    )


@pytest.mark.parametrize(
    ("identifier", "status"),
    [
        ("rule-parking", "draft"),
        ("vehicle", "archived"),
        ("condition", "deprecated"),
        ("ranking", "approved"),
        ("mapping", "review"),
        ("detection", "candidate"),
        ("street", "archived"),
    ],
)
def test_only_published_bodies_and_release_are_admitted(identifier, status):
    data = sample_snapshot().model_dump()
    row = data["release"] if identifier == "street" else wire_asset(data, identifier)
    row["lifecycle_status"] = status
    issues = validate_declarative_snapshot(data)
    assert [(i.code, i.asset_id, i.detail) for i in issues] == [
        ("lifecycle_not_published", identifier, status)
    ]


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("two_rules", "category_not_unique"),
        ("shared_rule", "rule_not_unique"),
        ("unbound_rule", "orphan_rule"),
        ("stale_category", "category_rule_mismatch"),
        ("unknown_active", "unknown_active_category"),
        ("duplicate_active", "duplicate_reference"),
    ],
)
def test_release_and_rule_must_agree_bidirectionally(failure, expected):
    data = sample_snapshot().model_dump()
    release = data["release"]
    first, second = release["categories"]
    if failure == "two_rules":
        second["category_id"] = first["category_id"]
        wire_asset(data, "rule-blocked")["category_id"] = first["category_id"]
    elif failure == "shared_rule":
        second["rule_ref"] = first["rule_ref"]
    elif failure == "unbound_rule":
        release["categories"].pop()
    elif failure == "stale_category":
        first["category_id"] = "unregistered"
    elif failure == "unknown_active":
        release["active_category_ids"].append("unregistered")
    else:
        release["active_category_ids"] *= 2
    assert expected in codes(data)


@pytest.mark.parametrize(
    ("id_", "code"),
    [
        ("vehicle", "subject_version_conflict"),
        ("condition", "question_version_conflict"),
        ("detection", "tool_version_conflict"),
        ("rule-parking", "asset_version_conflict"),
    ],
)
def test_conflicts_cover_bodies_and_references(id_, code):
    s = sample_snapshot()
    row = asset(s, id_)
    data = s.model_dump()
    data["assets"].append(revise(row, version="2").model_dump())
    assert code in codes(data)
    data["assets"][-1] = row.model_dump()
    assert "duplicate_asset" in codes(data)
    data["assets"][-1] = revise(
        row,
        **{
            "subject": {"subject_type": "other"},
            "question": {"observation_definition": "other"},
            "tool": {"implementation_version": "other"},
            "rule": {"candidate_definition": {}},
        }[row.asset_type],
    ).model_dump()
    assert {"conflicting_asset_content", "ambiguous_reference"} <= codes(data)


def test_ids_do_not_resolve_across_namespaces_or_against_unselected_assets():
    data = sample_snapshot().model_dump()
    release = data["release"]
    release["ranking_policy_ref"] = release["mapping_policy_ref"]
    release["question_refs"].clear()
    issues = validate_declarative_snapshot(data)
    assert any(
        i.code == "missing_reference" and i.path == "ranking_policy_ref" for i in issues
    )
    assert any(
        i.code == "unselected_asset" and i.asset_id == "condition" for i in issues
    )
    assert any(
        i.code == "unselected_reference" and i.asset_type == "rule" for i in issues
    )


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        ("question", "scope_mismatch"),
        ("step_ref", "invalid_step_dependency"),
        ("duplicate_step", "duplicate_reference"),
        ("ast_hash", "reference_hash_mismatch"),
        ("ast_step", "undeclared_producer"),
        ("parent", "missing_reference"),
    ],
)
def test_declaration_scopes_local_steps_and_written_producer_locks(failure, code):
    data = sample_snapshot().model_dump()
    rule = wire_asset(data, "rule-parking")
    if failure == "question":
        rule["target_kinds"] = ["OBJECT"]
    elif failure == "step_ref":
        rule["tool_plan_steps"][1]["depends_on_step_keys"] = ["other_rule_step"]
    elif failure == "duplicate_step":
        rule["tool_plan_steps"].append(rule["tool_plan_steps"][0])
    elif failure == "ast_hash":
        ref = rule["ast_definition"]["root"]["left"]["left"]["declaration"]["fact_ref"]
        ref["question_ref"]["content_hash"] = "sha256:" + "0" * 64
    elif failure == "ast_step":
        ref = rule["ast_definition"]["root"]["left"]["right"]["declaration"]["fact_ref"]
        ref["step_key"] = "undeclared"
    else:
        wire_asset(data, "bicycle")["parent_subject_id"] = "absent"
    assert code in codes(data)


@pytest.mark.parametrize("excluded", ["GLOBAL", "OBJECT_GROUP"])
def test_locked_tool_capability_must_cover_rule_step_scope(excluded):
    scopes = [s for s in ("GLOBAL", "OBJECT", "OBJECT_GROUP") if s != excluded]
    issues = validate_declarative_snapshot(sample_snapshot(tool_scopes=scopes))
    assert {i.code for i in issues} == {"scope_mismatch"}
    assert all(
        i.detail == excluded and i.reference.asset_id == "detection" for i in issues
    )


def test_integrity_leaves_operator_type_inference_for_compilation():
    s = sample_snapshot()
    original = asset(s, "rule-parking")
    invalid_root = RuleASTDefinition.model_validate(definition(literal(1, INT)))
    rule = revise(original, ast_definition=invalid_root)
    selection = [c.model_dump() for c in s.release.categories]
    selection[0]["rule_ref"] = asset_version_ref(rule)
    release = revise(s.release, categories=selection)
    declared = DeclarativeSnapshot(
        release=release,
        assets=[rule if a.asset_id == rule.asset_id else a for a in s.assets],
    )
    assert validate_declarative_snapshot(declared) == []
    from jimu.compiler.rule_ast import compile_rule_ast
    from tests.ast_samples import context

    result = compile_rule_ast(rule.ast_definition, context())
    assert "root_type_not_boolean" in [e.code for e in result.errors]


def test_multiple_failures_are_stable_when_all_declaration_sets_are_permuted():
    data = sample_snapshot().model_dump()
    wire_asset(data, "rule-parking")["tool_plan_steps"][1]["depends_on_step_keys"] = [
        "absent",
        "unknown",
    ]
    wire_asset(data, "condition")["lifecycle_status"] = "archived"
    wire_asset(data, "bicycle")["subject_type"] = "other"
    data["release"]["active_category_ids"] = ["MISSING", "also-missing"]
    data["assets"] = [a for a in data["assets"] if a["asset_type"] != "mapping_policy"]
    issues = validate_declarative_snapshot(data)
    assert {
        "content_hash_mismatch",
        "reference_hash_mismatch",
        "invalid_step_dependency",
        "unknown_active_category",
        "lifecycle_not_published",
        "missing_reference",
    } <= {i.code for i in issues}
    permuted = copy.deepcopy(data)
    permuted["assets"].reverse()
    for key in ("subject_refs", "categories", "active_category_ids"):
        permuted["release"][key].reverse()
    rule = wire_asset(permuted, "rule-parking")
    rule["tool_plan_steps"][1]["depends_on_step_keys"].reverse()
    rule["tool_plan_steps"].reverse()
    assert [i.model_dump_json() for i in issues] == [
        i.model_dump_json() for i in validate_declarative_snapshot(json.dumps(permuted))
    ]
    assert all(
        SnapshotIssue.model_validate_json(i.model_dump_json()) == i for i in issues
    )


def test_invalid_bodies_report_structural_and_independent_release_errors():
    data = sample_snapshot().model_dump()
    wire_asset(data, "ranking").pop("top_k")
    wire_asset(data, "detection")["lifecycle_status"] = "draft"
    assert {
        "invalid_declaration",
        "missing_reference",
        "lifecycle_not_published",
    } <= codes(data)
    data["assets"].reverse()
    assert any(
        i.asset_id == "ranking" and i.path.endswith("top_k")
        for i in validate_declarative_snapshot(data)
    )
    for bad in ("{", '{"assets":[],"assets":[]}'):
        assert codes(bad) == {"invalid_declaration"}


def test_fully_rehashed_release_still_rejects_two_rules_for_one_category():
    s = sample_snapshot()
    other = asset(s, "rule-blocked")
    conflicting = revise(other, category_id="parking")
    picks = [
        s.release.categories[0].model_dump(),
        {"category_id": "parking", "rule_ref": asset_version_ref(conflicting)},
    ]
    release = revise(s.release, categories=picks)
    bad = DeclarativeSnapshot(
        release=release,
        assets=[conflicting if a.asset_id == other.asset_id else a for a in s.assets],
    )
    assert {i.code for i in validate_declarative_snapshot(bad)} == {
        "category_not_unique"
    }
    assert not verify_asset_ref(release, asset_version_ref(s.release))


def test_malformed_release_keeps_independent_asset_diagnostics():
    data = sample_snapshot().model_dump()
    del data["release"]["mapping_policy_ref"]
    wire_asset(data, "condition")["lifecycle_status"] = "archived"
    wire_asset(data, "detection")["implementation_version"] = "new"
    assert {
        "invalid_declaration",
        "lifecycle_not_published",
        "content_hash_mismatch",
        "reference_hash_mismatch",
    } <= codes(data)


def test_each_malformed_local_step_has_its_own_order_independent_diagnostic():
    data = sample_snapshot().model_dump()
    steps = wire_asset(data, "rule-parking")["tool_plan_steps"]
    for step in steps:
        step["tool_scope"] = "IMAGE"
    first = validate_declarative_snapshot(data)
    errors = [i for i in first if i.code == "invalid_declaration"]
    assert len(errors) == 2 and all(i.asset_type == "rule" for i in errors)
    assert all(
        any(f"[{key}]" in i.path for i in errors) for key in ("detect", "measure")
    )
    steps.reverse()
    assert validate_declarative_snapshot(data) == first
