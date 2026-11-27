import json
from typing import get_args

import pytest
from pydantic import TypeAdapter

from jimu.compiler.operators import operator_spec
from jimu.compiler.rule_ast import compile_rule_ast
from jimu.contracts import ASTNode, BinaryOperator, RuleToolStep, UnaryOperator
from tests.ast_samples import (
    BOOL,
    INT,
    NUM,
    QUESTION,
    STR,
    TOOL,
    array,
    binary,
    compiled,
    context,
    definition,
    field,
    literal,
    observation,
    producer,
    round_trip,
    tool_fact,
    unary,
)

_NODE = TypeAdapter(ASTNode)


def compile_expr(expr, ctx=None, **options):
    return compile_rule_ast(definition(expr), ctx or context(), **options)


@pytest.mark.parametrize(
    ("expr", "error"),
    [
        (literal(1, INT), "root_type_not_boolean"),
        (binary("and", literal(1, INT), literal(True)), "type_mismatch"),
        (literal(1.0, INT), "type_mismatch"),
        (binary("eq", literal(1, INT), literal(1.0, NUM)), "type_mismatch"),
        (literal("no", {"kind": "enum", "values": ["yes"]}), "invalid_enum_value"),
        (
            binary(
                "eq",
                literal("a", {"kind": "enum", "values": ["a", "b"]}),
                literal("a", {"kind": "enum", "values": ["a", "c"]}),
            ),
            "type_mismatch",
        ),
        (binary("in", literal("v", STR), literal("vv", STR)), "type_mismatch"),
        (binary("contains", literal("v", STR), literal(1, INT)), "type_mismatch"),
        (
            binary("in", literal("v", STR), array([literal(True)], STR)),
            "array_element_type_mismatch",
        ),
        (unary("is_null", literal(True)), "type_mismatch"),
        (unary("is_not_applicable", literal(False)), "type_mismatch"),
        (observation("absent"), "field_not_found"),
        (observation(producer=TOOL), "fact_reference_not_found"),
        (
            observation(producer=QUESTION.model_copy(update={"content_hash": "wrong"})),
            "fact_version_mismatch",
        ),
        ({"node_type": "missing"}, "unknown_node_type"),
        (unary("xor", literal(True)), "unknown_operator"),
        ({"node_type": "array_literal", "items": []}, "array_element_type_missing"),
        ({"node_type": "binary", "operator": "or"}, "invalid_ast_schema"),
    ],
)
def test_compiler_blocks_invalid_rules_with_sorted_structured_errors(expr, error):
    result = compile_expr(expr)
    assert result.compile_status == "blocked" and result.compiled is None
    assert error in [e.code for e in result.errors]
    assert result == compile_rule_ast(json.dumps(definition(expr)), context())
    round_trip(result)


@pytest.mark.parametrize(
    ("expr", "path"),
    [
        (literal(True), ("root",)),
        (
            binary("and", literal(True), unary("not", literal(False))),
            ("root", "right", "operand"),
        ),
        (
            binary("in", literal("x", STR), array([literal("x", STR)])),
            ("root", "right", "items", 0),
        ),
    ],
    ids=["root", "logical_operand", "array_item"],
)
def test_mapping_revalidates_copied_ast_nodes(expr, path):
    raw = definition(expr)
    parent = raw
    for key in path[:-1]:
        parent = parent[key]
    key = path[-1]
    node = _NODE.validate_python(parent[key]).model_copy(update={"node_id": ""})
    parent[key] = node
    result = compile_rule_ast(raw, context())

    assert result.compile_status == "blocked" and result.compiled is None
    assert [(e.code, e.source_ast_path) for e in result.errors] == [
        ("invalid_ast_schema", node.source_path)
    ]
    parent[key] = node.model_dump(mode="python")
    assert result == compile_rule_ast(raw, context())


