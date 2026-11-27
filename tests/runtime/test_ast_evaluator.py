import pytest

from jimu.contracts import RuleToolStep
from jimu.runtime.ast_engine import evaluate_rule
from tests.ast_samples import (
    EVALUATION,
    INT,
    NUM,
    QUESTION,
    STR,
    TARGET,
    TOOL,
    array,
    binary,
    compiled,
    fact,
    field,
    literal,
    observation,
    producer,
    round_trip,
    snapshot,
    tool_binding,
    tool_fact,
    tool_record,
    unary,
)


def run(expr, fields=(), rows=()):
    result = evaluate_rule(compiled(expr, fields), EVALUATION, snapshot(*rows))
    round_trip(result)
    return result


def logical_input(key, truth):
    return fact(
        key,
        "UNKNOWN" if truth == "unknown" else "KNOWN",
        None if truth == "unknown" else truth == "true",
    )


@pytest.mark.parametrize(
    ("a", "negated"), [("true", "false"), ("false", "true"), ("unknown", "unknown")]
)
def test_kleene_not(a, negated):
    res = run(unary("not", observation()), [field("flag")], [logical_input("flag", a)])
    assert res.trace.nodes[-1].truth.value == negated


@pytest.mark.parametrize(
    ("a", "b", "conjunction", "disjunction"),
    [
        ("true", "true", "true", "true"),
        ("true", "false", "false", "true"),
        ("true", "unknown", "unknown", "true"),
        ("false", "true", "false", "true"),
        ("false", "false", "false", "false"),
        ("false", "unknown", "false", "unknown"),
        ("unknown", "true", "unknown", "true"),
        ("unknown", "false", "false", "unknown"),
        ("unknown", "unknown", "unknown", "unknown"),
    ],
)
def test_full_kleene_truth_tables_and_trace_order(a, b, conjunction, disjunction):
    rows = [logical_input("z", a), logical_input("a", b)]
    for op, expected in [("and", conjunction), ("or", disjunction)]:
        artifact = compiled(
            binary(op, observation("z"), observation("a")), [field("a"), field("z")]
        )
        result = evaluate_rule(artifact, EVALUATION, snapshot(*rows))
        round_trip(result)
        assert (
            result.model_dump_json()
            == evaluate_rule(
                artifact, EVALUATION, snapshot(*reversed(rows))
            ).model_dump_json()
        )
        assert [n.source_ast_path for n in result.trace.nodes] == [
            "$.root.left",
            "$.root.right",
            "$.root",
        ]
        assert result.trace.nodes[-1].truth.value == expected
        assert [f.evidence.dependency_id for f in result.trace.facts] == [
            "question:a",
            "question:z",
        ]
        assert (
            result.evidence.status == "COMPLETE" and result.judgment.error_code is None
        )


@pytest.mark.parametrize(
    ("status", "val", "is_null", "not_null", "not_applicable"),
    [
        ("KNOWN", False, "false", "true", "false"),
        ("KNOWN", None, "true", "false", "false"),
        ("NULL", None, "true", "false", "false"),
        ("UNKNOWN", None, "unknown", "unknown", "unknown"),
        ("NOT_APPLICABLE", None, "unknown", "unknown", "true"),
        ("MISSING", None, "unknown", "unknown", "unknown"),
        ("ERROR", None, "unknown", "unknown", "unknown"),
        ("UNAVAILABLE", None, "unknown", "unknown", "unknown"),
    ],
)
def test_explicit_state_predicates(status, val, is_null, not_null, not_applicable):
    for op, expected in [
        ("is_null", is_null),
        ("is_not_null", not_null),
        ("is_not_applicable", not_applicable),
    ]:
        result = run(
            unary(op, observation(required=False)),
            [field("flag", nullable=True)],
            [fact(status=status, value=val)],
        )
        assert result.trace.nodes[-1].truth.value == expected
        assert result.evidence.status == (
            "PARTIAL" if status in ("MISSING", "ERROR", "UNAVAILABLE") else "COMPLETE"
        )


