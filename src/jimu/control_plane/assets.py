"""D03 asset bodies and Rule-owned D05 category and tool declarations."""

from __future__ import annotations

from typing import ClassVar, Literal, Self, TypeAlias

from pydantic import Field, field_validator, model_validator

from jimu.contracts import (
    AssetVersionRef,
    CanonicalType,
    EnumType,
    ObjectType,
    RuleASTDefinition,
    TargetKind,
)
from jimu.contracts.base import require_unique
from jimu.contracts.wp_a1_ast import ObservationScope, ToolScope

from ._values import DeclarationModel, Identifier, TemplateObject, VersionedDeclaration
from .hashing import canonical_json


class SubjectDefinition(VersionedDeclaration):
    id_field = "subject_id"
    asset_type: Literal["subject"] = "subject"
    subject_id: Identifier
    name: str
    description: str
    subject_type: Identifier
    parent_subject_id: Identifier | None = None


class OutputFieldDefinition(DeclarationModel):
    unordered_fields = frozenset({"enum_values", "nested_fields"})
    field_key: Identifier
    name: str
    data_type: CanonicalType
    required: bool
    description: str = ""
    nullable: bool = False
    unknown_allowed: bool = True
    enum_values: list[str] = Field(default_factory=list)
    nested_fields: list[OutputFieldDefinition] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def expand_d03_type(cls, raw: object) -> object:
        if not isinstance(raw, dict) or not isinstance(raw.get("data_type"), str):
            return raw
        kind = raw["data_type"]
        data_type: dict[str, object] = {"kind": kind}
        if kind == "enum":
            data_type["values"] = raw.get("enum_values", [])
        elif kind == "object" and isinstance(raw.get("nested_fields", []), list):
            children = [cls.model_validate(c) for c in raw.get("nested_fields", [])]
            data_type["fields"] = [
                {
                    "field_key": c.field_key,
                    "value_type": c.data_type,
                    "required": c.required,
                }
                for c in children
            ]
            raw = {**raw, "nested_fields": children}
        return {**raw, "data_type": data_type}

    @model_validator(mode="after")
    def validate_field_details(self) -> Self:
        if isinstance(self.data_type, EnumType):
            if self.enum_values and sorted(self.enum_values) != sorted(
                self.data_type.values
            ):
                raise ValueError("enum_values disagree with the canonical enum domain")
            object.__setattr__(self, "enum_values", self.data_type.values)
        elif self.enum_values:
            raise ValueError("enum_values require an enum field")
        if self.nested_fields:
            if not isinstance(self.data_type, ObjectType):
                raise ValueError("nested_fields require an object field")
            require_unique((f.field_key for f in self.nested_fields), "nested field")
            details = {
                f.field_key: (f.required, canonical_json(f.data_type))
                for f in self.nested_fields
            }
            if details != {
                f.field_key: (f.required, canonical_json(f.value_type))
                for f in self.data_type.fields
            }:
                raise ValueError(
                    "nested_fields disagree with the canonical object schema"
                )
        return self


class QuestionDefinition(VersionedDeclaration):
    id_field = "question_id"
    unordered_fields = frozenset({"output_fields"})
    asset_type: Literal["question"] = "question"
    question_id: Identifier
    name: str
    description: str
    observation_definition: str
    structured_prompt: TemplateObject
    output_fields: list[OutputFieldDefinition] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_fields(self) -> Self:
        require_unique((f.field_key for f in self.output_fields), "question field")
        return self


class ToolOutputDefinition(DeclarationModel):
    fact_key: Identifier
    data_type: CanonicalType
    description: str
    nullable: bool = False

    @field_validator("data_type", mode="before")
    @classmethod
    def expand_d03_type(cls, value: object) -> object:
        return {"kind": value} if isinstance(value, str) else value


ToolCapabilityScope: TypeAlias = Literal["OBJECT", "OBJECT_GROUP", "GLOBAL"]


class ToolCapabilityDefinition(VersionedDeclaration):
    id_field = "tool_id"
    unordered_fields = frozenset({"supported_scopes", "output_schema"})
    asset_type: Literal["tool"] = "tool"
    tool_id: Identifier
    name: str
    description: str
    supported_scopes: list[ToolCapabilityScope] = Field(min_length=1)
    input_schema: TemplateObject
    output_schema: list[ToolOutputDefinition]
    implementation_ref: Identifier
    implementation_version: Identifier

    @model_validator(mode="after")
    def unique_capabilities(self) -> Self:
        require_unique(self.supported_scopes, "tool capability scope")
        require_unique((f.fact_key for f in self.output_schema), "tool output")
        return self


class CategoryDeclaration(DeclarationModel):
    """Category semantics are owned inline by the Rule (D05 §2.1)."""

    category_id: Identifier
    name: str
    description: str
    metadata: TemplateObject = Field(default_factory=dict)
    target_kinds: list[TargetKind] = Field(min_length=1)
    unordered_fields: ClassVar[frozenset[str]] = frozenset({"target_kinds"})

    @model_validator(mode="after")
    def unique_kinds(self) -> Self:
        require_unique(self.target_kinds, "category target kind")
        return self


class QuestionDependency(DeclarationModel):
    question_ref: AssetVersionRef
    target_scope: ObservationScope
    required: bool = True


class ToolPlanStepDefinition(DeclarationModel):
    unordered_fields = frozenset({"depends_on_step_keys"})
    step_key: Identifier
    tool_ref: AssetVersionRef
    tool_scope: ToolScope
    input_binding: TemplateObject
    precondition_expression: TemplateObject | None = None
    depends_on_step_keys: list[Identifier] = Field(default_factory=list)


class RuleDefinition(VersionedDeclaration, CategoryDeclaration):
    id_field = "rule_id"
    unordered_fields = CategoryDeclaration.unordered_fields | {
        "applicable_subject_refs",
        "question_dependencies",
        "tool_plan_steps",
    }
    asset_type: Literal["rule"] = "rule"
    rule_id: Identifier
    violation_semantics: TemplateObject
    applicable_subject_refs: list[AssetVersionRef] = Field(min_length=1)
    question_dependencies: list[QuestionDependency]
    tool_plan_steps: list[ToolPlanStepDefinition]
    candidate_definition: TemplateObject
    ast_definition: RuleASTDefinition


class SharedComponentDefinition(VersionedDeclaration):
    id_field = "component_id"
    asset_type: Literal["shared_component"] = "shared_component"
    component_id: Identifier
    structured_prompt: TemplateObject


class PromptMasterDefinition(VersionedDeclaration):
    id_field = "master_id"
    asset_type: Literal["prompt_master"] = "prompt_master"
    master_id: Identifier
    structured_prompt: TemplateObject
    component_refs: list[AssetVersionRef]
