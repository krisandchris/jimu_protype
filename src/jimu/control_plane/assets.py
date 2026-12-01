"""D03 asset bodies and Rule-owned D05 category and tool declarations."""

from __future__ import annotations

import re
import unicodedata
from typing import Annotated, ClassVar, Literal, Self, TypeAlias

from pydantic import (
    AfterValidator,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from jimu.contracts import (
    AssetVersionRef,
    CanonicalType,
    EnumType,
    ObjectType,
    RuleASTDefinition,
    StrictModel,
    TargetKind,
)
from jimu.contracts.base import require_unique_keys
from jimu.contracts.observation_question import (
    COMPACT_OBSERVATION_KEY,
    ObservationQuestionV1,
    QuestionScope,
)
from jimu.contracts.wp_a1_ast import ToolScope

from ._values import DeclarationModel, Identifier, TemplateObject, VersionedDeclaration
from .hashing import canonical_json


def _validate_grounding_terms(terms: list[str]) -> list[str]:
    if any(not term.strip() for term in terms):
        raise ValueError("grounding terms must contain visible text")
    require_unique_keys(terms, "grounding term")
    return terms


GroundingTerms: TypeAlias = Annotated[
    list[Identifier], Field(min_length=1), AfterValidator(_validate_grounding_terms)
]


# Phrase rules of the locked GroundAnything protocol (7791c0e0). Check the
# fixed point here, before hashing, without importing the host or rewriting text.
_GROUNDING_TOKENS = re.compile(
    r"</c>|</?(?:p|bbox|point|ref|box|image)>|<[0-9]+>|<\|[^<>]+\|>"
)


class GroundingTermError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _validate_native_grounding_term(term: str) -> str:
    if not term.strip():
        raise GroundingTermError("grounding_term_empty", "Grounding term is blank")
    if term != term.strip():
        raise GroundingTermError(
            "grounding_term_whitespace", "Remove leading and trailing whitespace"
        )
    if term != unicodedata.normalize("NFC", term):
        raise GroundingTermError(
            "grounding_term_not_nfc", "Grounding term must be in Unicode NFC"
        )
    if any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in term):
        raise GroundingTermError(
            "grounding_term_control", "Grounding term contains a control character"
        )
    if _GROUNDING_TOKENS.search(term):
        raise GroundingTermError(
            "grounding_term_reserved", "Grounding term contains a reserved token"
        )
    return term


def _unique_native_grounding_terms(terms: list[str]) -> list[str]:
    seen: set[str] = set()
    duplicates = []
    for index, term in enumerate(terms):
        if term in seen:
            duplicates.append((index, term))
        seen.add(term)
    if duplicates:
        raise ValidationError.from_exception_data(
            "Grounding terms",
            [
                {
                    "type": "value_error",
                    "loc": (index,),
                    "input": term,
                    "ctx": {
                        "error": GroundingTermError(
                            "grounding_term_duplicate",
                            "Grounding term already appears above",
                        )
                    },
                }
                for index, term in duplicates
            ],
        )
    return terms


NativeGroundingTerm: TypeAlias = Annotated[
    Identifier, AfterValidator(_validate_native_grounding_term)
]
AuthoredGroundingTerms: TypeAlias = Annotated[
    list[NativeGroundingTerm],
    Field(min_length=1),
    AfterValidator(_unique_native_grounding_terms),
]


