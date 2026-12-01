import json
from typing import get_args

import pytest
from pydantic import TypeAdapter, ValidationError

from jimu import contracts
from jimu.contracts import (
    ASTNode,
    BinaryOperator,
    CanonicalType,
    CompiledRuleAST,
    FinalFactSnapshot,
    ObjectType,
    RuleASTDefinition,
    ToolFactRef,
    TruthValueModel,
    UnaryOperator,
)
from jimu.contracts.verify_schemas import (
    M1_2_REQUIRED_SCHEMAS,
    M1_3_REQUIRED_SCHEMAS,
    M2_2_REQUIRED_SCHEMAS,
    M3_1_REQUIRED_SCHEMAS,
    M3_2_REQUIRED_SCHEMAS,
    N04_COORDINATE_REQUIRED_SCHEMAS,
    export_schemas,
)
from tests.ast_samples import (
    BOOL,
    INT,
    NUM,
    STR,
    array,
    binary,
    definition,
    fact,
    literal,
    observation,
    round_trip,
    snapshot,
    tool_binding,
    tool_record,
    unary,
)
from tests.samples import case_bytes


def test_recursive_ast_and_canonical_discriminators_round_trip():
    ast = RuleASTDefinition.model_validate(
        definition(
            unary("not", binary("in", observation(), array([literal("one", STR)])))
        )
    )
    round_trip(ast)
    assert ast == RuleASTDefinition.model_validate_json(ast.model_dump_json())
    for cls, tag, field in [(ASTNode, "node_type", 5), (CanonicalType, "kind", 8)]:
        schema = TypeAdapter(cls).json_schema()
        assert schema["discriminator"]["propertyName"] == tag
        assert len(schema["discriminator"]["mapping"]) == field
    fields = [
        {
            "field_key": "x",
            "required": True,
            "value_type": {
                "kind": "array",
                "items": {
                    "kind": "object",
                    "fields": [
                        {"field_key": "b", "value_type": BOOL, "required": False}
                    ],
                },
            },
        }
    ]
    obj = ObjectType.model_validate({"kind": "object", "fields": fields})
    round_trip(obj)
    assert CompiledRuleAST.model_json_schema()["properties"]["ast"]


def test_m13_required_inventory_public_and_independent():
    inventory = export_schemas()
    assert not M1_2_REQUIRED_SCHEMAS & M1_3_REQUIRED_SCHEMAS
    assert (
        M1_2_REQUIRED_SCHEMAS
        | M1_3_REQUIRED_SCHEMAS
        | M2_2_REQUIRED_SCHEMAS
        | M3_1_REQUIRED_SCHEMAS
        | M3_2_REQUIRED_SCHEMAS
        | N04_COORDINATE_REQUIRED_SCHEMAS
        == inventory.keys()
    )
    names = {s.rsplit(".", 1)[1] for s in M1_3_REQUIRED_SCHEMAS}
    assert {
        "ASTNode",
        "RuleASTDefinition",
        "OperatorSpec",
        "TruthValue",
        "RuleTrace",
        "RuleToolEntryBinding",
        "TargetASTExecution",
        "RuleCompileResult",
        "CompiledRuleAST",
        "CanonicalTypeDefinition",
    } <= names
    assert names <= set(contracts.__all__)
    assert len(get_args(UnaryOperator)) == 4 and len(get_args(BinaryOperator)) == 14


@pytest.mark.parametrize(
    "expr",
    [
        {"node_type": "script"},
        unary("any", literal(True)),
        binary("all", literal(1, INT), literal(2, INT)),
        {"node_type": "unary", "operator": "not"},
        {"node_type": "array_literal", "items": []},
        literal(True, {"kind": "decimal"}),
    ],
)
def test_ast_schema_rejects_unknown_tags_operators_and_empty_operands(expr):
    with pytest.raises(ValidationError):
        RuleASTDefinition.model_validate(definition(expr))


def test_global_fact_rejects_runtime_identity_in_authoring():
    with pytest.raises(ValidationError) as exc:
        ToolFactRef.model_validate_json(case_bytes("05_invalid", suite="wp_a1"))
    assert exc.value.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.parametrize("value", ["TRUE", "NULL", None, 1, False])
def test_truth_domain_is_exact(value):
    with pytest.raises(ValidationError):
        TruthValueModel.model_validate({"value": value})


