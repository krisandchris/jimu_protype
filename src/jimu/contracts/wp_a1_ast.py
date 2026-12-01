"""WP-A1 authoring syntax, closed operator signatures and compiler result contracts."""

from __future__ import annotations

from typing import Annotated, Literal, Self, TypeAlias

from pydantic import Field, StrictFloat, StrictInt, field_validator, model_validator

from .base import AssetVersionRef, StrictModel, require_unique
from .wp_a1_types import (
    BooleanType,
    CanonicalKind,
    CanonicalType,
    require_auditable_integer,
)
from .wp_a3_evidence import CompiledRuleFieldDependency, CompiledRuleToolDependency

ObservationScope: TypeAlias = Literal["OBJECT", "OBJECT_GROUP", "BOTH"]
QuestionScope: TypeAlias = Literal["OBJECT", "OBJECT_GROUP", "BOTH", "GLOBAL"]
ToolScope: TypeAlias = Literal["TARGET", "GLOBAL"]
UnaryOperator: TypeAlias = Literal["not", "is_null", "is_not_null", "is_not_applicable"]
BinaryOperator: TypeAlias = Literal[
    "and",
    "or",
    "eq",
    "ne",
    "gt",
    "gte",
    "lt",
    "lte",
    "add",
    "subtract",
    "multiply",
    "divide",
    "contains",
    "in",
]
RegistryVersion: TypeAlias = Literal["WP-A1/1.1"]


class ObservationFactRef(StrictModel):
    source: Literal["observation"]
    question_ref: AssetVersionRef
    field_key: str


class TargetToolBinding(StrictModel):
    scope: Literal["TARGET"]


class GlobalToolBinding(StrictModel):
    scope: Literal["GLOBAL"]


ToolBinding: TypeAlias = Annotated[
    TargetToolBinding | GlobalToolBinding, Field(discriminator="scope")
]


class ToolFactRef(StrictModel):
    source: Literal["tool"]
    binding: ToolBinding
    tool_ref: AssetVersionRef
    fact_key: str
    step_key: str


FactRef: TypeAlias = Annotated[
    ObservationFactRef | ToolFactRef, Field(discriminator="source")
]


class FactReferenceDeclaration(StrictModel):
    fact_ref: FactRef
    required: bool = True
    source_ast_path: str


class ASTNodeBase(StrictModel):
    node_id: str = Field(min_length=1)
    source_path: str = Field(min_length=1)


class FactReferenceNode(ASTNodeBase):
    node_type: Literal["fact_ref"]
    declaration: FactReferenceDeclaration


LiteralScalar: TypeAlias = bool | StrictInt | StrictFloat | str | None


class LiteralNode(ASTNodeBase):
    node_type: Literal["literal"]
    value: LiteralScalar
    value_type: CanonicalType

    @field_validator("value", mode="before")
    @classmethod
    def validate_integer_domain(cls, value: object) -> object:
        if type(value) is int:
            require_auditable_integer(value)
        return value


class ArrayLiteralNode(ASTNodeBase):
    node_type: Literal["array_literal"]
    items: list[LiteralNode]
    element_type: CanonicalType


class UnaryExpressionNode(ASTNodeBase):
    node_type: Literal["unary"]
    operator: UnaryOperator
    operand: ASTNode


class BinaryExpressionNode(ASTNodeBase):
    node_type: Literal["binary"]
    operator: BinaryOperator
    left: ASTNode
    right: ASTNode


ASTNode: TypeAlias = Annotated[
    FactReferenceNode
    | LiteralNode
    | ArrayLiteralNode
    | UnaryExpressionNode
    | BinaryExpressionNode,
    Field(discriminator="node_type"),
]
UnaryExpressionNode.model_rebuild()
BinaryExpressionNode.model_rebuild()


class RuleASTDefinition(StrictModel):
    schema_version: Literal["1.0"]
    root: ASTNode


class OperandConstraint(StrictModel):
    allowed_kinds: list[CanonicalKind]
    relation: Literal["independent", "same_as_left", "array_of_left"]


class OperatorSignature(StrictModel):
    signature_id: str
    left: OperandConstraint
    right: OperandConstraint | None = None
    output_kind: CanonicalKind


