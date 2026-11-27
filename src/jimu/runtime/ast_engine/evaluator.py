"""WP-A1 Kleene evaluation after category-level required-fact preflight."""

import hashlib
import json
import math
import operator
from dataclasses import dataclass

from pydantic import JsonValue
from pydantic_core import to_json

from jimu.contracts import (
    ResolvedFactRef,
    RuleJudgment,
    RuleJudgmentStatus,
    RuleTargetEvaluation,
    StrictModel,
)
from jimu.contracts.wp_a1_ast import (
    ArrayLiteralNode,
    ASTNode,
    BinaryOperator,
    CompiledRuleAST,
    FactReferenceNode,
    LiteralNode,
    ObservationFactRef,
    UnaryExpressionNode,
    UnaryOperator,
)
from jimu.contracts.wp_a1_trace import (
    TRUTH_JUDGMENTS,
    ASTNodeTrace,
    FinalFactSnapshot,
    RuleEvaluationResult,
    RuleTrace,
    RuleTraceFact,
    TruthValue,
    TruthValueModel,
)
from jimu.contracts.wp_a1_types import AUDIT_INTEGER_LIMIT, BooleanType
from jimu.contracts.wp_a3_evidence import FactAvailability
from jimu.runtime.evidence import assess_category_evidence

from .facts import BoundFact, resolve_facts


def _canonical_json(value: JsonValue) -> bytes:
    """Keep the existing sorted UTF-8 encoding independent of Python's int/str limit."""
    if isinstance(value, list):
        return b"[" + b",".join(_canonical_json(item) for item in value) + b"]"
    if isinstance(value, dict):
        return (
            b"{"
            + b",".join(
                _canonical_json(key) + b":" + _canonical_json(value[key])
                for key in sorted(value)
            )
            + b"}"
        )
    if type(value) is int:
        return to_json(value)
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode()


def content_ref(kind: str, *records: StrictModel) -> str:
    canonical = _canonical_json([record.model_dump(mode="json") for record in records])
    return f"{kind}/sha256:{hashlib.sha256(canonical).hexdigest()}"


@dataclass(frozen=True)
class _Value:
    state: FactAvailability
    value: JsonValue
    boolean: bool = False

    @property
    def truth(self) -> TruthValue:
        if self.state != "KNOWN":
            return "unknown"
        if type(self.value) is not bool:
            raise ValueError("expected a compiled Boolean expression")
        return "true" if self.value else "false"


def _boolean(value: bool | None) -> _Value:
    return _Value("UNKNOWN" if value is None else "KNOWN", value, True)


def _unary(op: UnaryOperator, operand: _Value) -> _Value:
    state = operand.state
    if op == "not":
        return _boolean(
            None if operand.truth == "unknown" else operand.truth == "false"
        )
    if state == "UNKNOWN":
        return _boolean(None)
    if op == "is_not_applicable":
        return _boolean(state == "NOT_APPLICABLE")
    if state == "NOT_APPLICABLE":
        return _boolean(None)
    return _boolean((state == "NULL") == (op == "is_null"))


class _ArithmeticFailure(ArithmeticError):
    pass


_ORDERED = {
    "gt": operator.gt,
    "gte": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
}
_ARITHMETIC = {
    "add": operator.add,
    "subtract": operator.sub,
    "multiply": operator.mul,
    "divide": operator.truediv,
}


def _exact_number(value: int | float) -> float:
    if isinstance(value, float):
        return value
    try:
        number = float(value)
    except OverflowError as exc:
        raise _ArithmeticFailure("ARITHMETIC_UNSAFE_PROMOTION") from exc
    if int(number) != value:
        raise _ArithmeticFailure("ARITHMETIC_UNSAFE_PROMOTION")
    return number