class SubjectDefinition(VersionedDeclaration):
    id_field = "subject_id"
    asset_type: Literal["subject"] = "subject"
    subject_id: Identifier
    name: str
    description: str
    subject_type: Identifier
    parent_subject_id: Identifier | None = None
    grounding_terms: AuthoredGroundingTerms | None = None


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
        elif kind == "object":
            children = _D03ObjectFields(
                nested_fields=raw.get("nested_fields", [])
            ).nested_fields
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

    @field_validator("enum_values")
    @classmethod
    def unique_enum_values(cls, values: list[str]) -> list[str]:
        require_unique_keys(values, "enum value")
        return values

    @field_validator("nested_fields")
    @classmethod
    def unique_nested_fields(
        cls, fields: list[OutputFieldDefinition]
    ) -> list[OutputFieldDefinition]:
        require_unique_keys((f.field_key for f in fields), "nested field")
        return fields

    @model_validator(mode="after")
    def validate_field_details(self) -> Self:
        if isinstance(self.data_type, EnumType):
            if "enum_values" in self.model_fields_set and set(self.enum_values) != set(
                self.data_type.values
            ):
                raise ValueError("enum_values disagree with the canonical enum domain")
            object.__setattr__(self, "enum_values", self.data_type.values)
        elif self.enum_values:
            raise ValueError("enum_values require an enum field")
        if self.nested_fields:
            if not isinstance(self.data_type, ObjectType):
                raise ValueError("nested_fields require an object field")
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


class _D03ObjectFields(StrictModel):
    """Validate all named children before expanding the D03 object shorthand."""

    nested_fields: list[OutputFieldDefinition]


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

    @property
    def single_answer(self) -> ObservationQuestionV1 | None:
        return ObservationQuestionV1.from_prompt(self.structured_prompt)

    @model_validator(mode="after")
    def validate_single_answer_projection(self) -> Self:
        observation = self.single_answer
        if observation is None:
            return self
        if not self.name.strip() or self.name != self.name.strip():
            raise ValueError(
                "question name must contain visible text without surrounding whitespace"
            )
        if (
            self.observation_definition != observation.target
            or len(self.output_fields) != 1
        ):
            raise ValueError(
                "single-answer question requires the matching target and one field"
            )
        field = self.output_fields[0]
        if (
            not isinstance(field.data_type, EnumType)
            or set(field.data_type.values) != set(observation.known_answers)
            or not field.required
            or field.nullable
            or not field.unknown_allowed
            or field.description
        ):
            raise ValueError(
                "single-answer field must project the declared observation enum"
            )
        return self

    @field_validator("output_fields")
    @classmethod
    def unique_fields(
        cls, fields: list[OutputFieldDefinition]
    ) -> list[OutputFieldDefinition]:
        require_unique_keys((f.field_key for f in fields), "question field")
        return fields


def single_answer_question_fields(
    observation: ObservationQuestionV1, *, field_key: str = "answer"
) -> dict[str, object]:
    """Project the new definition onto the existing AST field reference contract."""
    return {
        "observation_definition": observation.target,
        "structured_prompt": {COMPACT_OBSERVATION_KEY: observation.model_dump()},
        "output_fields": [
            {
                "field_key": field_key,
                "name": field_key,
                "data_type": {"kind": "enum", "values": observation.known_answers},
                "required": True,
            }
        ],
    }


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

    @field_validator("supported_scopes")
    @classmethod
    def unique_scopes(
        cls, scopes: list[ToolCapabilityScope]
    ) -> list[ToolCapabilityScope]:
        require_unique_keys(scopes, "tool capability scope")
        return scopes

    @field_validator("output_schema")
    @classmethod
    def unique_outputs(
        cls, fields: list[ToolOutputDefinition]
    ) -> list[ToolOutputDefinition]:
        require_unique_keys((f.fact_key for f in fields), "tool output")
        return fields


class CategoryDeclaration(DeclarationModel):
    """Category semantics are owned inline by the Rule (D05 §2.1)."""

    category_id: Identifier
    name: str
    description: str
    metadata: TemplateObject = Field(default_factory=dict)
    target_kinds: list[TargetKind] = Field(min_length=1)
    unordered_fields: ClassVar[frozenset[str]] = frozenset({"target_kinds"})

    @field_validator("target_kinds")
    @classmethod
    def unique_kinds(cls, kinds: list[TargetKind]) -> list[TargetKind]:
        require_unique_keys(kinds, "category target kind")
        return kinds


class QuestionDependency(DeclarationModel):
    question_ref: AssetVersionRef
    target_scope: QuestionScope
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