class OperatorSpec(StrictModel):
    operator_id: str
    arity: Literal[1, 2]
    signatures: list[OperatorSignature] = Field(min_length=1)
    accepts_unknown: bool
    accepts_null: bool
    accepts_not_applicable: bool
    deterministic: Literal[True]

    @field_validator("arity", mode="before")
    @classmethod
    def exact_integer_arity(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("operator arity requires an integer")
        return value

    @field_validator("deterministic", mode="before")
    @classmethod
    def exact_determinism_flag(cls, value: object) -> object:
        if value is not True:
            raise ValueError("operator determinism requires Boolean true")
        return value

    @model_validator(mode="after")
    def validate_arity(self) -> Self:
        if any((s.right is None) != (self.arity == 1) for s in self.signatures):
            raise ValueError("signature operands disagree with operator arity")
        return self


CompileErrorCode: TypeAlias = Literal[
    "invalid_ast_schema",
    "unknown_node_type",
    "unknown_operator",
    "fact_reference_not_found",
    "fact_version_mismatch",
    "field_not_found",
    "type_mismatch",
    "invalid_enum_value",
    "geometry_type_mismatch",
    "tool_scope_mismatch",
    "tool_step_not_found",
    "tool_step_binding_mismatch",
    "required_declaration_invalid",
    "unresolved_dependency",
    "root_type_not_boolean",
    "duplicate_dependency_resolution_failed",
    "array_element_type_mismatch",
    "array_element_type_missing",
]


class CompileError(StrictModel):
    code: CompileErrorCode
    severity: Literal["error"]
    rule_ref: AssetVersionRef
    source_ast_path: str
    message: str


class FactFieldSchema(StrictModel):
    field_key: str
    value_type: CanonicalType
    nullable: bool = False


class ProducerSchema(StrictModel):
    producer_ref: AssetVersionRef
    fields: list[FactFieldSchema]


class RuleToolStep(StrictModel):
    step_key: str
    tool_ref: AssetVersionRef
    tool_scope: ToolScope


class RuleQuestionScope(StrictModel):
    question_ref: AssetVersionRef
    target_scope: QuestionScope


class RuleCompileContext(StrictModel):
    rule_ref: AssetVersionRef
    target_scope: ObservationScope
    questions: list[ProducerSchema]
    tools: list[ProducerSchema]
    tool_plan_steps: list[RuleToolStep]
    question_scopes: list[RuleQuestionScope] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_question_scopes(self) -> Self:
        producers = {p.producer_ref for p in self.questions}
        require_unique((q.question_ref for q in self.question_scopes), "question scope")
        for q in self.question_scopes:
            if q.question_ref not in producers or (
                self.target_scope != "BOTH"
                and q.target_scope not in (self.target_scope, "GLOBAL")
            ):
                raise ValueError("question scope exceeds its rule or producer locks")
        return self


class CompiledFactBinding(StrictModel):
    dependency: CompiledRuleFieldDependency | CompiledRuleToolDependency
    value_type: CanonicalType
    nullable: bool

    @property
    def evidence_key(self) -> tuple[Literal["observation", "tool"], str]:
        """The WP-A3 §1.10 evidence identity, within this rule and target."""
        dep = self.dependency
        if isinstance(dep, CompiledRuleFieldDependency):
            return "observation", f"{dep.question_ref.asset_id}:{dep.field_key}"
        return "tool", f"{dep.tool_ref.asset_id}:{dep.step_key}:{dep.fact_key}"


class CompiledRuleAST(StrictModel):
    rule_ref: AssetVersionRef
    target_scope: ObservationScope
    ast: RuleASTDefinition
    operator_registry_version: RegistryVersion
    bindings: list[CompiledFactBinding]

    @model_validator(mode="after")
    def validate_bindings(self) -> Self:
        keys = [b.evidence_key for b in self.bindings]
        if keys != sorted(set(keys)):
            raise ValueError(
                "compiled bindings require unique sorted dependency identities"
            )
        require_unique(
            (path for b in self.bindings for path in b.dependency.source_ast_paths),
            "compiled fact declaration path",
        )
        for binding in self.bindings:
            dep = binding.dependency
            if not dep.source_ast_paths or dep.source_ast_paths != sorted(
                dep.source_ast_paths
            ):
                raise ValueError("a compiled binding requires sorted declaration paths")
            if dep.rule_ref != self.rule_ref or (
                isinstance(dep, CompiledRuleFieldDependency)
                and self.target_scope != "BOTH"
                and dep.target_scope not in (self.target_scope, "GLOBAL")
            ):
                raise ValueError(
                    "dependency disagrees with rule version or target scope"
                )
        return self


class RuleCompileResult(StrictModel):
    compile_status: Literal["succeeded", "blocked"]
    root_type: BooleanType | None
    compiled: CompiledRuleAST | None
    errors: list[CompileError]

    @model_validator(mode="after")
    def validate_result(self) -> Self:
        ok = self.compile_status == "succeeded"
        if (
            ok != (self.compiled is not None)
            or ok != (self.root_type is not None)
            or ok == bool(self.errors)
        ):
            raise ValueError("compile result disagrees with diagnostics or artifact")
        return self