def _binary(op: BinaryOperator, left: _Value, right: _Value) -> _Value:
    if op in ("and", "or"):
        a, b = left.truth, right.truth
        dominant = "false" if op == "and" else "true"
        if dominant in (a, b):
            return _boolean(op == "or")
        return _boolean(None if "unknown" in (a, b) else op == "and")
    a_value, b_value = left.value, right.value
    if op == "divide" and right.state == "KNOWN" and b_value == 0:
        raise _ArithmeticFailure("ARITHMETIC_DIVISION_BY_ZERO")
    if left.state != "KNOWN" or right.state != "KNOWN":
        return _Value("UNKNOWN", None, op not in _ARITHMETIC)
    if op in ("eq", "ne"):
        return _boolean((a_value == b_value) == (op == "eq"))
    if op in ("contains", "in"):
        container, member = (
            (a_value, b_value) if op == "contains" else (b_value, a_value)
        )
        if isinstance(container, list):
            return _boolean(member in container)
        if isinstance(container, str) and isinstance(member, str):
            return _boolean(member in container)
        raise ValueError("invalid compiled membership operands")
    if not isinstance(a_value, (float, int)) or not isinstance(b_value, (float, int)):
        raise ValueError("invalid compiled numeric operands")
    if op in _ORDERED:
        return _boolean(_ORDERED[op](a_value, b_value))
    if op == "divide" or isinstance(a_value, float) or isinstance(b_value, float):
        a_value, b_value = _exact_number(a_value), _exact_number(b_value)
    try:
        number = _ARITHMETIC[op](a_value, b_value)
    except OverflowError as exc:
        raise _ArithmeticFailure("ARITHMETIC_NON_FINITE") from exc
    if isinstance(number, float) and not math.isfinite(number):
        raise _ArithmeticFailure("ARITHMETIC_NON_FINITE")
    if type(number) is int and abs(number) >= AUDIT_INTEGER_LIMIT:
        raise _ArithmeticFailure("ARITHMETIC_INTEGER_OUT_OF_RANGE")
    return _Value("KNOWN", number)


def _fact_value(node: FactReferenceNode, fact: BoundFact) -> _Value:
    trace = fact.trace
    ref, locked = node.declaration.fact_ref, trace.fact_ref
    if isinstance(ref, ObservationFactRef):
        matches = (ref.question_ref, ref.field_key) == (
            locked.question_ref,
            locked.field_key,
        )
    else:
        matches = (ref.tool_ref, ref.step_key, ref.fact_key, ref.binding.scope) == (
            locked.tool_ref,
            locked.step_key,
            locked.fact_key,
            locked.scope,
        )
    if not matches or (
        node.declaration.required and not fact.binding.dependency.required
    ):
        raise ValueError("compiled binding disagrees with AST fact declaration")
    state = trace.evidence.fact_status
    if state in ("MISSING", "ERROR", "UNAVAILABLE"):
        state = "UNKNOWN"
    value = trace.record.value if trace.record and state == "KNOWN" else None
    return _Value(state, value, isinstance(fact.binding.value_type, BooleanType))