def test_mapping_revalidates_a_copied_leaf_inside_a_model_subtree():
    raw = definition(unary("not", unary("not", literal(True))))
    branch = _NODE.validate_python(raw["root"]["operand"])
    leaf = branch.operand.model_copy(update={"node_id": ""})
    raw["root"]["operand"] = branch.model_copy(update={"operand": leaf})
    result = compile_rule_ast(raw, context())

    assert result.compile_status == "blocked" and result.compiled is None
    assert [(e.code, e.source_ast_path) for e in result.errors] == [
        ("invalid_ast_schema", "$.root.operand.operand")
    ]


def test_mixed_ast_models_compile_to_the_same_bytes_as_dicts():
    raw = definition(binary("and", observation(), unary("not", literal(False))))
    ctx = context([field("flag")])
    expected = compile_rule_ast(raw, ctx)
    root = raw["root"]
    root["left"] = _NODE.validate_python(root["left"])
    root["right"] = _NODE.validate_python(root["right"])
    actual = compile_rule_ast(raw, ctx)

    assert actual.compile_status == "succeeded" and actual.compiled.bindings
    assert actual.model_dump_json().encode() == expected.model_dump_json().encode()
    round_trip(actual)


def test_registry_signatures_and_asymmetric_operators():
    operators = (*get_args(UnaryOperator), *get_args(BinaryOperator))
    assert len(operators) == 18
    assert {
        (s.left.allowed_kinds[0], s.right.allowed_kinds[0], s.output_kind)
        for s in operator_spec("divide").signatures
    } == {
        (a, b, "number") for a in ("integer", "number") for b in ("integer", "number")
    }
    for op in operators:
        round_trip(operator_spec(op))
    for expr in [
        binary("contains", array([literal("x", STR)]), literal("x", STR)),
        binary("in", literal("x", STR), array([])),
        binary("lt", literal(2.5, NUM), literal(3, INT)),
        unary("is_null", literal(None, INT)),
    ]:
        round_trip(compiled(expr))


def test_compiler_checks_depth_and_node_count_including_array_items():
    expr = literal(True)
    for _ in range(64):
        expr = unary("not", expr)
    assert compile_expr(expr).errors[0].code == "invalid_ast_schema"
    within = definition(unary("not", literal(True)))
    assert compile_rule_ast(within, context(), max_depth=2, max_nodes=2).compiled
    assert compile_rule_ast(within, context(), max_depth=1).errors
    expr = binary("in", literal("x", STR), array([literal("x", STR) for _ in range(4)]))
    assert compile_expr(expr, max_nodes=7).compiled
    assert compile_expr(expr, max_nodes=6).errors


def test_compiler_aggregates_repeated_fact_any_required_preserving_all_paths():
    expr = binary(
        "and",
        observation("z", False),
        binary("or", observation("a", False), observation("z")),
    )
    fields = [field("z"), field("a")]
    artifact = compiled(expr, fields, scope="OBJECT_GROUP")
    assert artifact == compiled(expr, list(reversed(fields)), scope="OBJECT_GROUP")
    deps = [b.dependency for b in artifact.bindings]
    assert [
        (d.field_key, d.required, d.source_ast_paths, d.target_scope) for d in deps
    ] == [
        ("a", False, ["$.root.right.left"], "OBJECT_GROUP"),
        ("z", True, ["$.root.left", "$.root.right.right"], "OBJECT_GROUP"),
    ]
    round_trip(artifact)


@pytest.mark.parametrize(
    ("step_key", "tool", "scope", "code"),
    [
        ("other", TOOL, "GLOBAL", "tool_step_not_found"),
        ("step", QUESTION, "GLOBAL", "tool_step_binding_mismatch"),
        ("step", TOOL, "TARGET", "tool_scope_mismatch"),
    ],
)
def test_tool_must_match_rule_local_step_scope_and_full_version(
    step_key, tool, scope, code
):
    ctx = context(
        tools=[producer(TOOL, [field("flag")])],
        steps=[RuleToolStep(step_key=step_key, tool_ref=tool, tool_scope=scope)],
    )
    assert code in [e.code for e in compile_expr(tool_fact(), ctx).errors]


