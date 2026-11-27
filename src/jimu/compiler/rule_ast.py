"""Compile a locked rule into a typed AST and deterministic A3 dependency bindings."""

import json
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TypeVar

from pydantic import ValidationError

from jimu.contracts.base import AssetVersionRef
from jimu.contracts.wp_a1_ast import (
    ArrayLiteralNode,
    ASTNode,
    BinaryExpressionNode,
    CompiledFactBinding,
    CompiledRuleAST,
    CompileError,
    CompileErrorCode,
    FactFieldSchema,
    FactReferenceNode,
    LiteralNode,
    ObservationFactRef,
    ProducerSchema,
    RuleASTDefinition,
    RuleCompileContext,
    RuleCompileResult,
    RuleToolStep,
    UnaryExpressionNode,
)
from jimu.contracts.wp_a1_types import (
    ArrayType,
    BooleanType,
    CanonicalType,
    EnumType,
    GeometryType,
    IntegerType,
    NumberType,
    ObjectType,
    matches_canonical_value,
)
from jimu.contracts.wp_a3_evidence import (
    CompiledRuleFieldDependency,
    CompiledRuleToolDependency,
)

from .operators import OPERATOR_REGISTRY_VERSION, operator_spec

_BOOL = BooleanType(kind="boolean")
_T = TypeVar("_T")
_Row = TypeVar("_Row", ProducerSchema, RuleToolStep)


@dataclass(frozen=True)
class _Inferred:
    type: CanonicalType
    nullable: bool = False


def _same_type(a: CanonicalType, b: CanonicalType) -> bool:
    if isinstance(a, EnumType) and isinstance(b, EnumType):
        return set(a.values) == set(b.values)
    if isinstance(a, GeometryType):
        return a == b
    if isinstance(a, ArrayType) and isinstance(b, ArrayType):
        return _same_type(a.items, b.items)
    if isinstance(a, ObjectType) and isinstance(b, ObjectType):
        right = {f.field_key: f for f in b.fields}
        return len(a.fields) == len(right) and all(
            (other := right.get(f.field_key)) is not None
            and f.required == other.required
            and _same_type(f.value_type, other.value_type)
            for f in a.fields
        )
    return a.kind == b.kind


