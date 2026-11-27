import copy
import json
from itertools import permutations

import pytest
from pydantic import TypeAdapter

from jimu.contracts import RuleASTDefinition
from jimu.control_plane import (
    DeclarativeSnapshot,
    PublicationReadV1,
    SnapshotIssue,
    asset_version_ref,
    validate_declarative_snapshot,
    verify_asset_ref,
)
from tests.ast_samples import INT, definition, literal
from tests.control_plane.samples import asset, revise, sample_snapshot, wire_asset


def codes(data):
    return {issue.code for issue in validate_declarative_snapshot(data)}


def test_v1_read_returns_the_validated_immutable_release_and_planning_inputs():
    snapshot = sample_snapshot()
    wire = snapshot.model_dump()
    result = validate_declarative_snapshot(wire, read_version=1)
    assert result.snapshot == snapshot and result.issues == []
    assert PublicationReadV1.model_validate_json(result.model_dump_json()) == result
    assert PublicationReadV1.model_json_schema()["properties"]["read_version"]
    inputs = result.published_inputs
    assert [r.category_id for r in inputs.rules] == ["parking"]
    assert {a.ref.asset_id for a in inputs.source_assets} == {
        a.asset_id for a in snapshot.assets
    }
    assert asset(result.snapshot, "rule-blocked").category_id == "blocked"
    assert type(inputs).model_validate_json(inputs.model_dump_json()) == inputs
    wire["assets"].clear()
    assert result.snapshot == snapshot
    with pytest.raises(TypeError, match="read-only"):
        result.snapshot.assets.clear()
    with pytest.raises(TypeError, match="read-only"):
        inputs.rules[0].tool_plan_steps[0].input_binding["levels"].clear()


def test_v1_invalid_read_returns_the_same_issues_and_no_snapshot():
    wire = sample_snapshot().model_dump()
    wire["release"]["ranking_policy_ref"]["content_hash"] = "sha256:" + "0" * 64
    for source in (wire, '{"assets":[],"assets":[]}'):
        result = validate_declarative_snapshot(source, read_version=1)
        assert result.snapshot is result.published_inputs is None
        assert result.issues and result.issues == validate_declarative_snapshot(source)
        assert PublicationReadV1.model_validate_json(result.model_dump_json()) == result


def test_explicit_empty_enum_domain_is_rejected_with_all_original_locks():
    data = sample_snapshot().model_dump()
    fields = wire_asset(data, "condition")["output_fields"]
    state = next(f for f in fields if f["field_key"] == "state")
    assert state["data_type"]["values"] == ["parked", "moving"]
    state["enum_values"] = []
    issues = validate_declarative_snapshot(json.dumps(data))
    assert any(
        i.code == "invalid_declaration"
        and i.asset_id == "condition"
        and "[state]" in i.path
        and "enum_values" in i.detail
        for i in issues
    )


def test_omitted_enum_domain_round_trips_with_all_original_locks():
    original = sample_snapshot()
    data = original.model_dump()
    fields = wire_asset(data, "condition")["output_fields"]
    state = next(f for f in fields if f["field_key"] == "state")
    del state["enum_values"]
    raw = json.dumps(data)
    assert validate_declarative_snapshot(raw) == []
    assert DeclarativeSnapshot.model_validate_json(raw).model_dump_json() == (
        original.model_dump_json()
    )


@pytest.mark.parametrize(
    ("parents", "cycles"),
    [
        ({"bicycle": "vehicle", "vehicle": None}, []),
        ({"bicycle": "vehicle", "vehicle": "vehicle"}, ["vehicle -> vehicle"]),
        (
            {"bicycle": "vehicle", "vehicle": "bicycle"},
            ["bicycle -> vehicle -> bicycle"],
        ),
        (
            {"tail": "c", "c": "b", "a": "c", "b": "a", "z": "z", "root": None},
            ["a -> c -> b -> a", "z -> z"],
        ),
    ],
    ids=["hierarchy", "self", "two_subjects", "disjoint_cycles_with_tail"],
)
def test_fully_sealed_release_reports_each_subject_parent_cycle(parents, cycles):
    data = sample_snapshot(subject_parents=parents).model_dump()
    expected = [
        SnapshotIssue(
            code="subject_parent_cycle",
            asset_type="subject",
            asset_id=cycle.split(" -> ")[0],
            version="1.0",
            path="parent_subject_id",
            detail=cycle,
        )
        for cycle in cycles
    ]
    assert validate_declarative_snapshot(json.dumps(data)) == expected
    data["assets"].reverse()
    data["release"]["subject_refs"].reverse()
    assert validate_declarative_snapshot(json.dumps(data)) == expected