def test_same_tool_in_distinct_steps_stays_distinct():
    steps = [
        RuleToolStep(step_key=k, tool_ref=TOOL, tool_scope="GLOBAL") for k in ("a", "b")
    ]
    expr = binary("and", tool_fact(step="b"), tool_fact(step="a", required=False))
    art = compiled(expr, tools=[producer(TOOL, [field("flag")])], steps=steps)
    assert [(b.dependency.step_key, b.dependency.required) for b in art.bindings] == [
        ("a", False),
        ("b", True),
    ]


def test_duplicate_catalog_identity_and_forged_source_paths_are_blocked():
    ctx = context([field("x"), field("x")])
    assert (
        compile_expr(observation("x"), ctx).errors[0].code
        == "duplicate_dependency_resolution_failed"
    )
    raw = definition(binary("and", observation(), observation()))
    raw["root"]["right"]["node_id"] = raw["root"]["left"]["node_id"]
    raw["root"]["right"]["declaration"]["source_ast_path"] = "$.root.left"
    errors = compile_rule_ast(raw, context([field("flag")])).errors
    assert [(e.source_ast_path, e.code) for e in errors] == [
        ("$.root.right", "invalid_ast_schema"),
        ("$.root.right", "required_declaration_invalid"),
    ]


@pytest.mark.parametrize(
    ("left", "right", "code"),
    [
        (
            {
                "kind": "geometry",
                "geometry_kind": "point",
                "coordinate_system": "world",
            },
            {
                "kind": "geometry",
                "geometry_kind": "point",
                "coordinate_system": "image_pixel",
            },
            "geometry_type_mismatch",
        ),
        (
            {
                "kind": "object",
                "fields": [{"field_key": "f", "required": True, "value_type": BOOL}],
            },
            {
                "kind": "object",
                "fields": [{"field_key": "f", "required": False, "value_type": BOOL}],
            },
            "type_mismatch",
        ),
        (
            {"kind": "array", "items": BOOL},
            {"kind": "array", "items": INT},
            "type_mismatch",
        ),
    ],
)
def test_recursive_canonical_compatibility(left, right, code):
    result = compile_expr(
        binary("eq", observation("a"), observation("b")),
        context([field("a", left), field("b", right)]),
    )
    assert result.errors[0].code == code


def test_author_paths_round_trip_and_duplicate_paths_are_blocked():
    raw = definition(binary("and", observation(), observation()))
    left, right = raw["root"]["left"], raw["root"]["right"]
    for name, node in [("author/guard", left), ("author/body", right)]:
        node["source_path"] = node["declaration"]["source_ast_path"] = name
    ctx = context([field("flag")])
    result = compile_rule_ast(raw, ctx)
    assert result.compiled.bindings[0].dependency.source_ast_paths == [
        "author/body",
        "author/guard",
    ]
    right["source_path"] = right["declaration"]["source_ast_path"] = left["source_path"]
    assert compile_rule_ast(raw, ctx).errors[0].code == "invalid_ast_schema"


def test_duplicate_json_field_is_a_structured_compile_error():
    raw = '{"schema_version":"1.0","root":null,"root":null}'
    (error,) = compile_rule_ast(raw, context()).errors
    assert (error.code, error.source_ast_path) == ("invalid_ast_schema", "$")


@pytest.mark.parametrize("sign", [-1, 1])
def test_oversized_integer_literal_is_blocked_on_python_and_wire_inputs(sign):
    template = definition(binary("gt", literal("integer-token", INT), literal(0, INT)))
    token = ("-" if sign < 0 else "") + "1" + "0" * 4299
    wire = json.dumps(template).replace('"integer-token"', token)
    template["root"]["left"]["value"] = sign * 10**4299
    for source in (template, wire):
        result = compile_rule_ast(source, context())
        assert result.compiled is None and result.compile_status == "blocked"
        assert [e.code for e in result.errors] == ["invalid_ast_schema"]
        round_trip(result)