@pytest.mark.parametrize(
    ("status", "val", "normalized"),
    [
        ("MISSING", None, "MISSING"),
        ("ERROR", None, "ERROR"),
        ("UNAVAILABLE", None, "UNAVAILABLE"),
        ("KNOWN", "false", "ERROR"),
        ("KNOWN", None, "ERROR"),
        ("NULL", None, "ERROR"),
    ],
)
def test_required_failure_precedes_absorption_and_preserves_provenance(
    status, val, normalized
):
    expr = binary("and", literal(False), observation())
    result = run(expr, [field("flag")], [fact(status=status, value=val)])
    assert (
        result.judgment.status == "FAILED"
        and result.judgment.error_code == "REQUIRED_FACT_UNAVAILABLE"
    )
    assert result.evidence.status == "UNAVAILABLE" and result.trace.nodes == []
    assert result.trace.facts[0].evidence.fact_status == normalized
    assert result.judgment.unavailable_fact_refs == ["field/flag"]
    assert result.judgment.consumed_fact_refs == []


def test_missing_row_has_resolved_identity_and_optional_absorption_is_valid():
    fields = [field("flag")]
    result = run(binary("and", literal(False), observation(required=False)), fields)
    assert (
        result.evidence.status == "PARTIAL"
        and result.judgment.status == "NON_TRIGGERED"
    )
    row = result.trace.facts[0]
    assert row.record is None and row.evidence.fact_status == "MISSING"
    assert row.fact_ref.question_ref == QUESTION
    assert result.judgment.unavailable_fact_refs[0].startswith("fact/sha256:")


@pytest.mark.parametrize(
    ("op", "a", "at", "b", "bt", "result", "kind"),
    [
        ("add", 2, INT, 3, INT, 5, int),
        ("subtract", 2.5, NUM, 1, INT, 1.5, float),
        ("multiply", 2, INT, 1.5, NUM, 3.0, float),
        ("divide", 10, INT, 2, INT, 5.0, float),
        ("divide", 1, INT, 2.0, NUM, 0.5, float),
        ("divide", 1.0, NUM, 2, INT, 0.5, float),
    ],
)
def test_arithmetic_promotion(op, a, at, b, bt, result, kind):
    expr = binary(
        "gte",
        binary(op, literal(a, at), literal(b, bt)),
        literal(result, INT if kind is int else NUM),
    )
    res = run(expr)
    node = res.trace.nodes[2]
    assert (
        node.value == result
        and type(node.value) is kind
        and res.judgment.status == "TRIGGERED"
    )


@pytest.mark.parametrize(
    ("status", "value", "expected", "error"),
    [
        ("KNOWN", 0, "FAILED", "ARITHMETIC_DIVISION_BY_ZERO"),
        ("UNKNOWN", None, "UNCERTAIN", None),
        ("MISSING", None, "FAILED", "REQUIRED_FACT_UNAVAILABLE"),
    ],
)
def test_arithmetic_error_vs_unknown_vs_required_failure(
    status, value, expected, error
):
    expr = binary(
        "gt", binary("divide", literal(1, INT), observation("den")), literal(0, INT)
    )
    res = run(expr, [field("den", INT)], [fact("den", status, value)])
    assert (res.judgment.status, res.judgment.error_code) == (expected, error)
    if value == 0:
        failure = res.trace.nodes[-1]
        assert failure.source_ast_path == "$.root.left" and failure.error_code == error
        assert [r.field_key for r in failure.input_fact_refs] == ["den"]
    elif status == "MISSING":
        assert not res.trace.nodes


def test_division_by_known_zero_even_with_unknown_numerator_and_finite_arithmetic():
    expr = binary(
        "lt", binary("divide", observation(), literal(0, INT)), literal(1, INT)
    )
    assert (
        run(expr, [field("flag", INT)], [fact(status="UNKNOWN")]).judgment.error_code
        == "ARITHMETIC_DIVISION_BY_ZERO"
    )
    expr = binary(
        "lt",
        binary("multiply", literal(1e308, NUM), literal(1e308, NUM)),
        literal(1, INT),
    )
    assert run(expr).judgment.error_code == "ARITHMETIC_NON_FINITE"


@pytest.mark.parametrize(
    ("op", "a", "b", "status"),
    [
        ("eq", 1, 1, "TRIGGERED"),
        ("ne", 1, 1, "NON_TRIGGERED"),
        ("lt", 0, 1, "TRIGGERED"),
        ("lte", 1, 1, "TRIGGERED"),
        ("gt", 0, 1, "NON_TRIGGERED"),
        ("gte", 1, 1, "TRIGGERED"),
    ],
)
def test_comparisons(op, a, b, status):
    assert run(binary(op, literal(a, INT), literal(b, INT))).judgment.status == status