@pytest.mark.parametrize("select_other_version", [False, True])
def test_subject_cycle_requires_a_uniquely_selected_parent_chain(select_other_version):
    snapshot = sample_snapshot()
    other = revise(asset(snapshot, "vehicle"), version="2", parent_subject_id="vehicle")
    release = snapshot.release
    if select_other_version:
        release = revise(release, subject_refs=[*release.subject_refs, other.asset_ref])
    data = DeclarativeSnapshot(release=release, assets=[*snapshot.assets, other])
    issues = validate_declarative_snapshot(data.model_dump_json())
    assert any(i.code == "subject_version_conflict" for i in issues)
    assert all(i.code != "subject_parent_cycle" for i in issues)


def test_duplicate_output_fields_report_all_keys_with_identical_diagnostic_bytes():
    data = sample_snapshot().model_dump()
    question = wire_asset(data, "condition")
    fields = {f["field_key"]: f for f in question["output_fields"]}
    keys = ("visible", "state", "visible", "state")
    question["output_fields"] = [fields[k] for k in keys]
    expected = validate_declarative_snapshot(json.dumps(data))
    assert [
        (i.path, i.detail) for i in expected if i.code == "invalid_declaration"
    ] == [
        (
            f"assets.[condition].question.output_fields.{key}",
            f"Value error, duplicate question field: {key}",
        )
        for key in ("state", "visible")
    ]
    assert any(i.code == "missing_reference" for i in expected)
    adapter = TypeAdapter(list[SnapshotIssue])
    expected_bytes = adapter.dump_json(expected)
    for order in sorted(set(permutations(keys))):
        question["output_fields"] = [fields[k] for k in order]
        actual = validate_declarative_snapshot(json.dumps(data))
        assert actual == expected
        assert adapter.dump_json(actual) == expected_bytes


def test_tool_scope_and_output_duplicates_are_reported_independently():
    data = sample_snapshot().model_dump()
    tool = wire_asset(data, "detection")
    flag = tool["output_schema"][0]
    tool["supported_scopes"] = ["OBJECT", "GLOBAL"] * 2
    tool["output_schema"] = [flag, {**flag, "fact_key": "count"}] * 2
    issues = validate_declarative_snapshot(data)
    assert [i.path for i in issues if i.code == "invalid_declaration"] == [
        f"assets.[detection].tool.{path}"
        for path in (
            "output_schema.count",
            "output_schema.flag",
            "supported_scopes.GLOBAL",
            "supported_scopes.OBJECT",
        )
    ]
    tool["supported_scopes"].reverse()
    tool["output_schema"].reverse()
    assert validate_declarative_snapshot(data) == issues


@pytest.mark.parametrize(
    ("data_type", "field", "path"),
    [
        ({"kind": "enum", "values": ["X", "Y"] * 2}, "values", "enum.values"),
        (
            {
                "kind": "object",
                "fields": [
                    {
                        "field_key": k,
                        "value_type": {"kind": "boolean"},
                        "required": True,
                    }
                    for k in ("X", "Y", "X", "Y")
                ],
            },
            "fields",
            "object.fields",
        ),
    ],
)
def test_d03_object_shorthand_collects_all_nested_duplicate_keys(
    data_type, field, path
):
    data = sample_snapshot().model_dump()
    outer = wire_asset(data, "condition")["output_fields"][0]
    outer["data_type"] = "object"
    outer["nested_fields"] = [
        {
            "field_key": key,
            "name": key,
            "required": True,
            "data_type": copy.deepcopy(data_type),
        }
        for key in ("first", "second")
    ]
    issues = validate_declarative_snapshot(data)
    assert [i.path for i in issues if i.code == "invalid_declaration"] == [
        f"assets.[condition].question.output_fields.[visible].nested_fields.[{field_key}]"
        f".data_type.{path}.{value}"
        for field_key in ("first", "second")
        for value in ("X", "Y")
    ]
    outer["nested_fields"].reverse()
    for child in outer["nested_fields"]:
        child["data_type"][field].reverse()
    assert validate_declarative_snapshot(data) == issues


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
