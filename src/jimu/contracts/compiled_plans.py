"""D05 static Question catalog, field demands and N05 template data."""

from __future__ import annotations

from typing import Literal, Self

from pydantic import Field, JsonValue, model_validator

from ._bundle_values import _BundleModel, ordered, validate_dag
from .base import AssetVersionRef, NonNegativeInt, TargetKind
from .canonical import digest
from .observation_question import ObservationQuestionV1, QuestionScope, observation_key
from .observation_shards import ObservationQuestionOwner
from .snapshot_values import Digest, Identifier
from .wp_a1_ast import ToolScope
from .wp_a1_types import CanonicalType, EnumType


class CompiledQuestionField(_BundleModel):
    field_key: Identifier
    name: str
    description: str
    value_type: CanonicalType
    required: bool
    nullable: bool
    unknown_allowed: bool
    nested_fields: list[CompiledQuestionField]

    @model_validator(mode="after")
    def check_children(self) -> Self:
        ordered((f.field_key for f in self.nested_fields), "nested fields")
        return self


class CompiledQuestionEntry(_BundleModel):
    question_index: NonNegativeInt
    question_ref: AssetVersionRef
    observation_definition: str
    prompt_template: dict[str, JsonValue]
    query_digest: Digest
    output_fields: list[CompiledQuestionField] = Field(min_length=1)
    target_kinds: list[TargetKind | Literal["GLOBAL"]]

    @property
    def single_answer(self) -> ObservationQuestionV1 | None:
        return ObservationQuestionV1.from_prompt(self.prompt_template)

    @property
    def short_key(self) -> str:
        return observation_key(self.question_index)

    @model_validator(mode="after")
    def check_definition(self) -> Self:
        ordered((f.field_key for f in self.output_fields), "output fields")
        ordered(self.target_kinds, "observation scope union")
        if self.query_digest != digest(
            [self.observation_definition, self.prompt_template]
        ):
            raise ValueError("question query digest mismatch")
        observation = self.single_answer
        if observation is not None:
            field = self.output_fields[0]
            if (
                len(self.output_fields) != 1
                or observation.target != self.observation_definition
                or not isinstance(field.value_type, EnumType)
                or set(field.value_type.values) != set(observation.known_answers)
                or not field.required
                or field.nullable
                or not field.unknown_allowed
            ):
                raise ValueError(
                    "single-answer definition differs from the fact contract"
                )
        return self


class BundleQuestionCatalog(_BundleModel):
    entries: list[CompiledQuestionEntry]
    catalog_digest: Digest

    def coordinate_questions(self) -> dict[str, ObservationQuestionOwner]:
        result = {}
        for entry in self.entries:
            definition = entry.single_answer
            if definition is None:
                raise ValueError("N04_QUESTION_PROTOCOL_MISMATCH")
            result[entry.short_key] = ObservationQuestionOwner(
                ref=entry.question_ref,
                field_key=entry.output_fields[0].field_key,
                definition=definition,
            )
        return result

    @model_validator(mode="after")
    def check_entries(self) -> Self:
        ordered((e.question_ref.asset_id for e in self.entries), "question IDs")
        if any(e.question_index != i for i, e in enumerate(self.entries)):
            raise ValueError("question indices must be contiguous from zero")
        if digest(self.entries) != self.catalog_digest:
            raise ValueError("question catalog digest mismatch")
        return self


class CompiledRuleQuestionBinding(_BundleModel):
    question_ref: AssetVersionRef
    question_index: NonNegativeInt
    target_scope: QuestionScope


class ObservationDependencySource(_BundleModel):
    category_id: Identifier
    rule_ref: AssetVersionRef
    source_ast_path: Identifier
    rule_required: bool

    @property
    def key(self) -> tuple[str, str, str]:
        return self.category_id, self.rule_ref.asset_id, self.source_ast_path


