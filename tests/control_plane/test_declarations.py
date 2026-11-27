import json

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from jimu import control_plane
from jimu.compiler.rule_ast import compile_rule_ast
from jimu.contracts import (
    ComparatorPolicyLock,
    FactFieldSchema,
    N06RankingPolicy,
    NonViolationMappingPolicy,
    ProducerSchema,
    RuleCompileContext,
    RuleToolStep,
    StrictModel,
)
from jimu.contracts.verify_schemas import M2_1_REQUIRED_SCHEMAS
from jimu.control_plane import (
    AuthoringAsset,
    CategoryDeclaration,
    asset_version_ref,
    canonical_json,
    compute_content_hash,
    validate_declarative_snapshot,
    verify_asset_ref,
)
from tests.control_plane.samples import asset, revise, sample_snapshot, wire_asset


def test_public_declarations_are_strict_round_trippable_and_exportable():
    snapshot = sample_snapshot()
    for name in control_plane.__all__:
        obj = getattr(control_plane, name)
        if isinstance(obj, type) and issubclass(obj, BaseModel):
            assert issubclass(obj, StrictModel)
            schema = obj.model_json_schema()
            body = schema.get("$defs", {}).get(obj.__name__, schema)
            assert body["additionalProperties"] is False
    assert (
        len(TypeAdapter(AuthoringAsset).json_schema()["discriminator"]["mapping"]) == 8
    )
    for model in [snapshot, snapshot.release, *snapshot.assets]:
        assert type(model).model_validate_json(model.model_dump_json()) == model
        with pytest.raises(ValidationError, match="extra_forbidden"):
            type(model).model_validate(model.model_dump() | {"entry_id": "runtime"})
    rule = asset(snapshot, "rule-parking")
    assert isinstance(rule, CategoryDeclaration) and rule.category_id == "parking"
    assert not M2_1_REQUIRED_SCHEMAS
    assert validate_declarative_snapshot(snapshot) == []
    assert validate_declarative_snapshot(snapshot.model_dump_json()) == []


@pytest.mark.parametrize(
    ("asset_id", "field", "value"),
    [
        ("rule-parking", "target_kinds", ["IMAGE"]),
        ("rule-parking", "target_kinds", ["GLOBAL"]),
        ("rule-parking", "tool_fact_dependencies", []),
        ("detection", "supported_scopes", ["IMAGE"]),
        ("condition", "target_scope", "GLOBAL"),
        (
            "condition",
            "structured_prompt",
            {"sections": [{"target_instance_id": "one"}]},
        ),
        (
            "vehicle",
            "metadata",
            {"ref": {"asset_id": "x", "version": "1", "content_hash": "x"}},
        ),
        ("vehicle", "compiled_bundle", {}),
        ("ranking", "comparison_status", "AGREE_TOP1"),
        ("mapping", "lifecycle_status", "latest"),
    ],
)
def test_rejects_foreign_state_and_invalid_scope(asset_id, field, value):
    row = asset(sample_snapshot(), asset_id)
    with pytest.raises(ValidationError):
        type(row).model_validate(row.model_dump() | {field: value})


@pytest.mark.parametrize(
    ("identifier", "field"),
    [
        ("ranking", "top_k"),
        ("ranking", "min_candidate_score"),
        ("ranking", "tie_break_rule"),
        ("mapping", "mode"),
        ("mapping", "margin"),
        ("mapping", "empty_ranking_non_violation_threshold"),
    ],
)
def test_policy_parameters_are_required(identifier, field):
    row = asset(sample_snapshot(), identifier)
    with pytest.raises(ValidationError, match="Field required"):
        type(row).model_validate(row.model_dump(exclude={field}))


def test_asset_version_refs_feed_existing_policy_and_compiler_contracts():
    s = sample_snapshot()
    ranking, mapping = asset(s, "ranking"), asset(s, "mapping")
    lock = ComparatorPolicyLock(
        ranking_policy_ref=asset_version_ref(ranking),
        mapping_policy_ref=asset_version_ref(mapping),
    )
    assert (
        N06RankingPolicy.model_validate(
            ranking.model_dump(include=set(N06RankingPolicy.model_fields))
        ).asset_ref
        == lock.ranking_policy_ref
    )
    assert (
        NonViolationMappingPolicy.model_validate(
            mapping.model_dump(include=set(NonViolationMappingPolicy.model_fields))
        ).asset_ref
        == lock.mapping_policy_ref
    )
    rule, q, t = (asset(s, i) for i in ("rule-parking", "condition", "detection"))
    inputs = RuleCompileContext(
        rule_ref=asset_version_ref(rule),
        target_scope="BOTH",
        questions=[
            ProducerSchema(
                producer_ref=asset_version_ref(q),
                fields=[
                    FactFieldSchema(
                        field_key=f.field_key,
                        value_type=f.data_type,
                        nullable=f.nullable,
                    )
                    for f in q.output_fields
                ],
            )
        ],
        tools=[
            ProducerSchema(
                producer_ref=asset_version_ref(t),
                fields=[
                    FactFieldSchema(
                        field_key=f.fact_key,
                        value_type=f.data_type,
                        nullable=f.nullable,
                    )
                    for f in t.output_schema
                ],
            )
        ],
        tool_plan_steps=[
            RuleToolStep(
                step_key=v.step_key, tool_ref=v.tool_ref, tool_scope=v.tool_scope
            )
            for v in rule.tool_plan_steps
        ],
    )
    result = compile_rule_ast(rule.ast_definition, inputs)
    assert (
        result.compiled is not None
        and result.compiled.rule_ref == asset_version_ref(rule)
    )
    assert result.compiled.ast == rule.ast_definition


