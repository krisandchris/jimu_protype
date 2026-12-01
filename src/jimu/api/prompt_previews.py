"""Workbench projections for observation criteria, independent of the N04 renderer."""

from collections.abc import Sequence
from typing import Annotated, Literal, TypeAlias

from pydantic import Field, JsonValue

from jimu.contracts import (
    AssetVersionRef,
    CompiledBundle,
    CompiledQuestionField,
    StrictModel,
)
from jimu.contracts.graph_engineering import (
    CompactExecutionConfig,
    GraphEngineeringManifest,
)
from jimu.contracts.observation_question import (
    ModelObservationQuestion,
    ObservationQuestionV1,
    model_json,
)
from jimu.contracts.observation_shards import (
    OBSERVATION_SYSTEM_TEXT,
    stable_observation_prefix,
)
from jimu.contracts.wp_a1_types import EnumType
from jimu.control_plane.assets import OutputFieldDefinition, QuestionDefinition
from jimu.control_plane.snapshot import DeclarativeSnapshot
from jimu.prompt_text import GuidanceDiagnostic, observation_guidance

_SYSTEM = (
    "按标注编号逐项观察原图，只回答下发的观察任务，并保持问项与目标的对应关系。"
    "有依据时从字段允许的取值中作答。无法判断时，仅在字段允许的情况下返回 "
    "unknown 并说明原因。禁止 unknown 且无依据时省略该字段。"
    "仅报告观察事实，不猜测取值或输出规则裁决。"
)


class ObservationPreviewInput(StrictModel):
    ref: AssetVersionRef
    draft_fields: Annotated[list[OutputFieldDefinition], Field(min_length=1)] | None = (
        None
    )
    draft_prompt: dict[str, JsonValue] | None = None
    draft_definition: str | None = None
    draft_observation: ObservationQuestionV1 | None = None


class ObservationLine(StrictModel):
    field_key: str
    enum_values: list[str]
    criterion: str
    criterion_source: Literal["field_description", "observation_definition", "empty"]
    text: str


class ObservationSnippet(StrictModel):
    guidance: list[str]
    diagnostics: list[GuidanceDiagnostic] = Field(default_factory=list)
    lines: list[ObservationLine]
    text: str
    character_count: int
    count_unit: Literal["unicode_code_points"] = "unicode_code_points"


class ObservationContract(StrictModel):
    ref: AssetVersionRef
    name: str
    description: str
    observation_definition: str
    structured_prompt: dict[str, JsonValue]
    output_fields: list[OutputFieldDefinition]
    single_answer: ObservationQuestionV1 | None = None


class ObservationWorkingCopy(StrictModel):
    baseline_ref: AssetVersionRef
    output_fields: list[OutputFieldDefinition] | None
    structured_prompt: dict[str, JsonValue] | None
    observation_definition: str | None = None
    single_answer: ObservationQuestionV1 | None = None


class ObservationPreview(StrictModel):
    snippet: ObservationSnippet
    contract: ObservationContract
    working_copy: ObservationWorkingCopy | None = None
    model_definition: ModelObservationQuestion | None = None


class ObservationPreviewGroup(StrictModel):
    question_ref: AssetVersionRef
    question_index: int
    first_line: int
    line_count: int
    guidance: list[str]
    diagnostics: list[GuidanceDiagnostic] = Field(default_factory=list)
    short_key: str | None = None


class SceneObservationPreview(StrictModel):
    bundle_hash: str
    system_prompt: str
    text: str
    lines: list[ObservationLine]
    question_groups: list[ObservationPreviewGroup]
    character_count: int
    count_unit: Literal["unicode_code_points"] = "unicode_code_points"
    coordinate_catalog: dict[str, ModelObservationQuestion] | None = None


CriterionSource: TypeAlias = Literal[
    "field_description", "observation_definition", "empty"
]


def _lines(
    fields: Sequence[OutputFieldDefinition | CompiledQuestionField],
    observation_definition: str,
) -> list[ObservationLine]:
    rows = []
    for field in sorted(fields, key=lambda f: f.field_key):
        field_type = (
            field.data_type
            if isinstance(field, OutputFieldDefinition)
            else field.value_type
        )
        enum_values = (
            sorted(field_type.values) if isinstance(field_type, EnumType) else []
        )
        if isinstance(field_type, EnumType):
            values = [f"「{value}」" for value in enum_values]
        elif field_type.kind == "boolean":
            values = ["true", "false"]
        else:
            values = [field_type.kind]
        if field.nullable:
            values.append("null")
        if field.unknown_allowed:
            values.append("status=unknown")
        description = " ".join(field.description.strip().splitlines())
        definition = observation_definition.strip()
        source: CriterionSource
        if description:
            criterion, source, rendered = description, "field_description", description
        elif definition:
            criterion = definition
            source, rendered = "observation_definition", "沿用题级观察定义"
        else:
            criterion, source, rendered = "", "empty", ""
        domain = " / ".join(values)
        rows.append(
            ObservationLine(
                field_key=field.field_key,
                enum_values=enum_values,
                criterion=criterion,
                criterion_source=source,
                text=f"- {field.field_key} [{domain}]: {rendered}",
            )
        )
    return rows