class _Analysis:
    def __init__(self, context: RuleCompileContext):
        self.context = context
        self.errors: list[CompileError] = []
        self.node_ids: set[str] = set()
        self.source_paths: set[str] = set()
        self.uses: dict[str, list[FactReferenceNode]] = defaultdict(list)
        self.fields: dict[str, FactFieldSchema] = {}
        self.producers: dict[tuple[str, str], ProducerSchema] = {}
        self.steps: dict[str, RuleToolStep] = {}
        for source, schemas in (
            ("observation", context.questions),
            ("tool", context.tools),
        ):
            for schema in schemas:
                asset = schema.producer_ref.asset_id
                self._unique(
                    self.producers, (source, asset), schema, f"{source} {asset}"
                )
                keys = sorted(f.field_key for f in schema.fields)
                for left, right in zip(keys, keys[1:]):
                    if left == right:
                        self.error(
                            "duplicate_dependency_resolution_failed",
                            "$",
                            f"duplicate {source} field {asset}:{left}",
                        )
        for step in context.tool_plan_steps:
            self._unique(self.steps, step.step_key, step, f"tool step {step.step_key}")

    def _unique(
        self,
        index: dict[_T, _Row],
        key: _T,
        row: _Row,
        name: str,
    ) -> None:
        if key in index:
            self.error(
                "duplicate_dependency_resolution_failed", "$", f"duplicate {name}"
            )
        else:
            index[key] = row

    def error(self, code: CompileErrorCode, path: str, message: str) -> None:
        self.errors.append(
            CompileError(
                code=code,
                severity="error",
                rule_ref=self.context.rule_ref,
                source_ast_path=path,
                message=message,
            )
        )

    def fact(self, node: FactReferenceNode) -> _Inferred | None:
        dec, path = node.declaration, node.source_path
        ref = dec.fact_ref
        if dec.source_ast_path != path:
            self.error(
                "required_declaration_invalid",
                path,
                "declaration path differs from node",
            )
        producer: AssetVersionRef
        if isinstance(ref, ObservationFactRef):
            producer, key = ref.question_ref, ref.field_key
        else:
            producer, key = ref.tool_ref, ref.fact_key
            step = self.steps.get(ref.step_key)
            if step is None:
                self.error(
                    "tool_step_not_found", path, f"unknown tool step {ref.step_key}"
                )
            elif step.tool_ref != producer:
                self.error(
                    "tool_step_binding_mismatch",
                    path,
                    "step and fact tool revisions differ",
                )
            elif step.tool_scope != ref.binding.scope:
                self.error("tool_scope_mismatch", path, "step and fact scopes differ")
        schema = self.producers.get((ref.source, producer.asset_id))
        if schema is None:
            self.error(
                "fact_reference_not_found",
                path,
                f"unknown {ref.source} {producer.asset_id}",
            )
        elif schema.producer_ref != producer:
            self.error(
                "fact_version_mismatch",
                path,
                f"unlocked producer revision {producer.asset_id}",
            )
        else:
            for field in schema.fields:
                if field.field_key == key:
                    identity = ref.model_dump_json()
                    self.uses[identity].append(node)
                    self.fields[identity] = field
                    return _Inferred(field.value_type, field.nullable)
            self.error(
                "field_not_found", path, f"unknown field {producer.asset_id}:{key}"
            )
        return None

    def infer(self, node: ASTNode, path: str) -> _Inferred | None:
        if node.node_id in self.node_ids:
            self.error("invalid_ast_schema", path, f"duplicate node ID {node.node_id}")
        self.node_ids.add(node.node_id)
        if node.source_path in self.source_paths:
            self.error(
                "invalid_ast_schema", path, f"duplicate source path {node.source_path}"
            )
        self.source_paths.add(node.source_path)
        if isinstance(node, FactReferenceNode):
            return self.fact(node)
        if isinstance(node, LiteralNode):
            if node.value is not None and not matches_canonical_value(
                node.value_type, node.value
            ):
                code: CompileErrorCode = (
                    "invalid_enum_value"
                    if isinstance(node.value_type, EnumType)
                    else "type_mismatch"
                )
                self.error(
                    code,
                    node.source_path,
                    "literal value disagrees with its canonical type",
                )
            return _Inferred(node.value_type, node.value is None)
        if isinstance(node, ArrayLiteralNode):
            for i, item in enumerate(node.items):
                loc = f"{path}.items[{i}]"
                self.infer(item, loc)
                if (
                    item.value is None
                    or not _same_type(item.value_type, node.element_type)
                    or not matches_canonical_value(node.element_type, item.value)
                ):
                    self.error(
                        "array_element_type_mismatch",
                        item.source_path,
                        "literal differs from array element type",
                    )
            return _Inferred(ArrayType(kind="array", items=node.element_type))
        if isinstance(node, UnaryExpressionNode):
            operand = self.infer(node.operand, path + ".operand")
            if operand is None:
                return None
            op = node.operator
            signature = operator_spec(op).signatures[0]
            if (
                operand.type.kind not in signature.left.allowed_kinds
                or (op in ("is_null", "is_not_null") and not operand.nullable)
                or (
                    op == "is_not_applicable"
                    and not isinstance(node.operand, FactReferenceNode)
                )
            ):
                self.error(
                    "type_mismatch",
                    node.source_path,
                    f"{op.upper()} has an invalid operand",
                )
            return _Inferred(_BOOL)
        left = self.infer(node.left, path + ".left")
        right = self.infer(node.right, path + ".right")
        if left is None or right is None:
            return None
        return self.binary(node, left.type, right.type)

    def binary(
        self, node: BinaryExpressionNode, left: CanonicalType, right: CanonicalType
    ) -> _Inferred | None:
        for sig in operator_spec(node.operator).signatures:
            rhs = sig.right
            if (
                rhs is None
                or left.kind not in sig.left.allowed_kinds
                or right.kind not in rhs.allowed_kinds
            ):
                continue
            if rhs.relation == "same_as_left" and not _same_type(left, right):
                continue
            if rhs.relation == "array_of_left" and not (
                isinstance(right, ArrayType) and _same_type(left, right.items)
            ):
                continue
            if (
                isinstance(left, ArrayType)
                and node.operator == "contains"
                and not _same_type(left.items, right)
            ):
                continue
            if sig.output_kind == "integer":
                return _Inferred(IntegerType(kind="integer"))
            if sig.output_kind == "number":
                return _Inferred(NumberType(kind="number"))
            return _Inferred(_BOOL)
        code: CompileErrorCode = (
            "geometry_type_mismatch"
            if (isinstance(left, GeometryType) and isinstance(right, GeometryType))
            else "type_mismatch"
        )
        message = (
            f"{node.operator.upper()} requires Boolean operands"
            if node.operator in ("and", "or")
            else (
                f"{node.operator.upper()} does not accept {left.kind} and {right.kind}"
            )
        )
        self.error(code, node.source_path, message)
        return None

    def bindings(self) -> list[CompiledFactBinding]:
        rows = []
        ids: set[tuple[str, str]] = set()
        for identity, nodes in self.uses.items():
            ref = nodes[0].declaration.fact_ref
            paths = sorted(n.source_path for n in nodes)
            required = any(n.declaration.required for n in nodes)
            dep: CompiledRuleFieldDependency | CompiledRuleToolDependency
            if isinstance(ref, ObservationFactRef):
                dep = CompiledRuleFieldDependency(
                    rule_ref=self.context.rule_ref,
                    question_ref=ref.question_ref,
                    field_key=ref.field_key,
                    target_scope=self.context.target_scope,
                    required=required,
                    source_ast_paths=paths,
                )
            else:
                dep = CompiledRuleToolDependency(
                    rule_ref=self.context.rule_ref,
                    tool_ref=ref.tool_ref,
                    step_key=ref.step_key,
                    fact_key=ref.fact_key,
                    target_scope=ref.binding.scope,
                    required=required,
                    source_ast_paths=paths,
                )
            field = self.fields[identity]
            binding = CompiledFactBinding(
                dependency=dep, value_type=field.value_type, nullable=field.nullable
            )
            key = binding.evidence_key
            if key in ids:
                self.error(
                    "duplicate_dependency_resolution_failed",
                    "$",
                    f"ambiguous {key[0]} dependency {key[1]}",
                )
            ids.add(key)
            rows.append(binding)
        return sorted(rows, key=lambda binding: binding.evidence_key)

    def blocked(self) -> RuleCompileResult:
        return RuleCompileResult(
            compile_status="blocked",
            root_type=None,
            compiled=None,
            errors=sorted(
                self.errors, key=lambda e: (e.source_ast_path, e.code, e.message)
            ),
        )