def test_registry_introspection_cannot_change_a_locked_signature():
    view = operator_spec("and")
    view.signatures[0].left.allowed_kinds.append("integer")
    assert "integer" not in operator_spec("and").signatures[0].left.allowed_kinds
    assert (
        compile_expr(binary("and", literal(1, INT), literal(True))).compile_status
        == "blocked"
    )


@pytest.mark.parametrize(
    ("array_kind", "member_kind", "matches"),
    [
        (STR, STR, True),
        (STR, INT, False),
        (
            {"kind": "enum", "values": ["a", "b"]},
            {"kind": "enum", "values": ["b", "a"]},
            True,
        ),
        (
            {"kind": "enum", "values": ["a", "b"]},
            {"kind": "enum", "values": ["a", "c"]},
            False,
        ),
        ({"kind": "array", "items": STR}, {"kind": "array", "items": INT}, False),
    ],
)
def test_authoring_and_compilation_use_the_same_contains_matcher(
    array_kind, member_kind, matches
):
    from pydantic import TypeAdapter

    from jimu.compiler.operators import match_operator_signature
    from jimu.contracts import CanonicalType

    canonical = TypeAdapter(CanonicalType)
    left = {"kind": "array", "items": array_kind}
    matched = match_operator_signature(
        "contains",
        canonical.validate_python(left),
        canonical.validate_python(member_kind),
    )
    assert (matched.signature_id if matched else None) == (
        "array_member" if matches else None
    )
    result = compile_expr(
        binary("contains", observation("xs"), observation("x")),
        context([field("xs", left), field("x", member_kind)]),
    )
    assert (result.compiled is not None) == matches
    if not matches:
        assert [e.code for e in result.errors] == ["type_mismatch"]


@pytest.mark.parametrize(
    ("depth", "override", "valid"),
    [
        (64, {}, True),
        (65, {}, False),
        (65, {"max_depth": 66}, False),
        (64, {"max_depth": 63}, False),
    ],
)
@pytest.mark.parametrize("embedded", [False, True], ids=["dict", "model_subtree"])
def test_production_depth_limit_is_inclusive_and_tighten_only(
    depth, override, valid, embedded
):
    expr = literal(True)
    for _ in range(depth - 1):
        expr = unary("not", expr)
    raw = definition(expr)
    if embedded:
        raw["root"]["operand"] = _NODE.validate_python(raw["root"]["operand"])
    result = compile_rule_ast(raw, context(), **override)
    assert (result.compiled is not None) == valid
    if not valid:
        assert [e.code for e in result.errors] == ["invalid_ast_schema"]
        if not override:
            assert result.errors[0].message == "AST depth or node count limit exceeded"


@pytest.mark.parametrize(
    ("size", "override", "valid"),
    [
        (1024, {}, True),
        (1025, {}, False),
        (1025, {"max_nodes": 1026}, False),
        (1024, {"max_nodes": 1023}, False),
    ],
)
@pytest.mark.parametrize("embedded", [False, True], ids=["dict", "model_subtree"])
def test_production_node_limit_is_inclusive_and_tighten_only(
    size, override, valid, embedded
):
    expr = binary(
        "in", literal("a", STR), array([literal("a", STR) for _ in range(size - 3)])
    )
    raw = definition(expr)
    if embedded:
        raw["root"]["right"] = _NODE.validate_python(raw["root"]["right"])
    result = compile_rule_ast(raw, context(), **override)
    assert (result.compiled is not None) == valid
    if not valid:
        assert [e.code for e in result.errors] == ["invalid_ast_schema"]
        if not override:
            assert result.errors[0].message == "AST depth or node count limit exceeded"