def observation_snippet(
    question: QuestionDefinition,
    fields: list[OutputFieldDefinition] | None = None,
    draft_prompt: dict[str, JsonValue] | None = None,
    draft_definition: str | None = None,
) -> ObservationSnippet:
    if question.single_answer is not None:
        return _single_answer_snippet(question.single_answer)
    definition = (
        question.observation_definition
        if draft_definition is None
        else draft_definition
    )
    lines = _lines(
        question.output_fields if fields is None else fields,
        definition,
    )
    guidance = observation_guidance(
        definition,
        question.structured_prompt if draft_prompt is None else draft_prompt,
    )
    text = "\n".join([*guidance.texts, *(line.text for line in lines)])
    return ObservationSnippet(
        guidance=guidance.texts,
        diagnostics=guidance.diagnostics,
        lines=lines,
        text=text,
        character_count=len(text),
    )


def _single_answer_snippet(observation: ObservationQuestionV1) -> ObservationSnippet:
    text = model_json(observation.model_definition().model_dump())
    return ObservationSnippet(
        guidance=[], lines=[], text=text, character_count=len(text)
    )


def observation_preview(
    question: QuestionDefinition,
    draft_fields: list[OutputFieldDefinition] | None,
    draft_prompt: dict[str, JsonValue] | None,
    draft_definition: str | None = None,
    draft_observation: ObservationQuestionV1 | None = None,
) -> ObservationPreview:
    contract = ObservationContract(
        ref=question.asset_ref,
        name=question.name,
        description=question.description,
        observation_definition=question.observation_definition,
        structured_prompt=question.structured_prompt,
        output_fields=question.output_fields,
        single_answer=question.single_answer,
    )
    working_copy = None
    if (
        draft_fields is not None
        or draft_prompt is not None
        or draft_definition is not None
        or draft_observation is not None
    ):
        working_copy = ObservationWorkingCopy(
            baseline_ref=question.asset_ref,
            output_fields=draft_fields,
            structured_prompt=draft_prompt,
            observation_definition=draft_definition,
            single_answer=draft_observation,
        )
    definition = draft_observation or question.single_answer
    return ObservationPreview(
        snippet=_single_answer_snippet(draft_observation)
        if draft_observation is not None
        else observation_snippet(
            question, draft_fields, draft_prompt, draft_definition
        ),
        contract=contract,
        working_copy=working_copy,
        model_definition=definition.model_definition() if definition else None,
    )


def scene_observation_preview(
    snapshot: DeclarativeSnapshot, bundle: CompiledBundle
) -> SceneObservationPreview:
    questions = {
        asset.asset_ref: asset
        for asset in snapshot.assets
        if isinstance(asset, QuestionDefinition)
    }
    manifest = bundle.engineering_manifest
    compiled = bundle.n04_plan.question_catalog
    if isinstance(manifest, GraphEngineeringManifest) and isinstance(
        manifest.graph.execution_config, CompactExecutionConfig
    ):
        owners = compiled.coordinate_questions()
        if any(owner.ref not in questions for owner in owners.values()):
            raise ValueError("compiled question is absent from its exact snapshot")
        directory = {key: owner.definition for key, owner in owners.items()}
        text = stable_observation_prefix(directory)
        return SceneObservationPreview(
            bundle_hash=bundle.bundle_hash,
            system_prompt=OBSERVATION_SYSTEM_TEXT,
            text=text,
            lines=[],
            character_count=len(text),
            coordinate_catalog={
                key: item.model_definition() for key, item in directory.items()
            },
            question_groups=[
                ObservationPreviewGroup(
                    question_ref=entry.question_ref,
                    question_index=entry.question_index,
                    short_key=entry.short_key,
                    first_line=0,
                    line_count=0,
                    guidance=[],
                )
                for entry in compiled.entries
            ],
        )
    lines: list[ObservationLine] = []
    groups = []
    parts = [_SYSTEM]
    for entry in compiled.entries:
        declaration = questions.get(entry.question_ref)
        if declaration is None:
            raise ValueError("compiled question is absent from its exact snapshot")
        guidance = observation_guidance(
            entry.observation_definition, entry.prompt_template
        )
        question_lines = _lines(entry.output_fields, entry.observation_definition)
        parts.extend(guidance.texts)
        parts.extend(line.text for line in question_lines)
        groups.append(
            ObservationPreviewGroup(
                question_ref=entry.question_ref,
                question_index=entry.question_index,
                first_line=len(lines),
                line_count=len(question_lines),
                guidance=guidance.texts,
                diagnostics=guidance.diagnostics,
            )
        )
        lines.extend(question_lines)
    text = "\n".join(parts)
    return SceneObservationPreview(
        bundle_hash=bundle.bundle_hash,
        system_prompt=_SYSTEM,
        text=text,
        lines=lines,
        question_groups=groups,
        character_count=len(text),
    )