@pytest.mark.parametrize(
    "kind",
    [
        {"kind": "enum", "values": []},
        {"kind": "enum", "values": ["a", "a"]},
        {"kind": "geometry", "geometry_kind": "bbox", "coordinate_system": "unknown"},
        {"kind": "array", "items": NUM, "min_items": 3, "max_items": 2},
        {
            "kind": "object",
            "fields": [{"field_key": "a", "required": True, "value_type": INT}] * 2,
        },
    ],
)
def test_canonical_definitions_reject_ambiguous_or_invalid_fields(kind):
    with pytest.raises(ValidationError):
        TypeAdapter(CanonicalType).validate_python(kind)


def test_final_snapshot_rejects_duplicate_mixed_attempt_and_foreign_identity():
    valid = snapshot(fact(value=True), tool_record(), bindings=[tool_binding()])
    round_trip(valid)
    data = json.loads(valid.model_dump_json())
    for update in [
        {"facts": data["facts"] * 2},
        {"n04_final_attempt_id": "stale"},
        {"n05_execution_id": "another-run"},
        {"image_execution_id": "other"},
        {"target_instance_id": "other"},
    ]:
        with pytest.raises(ValidationError):
            FinalFactSnapshot.model_validate(data | update)


@pytest.mark.parametrize(
    ("defect", "error"),
    [
        ("duplicate_step", "duplicate rule tool step"),
        ("conflicting_template", "conflicting plan locks"),
        ("unplanned_entry", "planned entry"),
        ("stale_run", "final run"),
        ("failed_with_facts", "cannot supply a fact"),
    ],
)
def test_tool_facts_require_unambiguous_plans_and_final_runs(defect, error):
    record = tool_record()
    binding = tool_binding()
    final = snapshot(record, bindings=[binding]).model_dump()
    outcome = {
        "image_execution_id": final["image_execution_id"],
        "n05_execution_id": final["n05_execution_id"],
        "entry_id": binding.entry_id,
        "tool_ref": binding.tool_ref.model_dump(),
        "target_instance_id": binding.target_instance_id,
        "tool_run_id": record.tool_run_id,
        "status": "succeeded",
    }
    final["tool_outcomes"] = [outcome]
    if defect == "duplicate_step":
        final["tool_bindings"].append(binding.model_dump() | {"entry_id": "other"})
    elif defect == "conflicting_template":
        final["tool_bindings"].append(
            binding.model_dump() | {"step_key": "alias", "template_step_id": "other"}
        )
    elif defect == "unplanned_entry":
        final["facts"][0]["entry_id"] = "unplanned"
    elif defect == "stale_run":
        final["facts"][0]["tool_run_id"] = "old-run"
    else:
        outcome["status"] = "failed"
    with pytest.raises(ValidationError, match=error):
        FinalFactSnapshot.model_validate(final)


def test_recursive_trace_rejects_reordered_nodes_and_forged_judgment():
    from jimu.contracts import RuleEvaluationResult
    from jimu.runtime.ast_engine import evaluate_rule
    from tests.ast_samples import EVALUATION, compiled

    result = evaluate_rule(
        compiled(unary("not", literal(False))), EVALUATION, snapshot()
    )
    data = result.model_dump()
    data["judgment"]["status"] = "NON_TRIGGERED"
    with pytest.raises(ValidationError, match="root truth"):
        RuleEvaluationResult.model_validate(data)
    data = result.model_dump()
    data["trace"]["nodes"].reverse()
    with pytest.raises(ValidationError, match="follow their operands"):
        RuleEvaluationResult.model_validate(data)


@pytest.mark.parametrize(
    ("key", "wrong"), [("arity", True), ("arity", 1.0), ("deterministic", 1)]
)
def test_operator_literal_fields_reject_implicit_numeric_boolean_conversion(key, wrong):
    from jimu.contracts import OperatorSpec

    spec = {
        "operator_id": "not",
        "arity": 1,
        "signatures": [
            {
                "signature_id": "boolean",
                "left": {"allowed_kinds": ["boolean"], "relation": "independent"},
                "output_kind": "boolean",
            }
        ],
        "accepts_unknown": True,
        "accepts_null": True,
        "accepts_not_applicable": True,
        "deterministic": True,
    }
    with pytest.raises(ValidationError):
        OperatorSpec.model_validate(spec | {key: wrong})
