"""Check frozen fixture shapes and the literal projections from WP-A2 §9."""

import json
import re
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter, ValidationError

from .base import AssetVersionRef, NonNegativeInt, StrictModel
from .wp_a1_ast import (
    ArrayLiteralNode,
    BinaryExpressionNode,
    CompileErrorCode,
    LiteralNode,
    RuleASTDefinition,
    ToolFactRef,
    UnaryExpressionNode,
)
from .wp_a1_types import ArrayType, BooleanType, CanonicalTypeDefinition, ObjectType
from .wp_a2_runtime import TopVerdictValue
from .wp_a2_validation import TargetValidationOutcome
from .wp_a2_wire import FiniteUnitFloat, N06ErrorCode, N06RawEnvelope, N06RawModelOutput
from .wp_a3_evidence import (
    EvidenceCompletenessStatus,
    FactAvailability,
    _CategoryEvidenceDetails,
)
from .wp_a4_ast import ASTAggregationStatus, TargetASTSummary
from .wp_a5_comparison import ComparisonStatus, PerCategoryDiff, TopKMetrics


class _ScoredCategory(StrictModel):
    category_id: str
    score: FiniteUnitFloat


class _MappingExample(StrictModel):
    active_ranking: list[_ScoredCategory]
    non_violation_score: FiniteUnitFloat
    margin: FiniteUnitFloat
    empty_ranking_non_violation_threshold: FiniteUnitFloat


class _RankingProjection(StrictModel):
    raw_ranking_category_indices: list[NonNegativeInt]
    active_ranking_category_indices: list[NonNegativeInt]
    active_ranking_count: NonNegativeInt


class _VerdictProjection(StrictModel):
    top_verdict: TopVerdictValue


class _RankProjection(StrictModel):
    category_id: str
    rank: int = Field(ge=1)


# §9 gives these inputs and outcomes in prose rather than fenced JSON.
_TIED_CATEGORIES = (
    "goods_blocking_road",
    "motor_vehicle_illegal_parking",
    "nonmotor_vehicle_illegal_parking",
)


def verify_projection_inputs(case: str, raw: bytes) -> None:
    if case == "02":
        mapping = _MappingExample.model_validate_json(raw)
        if (
            [(c.category_id, c.score) for c in mapping.active_ranking],
            mapping.non_violation_score,
            mapping.margin,
            mapping.empty_ranking_non_violation_threshold,
        ) != ([("goods_blocking_road", 0.55)], 0.85, 0.10, 0.80):
            raise ValueError("WP-A2 Case 02 mapping input differs from §9")
    elif case == "03":
        rows = TypeAdapter(list[_ScoredCategory]).validate_json(raw)
        if sorted((r.category_id, r.score) for r in rows) != [
            (c, 0.90) for c in _TIED_CATEGORIES
        ]:
            raise ValueError("WP-A2 Case 03 tied candidates differ from §9")
    else:
        raise ValueError(f"WP-A2 Case {case} has no prose input projection")


def _blocks(section: bytes, case: str) -> list[bytes]:
    match = re.search(
        rb"^#{2,3} Case " + case.encode() + rb" .*?(?=^#{1,3} |\Z)",
        section,
        re.M | re.S,
    )
    if match is None:
        raise ValueError(f"Case {case} missing from frozen examples")
    return re.findall(rb"^```json\r?\n(.*?)^```", match.group(), re.M | re.S)


def _verify_a2(case: str, raw: bytes, expected: bytes) -> None:
    if case == "01":
        N06RawModelOutput.model_validate_json(raw)
        ranked = _RankingProjection.model_validate_json(expected)
        matches = (
            ranked.raw_ranking_category_indices,
            ranked.active_ranking_category_indices,
            ranked.active_ranking_count,
        ) == ([1, 2, 3], [1, 2], 2)
    elif case in ("02", "03"):
        if case == "02":
            matches = (
                _VerdictProjection.model_validate_json(expected).top_verdict
                == "NON_VIOLATION"
            )
        else:
            rows = TypeAdapter(list[_RankProjection]).validate_json(expected)
            matches = [(r.rank, r.category_id) for r in rows] == list(
                enumerate(_TIED_CATEGORIES, 1)
            )
    else:
        N06RawEnvelope.model_validate_json(raw)
        try:
            N06RawModelOutput.model_validate_json(raw)
        except ValidationError:
            pass  # §9 Cases 04/05 are invalid Stage 2 inputs.
        else:
            raise ValueError(f"WP-A2 Case {case} unexpectedly passed wire validation")
        outcome = TargetValidationOutcome.model_validate_json(expected)
        codes = (
            [
                N06ErrorCode.N06_SCORE_OUT_OF_RANGE,
                N06ErrorCode.N06_CATEGORY_INDEX_INVALID,
            ]
            if case == "04"
            else [N06ErrorCode.N06_SCHEMA_VALIDATION_FAILED]
        )
        matches = (outcome.target_ref_index, outcome.status, outcome.error_codes) == (
            0,
            "JEV_FAILED",
            codes,
        )
    if not matches:
        raise ValueError(f"WP-A2 Case {case} expected projection differs from §9")