def test_published_values_own_their_nested_templates_and_ast_fields():
    snapshot = sample_snapshot()
    with pytest.raises(TypeError):
        snapshot.assets.pop()
    with pytest.raises(TypeError):
        snapshot.release.active_category_ids.append("extra")
    rule = asset(snapshot, "rule-parking")
    with pytest.raises(TypeError):
        rule.tool_plan_steps[0].input_binding["levels"][1] = 2
    q = asset(snapshot, "condition")
    with pytest.raises(TypeError):
        q.output_fields[1].data_type.values.reverse()
    source = q.structured_prompt.copy()
    copy = revise(q, structured_prompt=source)
    source["sections"] = []
    assert copy.structured_prompt == q.structured_prompt
    with pytest.raises(ValidationError):
        q.version = "2"
    assert verify_asset_ref(q, asset_version_ref(q))


@pytest.mark.parametrize(
    "key", ["entry_id", "tool_run_id", "template_step_id", "required_fact_keys"]
)
def test_rule_step_rejects_physical_and_compiled_fields(key):
    data = sample_snapshot().model_dump()
    step = wire_asset(data, "rule-parking")["tool_plan_steps"][0]
    step[key] = "injected"
    issues = validate_declarative_snapshot(data)
    assert any(i.code == "invalid_declaration" and key in i.path for i in issues)


def test_numeric_bounds_apply_to_parameters_and_policy():
    import math

    rule = asset(sample_snapshot(), "rule-parking")
    for number in (math.nan, math.inf, -math.inf, 10**4299):
        with pytest.raises(ValidationError):
            revise(rule, candidate_definition={"nested": [number]})
    payload = {"n": -(10**4299 - 1), "nested": [0.1, -0.0]}
    valid = revise(rule, candidate_definition=payload)
    restored = type(rule).model_validate_json(valid.model_dump_json())
    assert canonical_json(valid) == canonical_json(restored)
    assert compute_content_hash(valid) == valid.content_hash
    data = json.loads(canonical_json(valid))
    assert data["candidate_definition"]["n"] == payload["n"]
    for number in (math.nan, math.inf, True):
        with pytest.raises(ValidationError):
            revise(asset(sample_snapshot(), "ranking"), min_candidate_score=number)


def test_d03_nested_fields_and_enum_details_round_trip_without_losing_semantics():
    from jimu.control_plane import OutputFieldDefinition

    raw = {
        "field_key": "condition",
        "name": "Condition",
        "required": True,
        "data_type": "object",
        "nested_fields": [
            {
                "field_key": "state",
                "name": "State",
                "description": "Visible state",
                "required": False,
                "data_type": "enum",
                "enum_values": ["moving", "parked"],
                "nullable": True,
                "unknown_allowed": False,
            }
        ],
    }
    field = OutputFieldDefinition.model_validate(raw)
    assert OutputFieldDefinition.model_validate_json(field.model_dump_json()) == field
    child = field.nested_fields[0]
    assert child.nullable and not child.unknown_allowed
    assert field.data_type.fields[0].value_type == child.data_type
    assert (
        child.description == "Visible state"
        and child.enum_values == child.data_type.values
    )
    q = asset(sample_snapshot(), "condition")
    assert (
        revise(q, output_fields=[raw]).content_hash
        == revise(q, output_fields=[field]).content_hash
    )
    data = field.model_dump()
    data["nested_fields"][0]["required"] = True
    with pytest.raises(ValidationError, match="canonical object schema"):
        OutputFieldDefinition.model_validate(data)
    data = child.model_dump() | {"enum_values": ["old"]}
    with pytest.raises(ValidationError, match="canonical enum domain"):
        OutputFieldDefinition.model_validate(data)


@pytest.mark.parametrize("bound", ["minimum", "maximum"])
@pytest.mark.parametrize("sign", [-1, 1])
def test_numeric_field_bounds_require_lossless_promotion(bound, sign):
    from jimu.control_plane import ToolOutputDefinition

    raw = {"fact_key": "x", "description": "x"}
    for integer in (sign * 2**53, sign * (2**53 + 2)):
        field = ToolOutputDefinition.model_validate(
            raw | {"data_type": {"kind": "number", bound: integer}}
        )
        assert getattr(field.data_type, bound) == integer
        assert (
            ToolOutputDefinition.model_validate_json(field.model_dump_json()) == field
        )
    with pytest.raises(ValidationError, match="lossless"):
        ToolOutputDefinition.model_validate(
            raw | {"data_type": {"kind": "number", bound: sign * (2**53 + 1)}}
        )


def test_existing_revision_requires_explicit_publication_state_on_the_wire():
    data = sample_snapshot().model_dump()
    wire_asset(data, "condition").pop("lifecycle_status")
    issues = validate_declarative_snapshot(data)
    assert any(
        i.code == "invalid_declaration"
        and i.asset_id == "condition"
        and i.path.endswith("lifecycle_status")
        for i in issues
    )


def test_unvalidated_nested_model_copies_cannot_mint_a_policy_lock_or_enter_release():
    s = sample_snapshot()
    rank = asset(s, "ranking")
    broken = rank.model_copy(update={"top_k": True})
    assert not verify_asset_ref(broken, asset_version_ref(rank))
    with pytest.raises(ValidationError):
        asset_version_ref(broken)
    with pytest.raises(ValidationError):
        _ = broken.asset_ref
    raw = {
        "release": s.release,
        "assets": [broken if a == rank else a for a in s.assets],
    }
    assert any(
        i.code == "invalid_declaration" and i.asset_id == "ranking"
        for i in validate_declarative_snapshot(raw)
    )