class CompiledObservation(_BundleModel):
    question_ref: AssetVersionRef
    field_key: Identifier
    target_kind: TargetKind | Literal["GLOBAL"]
    query_digest: Digest
    required: bool
    sources: list[ObservationDependencySource] = Field(min_length=1)

    @property
    def key(self) -> tuple[str, ...]:
        q = self.question_ref
        return (
            q.asset_id,
            q.version,
            q.content_hash,
            self.field_key,
            self.target_kind,
            self.query_digest,
        )

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        ordered((s.key for s in self.sources), "observation sources")
        if self.required != any(s.rule_required for s in self.sources):
            raise ValueError("observation required flag disagrees with rule sources")
        return self


class CompiledN04Plan(_BundleModel):
    question_catalog: BundleQuestionCatalog
    entries: list[CompiledObservation]

    @model_validator(mode="after")
    def check_entries(self) -> Self:
        ordered((e.key for e in self.entries), "observations")
        catalog = {q.question_ref: q for q in self.question_catalog.entries}
        for e in self.entries:
            q = catalog.get(e.question_ref)
            if (
                q is None
                or e.target_kind not in q.target_kinds
                or e.query_digest != q.query_digest
                or e.field_key not in {f.field_key for f in q.output_fields}
            ):
                raise ValueError("observation differs from locked question catalog")
        return self


class RuleStepSource(_BundleModel):
    rule_ref: AssetVersionRef
    step_key: Identifier

    @property
    def key(self) -> tuple[str, str]:
        return self.rule_ref.asset_id, self.step_key


class CompiledToolBinding(_BundleModel):
    step_key: Identifier
    template_step_id: Identifier
    depends_on_step_keys: list[Identifier]

    @model_validator(mode="after")
    def check_predecessors(self) -> Self:
        ordered(self.depends_on_step_keys, "local predecessors")
        return self


class CompiledToolPlanStep(_BundleModel):
    template_step_id: Identifier
    tool_ref: AssetVersionRef
    tool_scope: ToolScope
    input_binding: dict[str, JsonValue]
    param_digest: Digest
    precondition_expression: dict[str, JsonValue] | None
    precondition_digest: Digest
    dependency_template_step_ids: list[Identifier]
    expected_output_fact_keys: list[Identifier]
    sources: list[RuleStepSource] = Field(min_length=1)

    @model_validator(mode="after")
    def check_signature(self) -> Self:
        ordered(self.dependency_template_step_ids, "template predecessors")
        ordered(self.expected_output_fact_keys, "expected outputs")
        ordered((s.key for s in self.sources), "template sources")
        if self.param_digest != digest(self.input_binding) or (
            self.precondition_digest != digest(self.precondition_expression)
        ):
            raise ValueError("template parameter or precondition digest mismatch")
        if self.template_step_id != self.identity(
            self.tool_ref, self.tool_scope, self.param_digest, self.precondition_digest
        ):
            raise ValueError("template_step_id differs from locked signature")
        return self

    @staticmethod
    def identity(
        tool: AssetVersionRef, scope: ToolScope, params: str, precond: str
    ) -> str:
        return "template:" + digest([tool, scope, params, precond])


class CompiledN05Plan(_BundleModel):
    compiler_version: Literal["M2.2/1", "M3.1/2"]
    steps: list[CompiledToolPlanStep]
    compiled_tool_plan_digest: Digest

    @model_validator(mode="after")
    def check_plan(self) -> Self:
        ordered((s.template_step_id for s in self.steps), "template steps")
        validate_dag(
            {s.template_step_id: s.dependency_template_step_ids for s in self.steps}
        )
        sources = [src.key for step in self.steps for src in step.sources]
        if len(sources) != len(set(sources)):
            raise ValueError("a rule-local step is bound to multiple templates")
        if self.compiled_tool_plan_digest != digest(
            [self.compiler_version, self.steps]
        ):
            raise ValueError("compiled tool plan digest mismatch")
        return self