class _DependencyProjection(StrictModel):
    dependency_id: str
    fact_status: FactAvailability
    source: Literal["observation", "tool"] | None = None
    required: bool | None = None
    scope: Literal["TARGET", "GLOBAL"] | None = None


class _CategoryDependencies(StrictModel):
    category_id: str
    rule_ref: AssetVersionRef | None = None
    required_dependencies: list[_DependencyProjection]
    optional_dependencies: list[_DependencyProjection]


class _ASTProjection(StrictModel):
    aggregation_status: ASTAggregationStatus
    triggered_categories: list[str]
    non_triggered_categories: list[str]
    uncertain_categories: list[str]
    failed_categories: list[str]
    rule_judgment_refs: list[str] | None = None


class _RankedScore(_RankProjection):
    score: FiniteUnitFloat


class _JEVProjection(_VerdictProjection):
    active_ranking: list[_RankedScore]
    non_violation_score: FiniteUnitFloat | None = None


class _DiffProjection(PerCategoryDiff):
    # The frozen output omits these fields on some projected differences.
    rule_judgment_ref: str | None = None
    evidence_completeness_status: EvidenceCompletenessStatus | None = None


class _ComparisonProjection(StrictModel):
    target_instance_id: str | None = None
    comparison_status: ComparisonStatus
    ast_summary: _ASTProjection | None = None
    jev_judgment: _JEVProjection | None = None
    topk_metrics: TopKMetrics | None
    per_category_diffs: list[_DiffProjection]


def _verify_a345(case: str, raw: bytes, expected: bytes) -> None:
    source, data = json.loads(raw), json.loads(expected)
    if case in ("01", "02"):
        for category, item in zip(source["categories"], data["results"], strict=True):
            inputs = _CategoryDependencies.model_validate(category)
            evidence = _CategoryEvidenceDetails.model_validate(item)
            if inputs.category_id != evidence.category_id:
                raise ValueError(f"WP-A345 Case {case} evidence category mismatch")
    elif case == "03":
        summary = TargetASTSummary.model_validate_json(expected)
        judgments = sorted(source["rule_judgments"], key=lambda j: j["category_id"])
        if (
            summary.image_execution_id,
            summary.target_instance_id,
            summary.rule_judgment_refs,
        ) != (
            source["image_execution_id"],
            source["target_instance_id"],
            [j["rule_trace_ref"] for j in judgments],
        ):
            raise ValueError(
                "WP-A345 Case 03 AST identity or trace references disagree"
            )
    else:
        sources = source["targets"] if case == "06" else [source]
        outputs = data["results"] if case == "06" else [data]
        for target, output in zip(sources, outputs, strict=True):
            _ASTProjection.model_validate(target["ast"])
            if "jev" in target:
                _JEVProjection.model_validate(target["jev"])
            result = _ComparisonProjection.model_validate(output)
            if (
                case == "06"
                and result.target_instance_id != target["target_instance_id"]
            ):
                raise ValueError("WP-A345 Case 06 comparison target identity mismatch")


class _A1Fact(StrictModel):
    fact_key: str
    status: Literal["known", "missing", "unknown"]
    value: bool | None
    required: bool


class _A1Logic(StrictModel):
    facts: list[_A1Fact]
    operator: Literal["and"]


class _A1Error(StrictModel):
    code: CompileErrorCode
    severity: Literal["error"]
    source_ast_path: str
    message: str


class _A1Blocked(StrictModel):
    compile_status: Literal["blocked"]
    error: _A1Error | Literal["extra_forbidden"]


class _A1Observation(StrictModel):
    compile_status: Literal["succeeded"]
    root_type: BooleanType
    dependency_count: NonNegativeInt
    required: bool
    target_scope: Literal["OBJECT"]


class _A1Global(StrictModel):
    compile_status: Literal["succeeded"]
    root_type: BooleanType
    fact_source: Literal["tool"]
    target_scope: Literal["GLOBAL"]
    runtime_target_instance_id: None
    required: bool


class _A1Failed(StrictModel):
    rule_judgment: Literal["FAILED"]
    error_code: Literal["REQUIRED_FACT_UNAVAILABLE"]
    logical_evaluation: Literal["NOT_EXECUTED"]


class _A1Unknown(StrictModel):
    rule_judgment: Literal["UNCERTAIN"]
    logical_result: Literal["UNKNOWN"]
    required_fact_failure: Literal[False]