def test_membership_empty_typed_arrays_and_null_predicate():
    for expr, expected in [
        (binary("in", literal("x", STR), array([])), "NON_TRIGGERED"),
        (
            binary("contains", array([literal("x", STR)]), literal("x", STR)),
            "TRIGGERED",
        ),
        (binary("contains", literal("parked", STR), literal("ark", STR)), "TRIGGERED"),
        (binary("eq", literal(None, INT), literal(1, INT)), "UNCERTAIN"),
    ]:
        assert run(expr).judgment.status == expected


@pytest.mark.parametrize("scope", ["TARGET", "GLOBAL"])
def test_tool_failures_and_valid_empty_results(scope):
    step = RuleToolStep(step_key="step", tool_ref=TOOL, tool_scope=scope)
    artifact = compiled(
        tool_fact(scope=scope), tools=[producer(TOOL, [field("flag")])], steps=[step]
    )
    for status, val, judgment in [
        ("KNOWN", True, "TRIGGERED"),
        ("UNKNOWN", None, "UNCERTAIN"),
        ("UNAVAILABLE", None, "FAILED"),
    ]:
        res = evaluate_rule(
            artifact,
            EVALUATION,
            snapshot(
                tool_record(status, val, scope=scope),
                n04=None,
                bindings=[tool_binding(target=TARGET if scope == "TARGET" else None)],
            ),
        )
        assert res.judgment.status == judgment
        row = res.trace.facts[0]
        assert row.fact_ref.target_instance_id == (
            TARGET if scope == "TARGET" else None
        )
        assert (
            row.fact_ref.tool_ref == TOOL
            and row.evidence.dependency_id == "tool:step:flag"
        )
        round_trip(res)


def test_producer_hash_mismatch_rejected_before_logical_evaluation():
    other = QUESTION.model_copy(update={"content_hash": "wrong"})
    with pytest.raises(ValueError, match="locked producer"):
        run(observation(), [field("flag")], [fact(value=True, question=other)])


@pytest.mark.parametrize(
    ("kind", "good", "bad"),
    [
        (
            {
                "kind": "geometry",
                "geometry_kind": "point",
                "coordinate_system": "normalized_0_1",
            },
            [0.25, 0.75],
            [0.25, 2.0],
        ),
        ({"kind": "array", "items": INT, "min_items": 1}, [1, 2], [True, 2]),
        (
            {
                "kind": "object",
                "fields": [{"field_key": "a", "required": True, "value_type": INT}],
            },
            {"a": 1},
            {"a": 1, "extra": 2},
        ),
        (
            {"kind": "enum", "values": ["not_applicable", "other"]},
            "not_applicable",
            "bad",
        ),
    ],
)
def test_nested_known_values_validated_against_locked_canonical_field(kind, good, bad):
    expr = binary("eq", observation(), observation())
    assert (
        run(expr, [field("flag", kind)], [fact(value=good)]).judgment.status
        == "TRIGGERED"
    )
    result = run(expr, [field("flag", kind)], [fact(value=bad)])
    assert result.evidence.error_dependency_refs[0].dependency_id == "question:flag"
    assert result.judgment.status == "FAILED"


@pytest.mark.parametrize(
    ("status", "proof", "availability", "judgment"),
    [
        ("succeeded_no_fact", None, "UNKNOWN", "UNCERTAIN"),
        ("failed", None, "UNAVAILABLE", "FAILED"),
        ("plan_error", None, "ERROR", "FAILED"),
        ("skipped_precondition_unmet", None, "UNAVAILABLE", "FAILED"),
        ("skipped_precondition_unmet", "proof/1", "NOT_APPLICABLE", "TRIGGERED"),
        ("succeeded", None, "MISSING", "FAILED"),
    ],
)
def test_final_n05_outcome_without_emitted_fact(status, proof, availability, judgment):
    from jimu.contracts import FinalFactSnapshot, FinalToolOutcome
    from tests.ast_samples import IMAGE

    step = RuleToolStep(step_key="step", tool_ref=TOOL, tool_scope="GLOBAL")
    artifact = compiled(
        unary("is_not_applicable", tool_fact()),
        tools=[producer(TOOL, [field("flag")])],
        steps=[step],
    )
    outcome = FinalToolOutcome(
        image_execution_id=IMAGE,
        n05_execution_id="end",
        tool_ref=TOOL,
        step_key="step",
        target_instance_id=None,
        entry_id="entry",
        tool_run_id="run",
        status=status,
        not_applicable_proof_ref=proof,
        precondition_result="not_satisfied" if proof else None,
    )
    final = FinalFactSnapshot(
        image_execution_id=IMAGE,
        target_instance_id=TARGET,
        n04_final_attempt_id=None,
        n05_execution_id="end",
        facts=[],
        tool_outcomes=[outcome],
        tool_bindings=[tool_binding()],
    )
    res = evaluate_rule(artifact, EVALUATION, final)
    row = res.trace.facts[0]
    assert row.tool_outcome == outcome and row.record is None
    assert (row.evidence.fact_status, res.judgment.status) == (availability, judgment)
    round_trip(res)