def _children(node: object) -> Iterator[tuple[str, object]]:
    if isinstance(node, BinaryExpressionNode):
        yield ".left", node.left
        yield ".right", node.right
    elif isinstance(node, UnaryExpressionNode):
        yield ".operand", node.operand
    else:
        items: Sequence[object] = ()
        if isinstance(node, Mapping):
            for key in ("left", "right", "operand"):
                if key in node:
                    yield "." + key, node[key]
            if isinstance(node.get("items"), list):
                items = node["items"]
        elif isinstance(node, ArrayLiteralNode):
            items = node.items
        for index, item in enumerate(items):
            yield f".items[{index}]", item


def _within_limits(
    root: object, analysis: _Analysis, max_depth: int, max_nodes: int
) -> bool:
    # Keep only one child iterator per ancestor, including for very wide arrays.
    stack = [iter([("$.root", root)])]
    paths = [""]
    count = 0
    while stack:
        child = next(stack[-1], None)
        if child is None:
            stack.pop()
            paths.pop()
            continue
        suffix, node = child
        path = paths[-1] + suffix
        count += 1
        if len(stack) > max_depth or count > max_nodes:
            analysis.error(
                "invalid_ast_schema", path, "AST depth or node count limit exceeded"
            )
            return False
        stack.append(_children(node))
        paths.append(path)
    return True


def _json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data: dict[str, object] = {}
    for key, value in pairs:
        if key in data:
            raise ValueError(f"duplicate JSON field {key}")
        data[key] = value
    return data


def compile_rule_ast(
    definition: RuleASTDefinition | Mapping[str, object] | str | bytes,
    context: RuleCompileContext,
    *,
    max_depth: int = 64,
    max_nodes: int = 1024,
) -> RuleCompileResult:
    """Block invalid authoring inputs before materializing any compiled dependency."""
    analysis = _Analysis(context)
    if analysis.errors:
        return analysis.blocked()
    try:
        raw = (
            json.loads(definition, object_pairs_hook=_json_object)
            if isinstance(definition, (str, bytes))
            else definition
        )
        root = (
            raw.root
            if isinstance(raw, RuleASTDefinition)
            else raw.get("root")
            if isinstance(raw, Mapping)
            else None
        )
        if not _within_limits(root, analysis, max_depth, max_nodes):
            return analysis.blocked()
        ast = RuleASTDefinition.model_validate(
            raw.model_dump(mode="python") if isinstance(raw, RuleASTDefinition) else raw
        )
    except ValidationError as exc:
        for err in exc.errors():
            loc = err["loc"]
            path = "$" + "".join(
                f"[{key}]" if isinstance(key, int) else f".{key}"
                for key in loc
                if isinstance(key, int)
                or key in ("root", "left", "right", "operand", "items")
            )
            code: CompileErrorCode = "invalid_ast_schema"
            if loc and loc[-1] == "operator":
                code = "unknown_operator"
            elif err["type"] in ("union_tag_invalid", "union_tag_not_found") and (
                err.get("ctx", {}).get("discriminator") == "'node_type'"
            ):
                code = "unknown_node_type"
            elif loc and loc[-1] == "element_type" and err["type"] == "missing":
                code = "array_element_type_missing"
            elif loc and loc[-1] == "required":
                code = "required_declaration_invalid"
            analysis.error(code, path, err["msg"])
        return analysis.blocked()
    except (ValueError, RecursionError) as exc:
        analysis.error("invalid_ast_schema", "$", str(exc))
        return analysis.blocked()
    inferred = analysis.infer(ast.root, "$.root")
    if inferred is not None and not isinstance(inferred.type, BooleanType):
        analysis.error(
            "root_type_not_boolean",
            ast.root.source_path,
            "Rule AST root must infer to BooleanType",
        )
    bindings = analysis.bindings()
    if analysis.errors:
        return analysis.blocked()
    return RuleCompileResult(
        compile_status="succeeded",
        root_type=_BOOL,
        errors=[],
        compiled=CompiledRuleAST(
            rule_ref=context.rule_ref,
            target_scope=context.target_scope,
            ast=ast,
            operator_registry_version=OPERATOR_REGISTRY_VERSION,
            bindings=bindings,
        ),
    )