def _verify_a1(case: str, raw: bytes, expected: bytes) -> None:
    if case == "05_invalid":
        try:
            ToolFactRef.model_validate_json(raw)
        except ValidationError as exc:
            if [e["type"] for e in exc.errors()] != ["extra_forbidden"]:
                raise
        else:
            raise ValueError("WP-A1 Case 05 invalid GLOBAL identity was accepted")
        _A1Blocked.model_validate_json(expected)
    elif case in ("03", "04"):
        _A1Logic.model_validate_json(raw)
        (_A1Failed if case == "03" else _A1Unknown).model_validate_json(expected)
    else:
        ast = RuleASTDefinition.model_validate_json(raw)
        if RuleASTDefinition.model_validate_json(ast.model_dump_json()) != ast:
            raise ValueError(f"WP-A1 Case {case} AST failed JSON round trip")
        shapes: dict[str, type[StrictModel]] = {
            "01": _A1Observation,
            "02": _A1Blocked,
            "05": _A1Global,
        }
        shapes[case].model_validate_json(expected)


def _verify_a1_recursion(source: bytes) -> None:
    # §10 supplies binary, literal and fact nodes. Exercise §6.3's array example
    # and the unary recursion in the same JSON validation path.
    section = source.split(b"### ArrayLiteralNode", 1)[1].split(b"## 6.4", 1)[0]
    match = re.search(rb"^```json\r?\n(.*?)^```", section, re.M | re.S)
    if match is None:
        raise ValueError("WP-A1 §6.3 array literal missing")
    array = ArrayLiteralNode.model_validate_json(match[1])
    membership = BinaryExpressionNode(
        node_id="in",
        source_path="$.root.operand",
        node_type="binary",
        operator="in",
        left=LiteralNode(
            node_id="value",
            source_path="$.root.operand.left",
            node_type="literal",
            value="parked",
            value_type=array.element_type,
        ),
        right=array,
    )
    rule = RuleASTDefinition(
        schema_version="1.0",
        root=UnaryExpressionNode(
            node_id="not",
            source_path="$.root",
            node_type="unary",
            operator="not",
            operand=membership,
        ),
    )
    field = CanonicalTypeDefinition(
        field_key="states",
        required=True,
        value_type=ArrayType(
            kind="array",
            items=ObjectType(
                kind="object",
                fields=[
                    CanonicalTypeDefinition(
                        field_key="state", required=True, value_type=array.element_type
                    )
                ],
            ),
        ),
    )
    for model in (rule, field):
        if type(model).model_validate_json(model.model_dump_json()) != model:
            raise ValueError("WP-A1 recursive schema failed JSON round trip")


def verify_fixtures(contracts_dir: Path) -> int:
    cases = (
        (
            "wp_a1",
            "WP-A1_V1.1.md",
            b"# 10. Minimal Positive / Negative JSON Examples",
            5,
        ),
        (
            "wp_a2",
            "WP_A2_Ranking_Schema_V1.1.md",
            b"## 9. Minimal Positive / Negative JSON Examples",
            5,
        ),
        (
            "wp_a345",
            "WP-A3_A4_A5_Evidence_Comparison_Closure_V1.1.md",
            b"# 5. Minimal Positive / Negative JSON Examples",
            6,
        ),
    )
    count = 0
    for suite, filename, heading, total in cases:
        source = (contracts_dir / "frozen" / filename).read_bytes()
        if suite == "wp_a1":
            _verify_a1_recursion(source)
        section = source.split(heading, 1)[1]
        for number in range(1, total + 1):
            case = f"{number:02}"
            directory = contracts_dir / "fixtures" / suite
            raw = (directory / f"case_{case}.input.json").read_bytes()
            expected = (directory / f"case_{case}.expected.json").read_bytes()
            blocks = _blocks(section, case)
            if suite == "wp_a1":
                if blocks[:2] != [raw, expected]:
                    raise ValueError(f"WP-A1 Case {case} differs from frozen §10")
                _verify_a1(case, raw, expected)
                if case == "05":
                    invalid = (directory / "case_05_invalid.input.json").read_bytes()
                    blocked = (directory / "case_05_invalid.expected.json").read_bytes()
                    if blocks[2:] != [invalid, blocked]:
                        raise ValueError(
                            "WP-A1 Case 05 invalid pair differs from frozen §10"
                        )
                    _verify_a1("05_invalid", invalid, blocked)
                    count += 1
            elif suite == "wp_a345":
                if blocks != [raw, expected]:
                    raise ValueError(
                        f"{suite} Case {case} differs from the frozen JSON blocks"
                    )
                _verify_a345(case, raw, expected)
            else:
                if case in ("01", "04", "05") and blocks != [raw]:
                    raise ValueError(
                        f"{suite} Case {case} differs from the frozen wire JSON"
                    )
                if case in ("02", "03"):
                    verify_projection_inputs(case, raw)
                _verify_a2(case, raw, expected)
            count += 1
    return count