def test_nested_object_key_order_preserves_trace_bytes_and_content_reference():
    obj = {
        "kind": "object",
        "fields": [
            {"field_key": k, "required": True, "value_type": INT} for k in ("a", "b")
        ],
    }
    expr = binary("eq", observation(), observation())
    fields = [field("flag", obj)]
    first = run(expr, fields, [fact(value={"a": 1, "b": 2})])
    reverse = run(expr, fields, [fact(value={"b": 2, "a": 1})])
    assert first.model_dump_json() == reverse.model_dump_json()


@pytest.mark.parametrize("required", [True, False])
@pytest.mark.parametrize(
    "box",
    [
        [0.8, 0.8, 0.2, 0.2],
        [0.4, 0.4, 0.4, 0.4],
        [0.2, 0.7, 0.5, 0.2],
        [0.2, 0.1, 0.2, 0.9],
        [True, 0, 1, 1],
        [0, 0, 1.01, 1],
    ],
)
def test_invalid_xyxy_is_a_required_or_optional_evidence_error(box, required):
    kind = {
        "kind": "geometry",
        "geometry_kind": "bbox",
        "coordinate_system": "normalized_0_1",
    }
    expr = binary("eq", observation(required=required), observation(required=required))
    result = run(expr, [field("flag", kind)], [fact(value=box)])
    assert result.evidence.status == ("UNAVAILABLE" if required else "PARTIAL")
    assert result.judgment.status == ("FAILED" if required else "UNCERTAIN")
    assert result.evidence.error_dependency_refs[0].fact_status == "ERROR"
    good = run(expr, [field("flag", kind)], [fact(value=[0, 0.2, 1, 0.8])])
    assert (good.evidence.status, good.judgment.status) == ("COMPLETE", "TRIGGERED")


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize(
    ("delta", "exact"), [(-1, True), (0, True), (1, False), (2, True)]
)
def test_integer_promotion_near_binary64_boundary(sign, delta, exact):
    base = sign * 2**53
    n = sign * (2**53 + delta)
    comparison = "gt" if sign == 1 else "lt"
    expr = binary(
        comparison,
        binary("add", observation("n"), literal(0.0, NUM)),
        literal(base, INT),
    )
    res = run(expr, [field("n", INT)], [fact("n", value=n)])
    if exact:
        assert res.judgment.status == ("TRIGGERED" if delta > 0 else "NON_TRIGGERED")
        assert res.trace.nodes[2].value == n and type(res.trace.nodes[2].value) is float
    else:
        assert (res.judgment.status, res.judgment.error_code) == (
            "FAILED",
            "ARITHMETIC_UNSAFE_PROMOTION",
        )
        node = res.trace.nodes[-1]
        assert (
            node.source_ast_path == "$.root.left"
            and node.input_fact_refs[0].field_key == "n"
        )
        # Native int/float ordering compares these values exactly.
        direct = run(
            binary(comparison, observation("n"), literal(float(base), NUM)),
            [field("n", INT)],
            [fact("n", value=n)],
        )
        assert direct.judgment.status == "TRIGGERED"


@pytest.mark.parametrize("op", ["add", "subtract", "multiply", "divide"])
@pytest.mark.parametrize("integer_left", [True, False])
def test_lossy_numeric_input_fails_before_arithmetic(op, integer_left):
    operands = [literal(2**53 + 1, INT), literal(1.0, NUM)]
    if not integer_left:
        operands.reverse()
    res = run(binary("gt", binary(op, *operands), literal(0, INT)))
    assert res.judgment.error_code == "ARITHMETIC_UNSAFE_PROMOTION"


@pytest.mark.parametrize("sign", [1, -1])
def test_audit_integer_wire_boundary(sign):
    last = sign * (10**4299 - 1)
    res = run(
        binary(
            "eq", binary("add", literal(last, INT), literal(0, INT)), literal(last, INT)
        )
    )
    assert res.judgment.status == "TRIGGERED"
    over = run(
        binary(
            "gt", binary("add", literal(last, INT), literal(sign, INT)), literal(0, INT)
        )
    )
    assert over.judgment.error_code == "ARITHMETIC_INTEGER_OUT_OF_RANGE"