class _Evaluation:
    def __init__(self, facts: list[BoundFact]):
        self.nodes: list[ASTNodeTrace] = []
        self.by_path: dict[str, BoundFact] = {}
        for fact in facts:
            for path in fact.binding.dependency.source_ast_paths:
                if path in self.by_path:
                    raise ValueError("duplicate compiled dependency path")
                self.by_path[path] = fact

    def visit(self, node: ASTNode) -> tuple[_Value, list[ResolvedFactRef]]:
        children: list[ASTNode] = []
        op: UnaryOperator | BinaryOperator | None = None
        refs: list[ResolvedFactRef] = []
        if isinstance(node, LiteralNode):
            value = _Value(
                "NULL" if node.value is None else "KNOWN",
                node.value,
                isinstance(node.value_type, BooleanType),
            )
        elif isinstance(node, FactReferenceNode):
            fact = self.by_path.get(node.source_path)
            if fact is None:
                raise ValueError("AST references an unbound fact")
            refs = [fact.trace.fact_ref]
            value = _fact_value(node, fact)
        elif isinstance(node, ArrayLiteralNode):
            children = list(node.items)
            value = _Value("KNOWN", [self.visit(child)[0].value for child in children])
        elif isinstance(node, UnaryExpressionNode):
            op, children = node.operator, [node.operand]
            operand, refs = self.visit(node.operand)
            value = _unary(node.operator, operand)
        else:
            op, children = node.operator, [node.left, node.right]
            left, left_refs = self.visit(node.left)
            right, right_refs = self.visit(node.right)
            unique = {ref.model_dump_json(): ref for ref in [*left_refs, *right_refs]}
            refs = [unique[key] for key in sorted(unique)]
            try:
                value = _binary(node.operator, left, right)
            except _ArithmeticFailure as exc:
                self.nodes.append(
                    ASTNodeTrace(
                        node_id=node.node_id,
                        source_ast_path=node.source_path,
                        input_node_ids=[c.node_id for c in children],
                        operator=op,
                        input_fact_refs=refs,
                        state="FAILED",
                        value=None,
                        truth=None,
                        error_code=str(exc),
                    )
                )
                raise
        self.nodes.append(
            ASTNodeTrace(
                node_id=node.node_id,
                source_ast_path=node.source_path,
                operator=op,
                input_node_ids=[c.node_id for c in children],
                input_fact_refs=refs,
                state=value.state,
                value=value.value,
                truth=TruthValueModel(value=value.truth) if value.boolean else None,
                error_code=None,
            )
        )
        return value, refs


def _audit_ref(fact: RuleTraceFact) -> str:
    if fact.record is not None:
        return fact.record.fact_id
    if fact.tool_binding is not None:
        return content_ref("fact", fact.tool_binding, fact.fact_ref)
    return content_ref("fact", fact.fact_ref)


def evaluate_rule(
    compiled: CompiledRuleAST,
    evaluation: RuleTargetEvaluation,
    snapshot: FinalFactSnapshot,
) -> RuleEvaluationResult:
    """Resolve all declared dependencies once for A3 and A1; return the A4 judgment."""
    facts = resolve_facts(compiled, evaluation, snapshot)
    evidence = assess_category_evidence(
        image_execution_id=snapshot.image_execution_id,
        target_instance_id=evaluation.target_instance_id,
        category_id=evaluation.category_id,
        rule_ref=evaluation.rule_ref,
        dependencies=[f.trace.evidence for f in facts],
        n04_final_attempt_id=snapshot.n04_final_attempt_id,
        n05_execution_id=snapshot.n05_execution_id,
    )
    engine = _Evaluation(facts)
    status: RuleJudgmentStatus = "FAILED"
    error: str | None = None
    if evidence.status == "UNAVAILABLE":
        error = "REQUIRED_FACT_UNAVAILABLE"
    else:
        try:
            result, _ = engine.visit(compiled.ast.root)
            status = TRUTH_JUDGMENTS[result.truth]
        except _ArithmeticFailure as exc:
            error = str(exc)
    trace = RuleTrace(
        ast_schema_version=compiled.ast.schema_version,
        operator_registry_version=compiled.operator_registry_version,
        evaluation=evaluation,
        facts=[f.trace for f in facts],
        nodes=engine.nodes,
    )
    used = {ref.model_dump_json() for n in trace.nodes for ref in n.input_fact_refs}
    consumed, unavailable = [], []
    for fact in trace.facts:
        if fact.evidence.fact_status in ("MISSING", "ERROR", "UNAVAILABLE"):
            unavailable.append(_audit_ref(fact))
        elif fact.fact_ref.model_dump_json() in used:
            consumed.append(_audit_ref(fact))
    judgment = RuleJudgment(
        rule_ref=evaluation.rule_ref,
        category_id=evaluation.category_id,
        target_instance_id=evaluation.target_instance_id,
        image_execution_id=snapshot.image_execution_id,
        status=status,
        consumed_fact_refs=consumed,
        unavailable_fact_refs=unavailable,
        error_code=error,
        rule_trace_ref=content_ref("rule-trace", compiled.ast, evidence, trace),
    )
    return RuleEvaluationResult(trace=trace, judgment=judgment, evidence=evidence)
