"""Workbench projections for observation criteria, independent of the N04 renderer."""

from collections.abc import Sequence
from typing import Annotated, Literal

from pydantic import Field, JsonValue

from jimu.contracts import (
    AssetVersionRef,
    CompiledBundle,
    CompiledQuestionField,
    StrictModel,
)
from jimu.contracts.wp_a1_types import EnumType
from jimu.control_plane.assets import OutputFieldDefinition, QuestionDefinition
from jimu.control_plane.snapshot import DeclarativeSnapshot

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


class ObservationLine(StrictModel):
    field_key: str
    enum_values: list[str]
    criterion: str
    text: str


class ObservationSnippet(StrictModel):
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


class ObservationPreview(StrictModel):
    snippet: ObservationSnippet
    contract: ObservationContract


class ObservationPreviewGroup(StrictModel):
    question_ref: AssetVersionRef
    question_index: int
    first_line: int
    line_count: int


class SceneObservationPreview(StrictModel):
    bundle_hash: str
    system_prompt: str
    lines: list[ObservationLine]
    question_groups: list[ObservationPreviewGroup]
    character_count: int
    count_unit: Literal["unicode_code_points"] = "unicode_code_points"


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
        criterion = " ".join(field.description.strip().splitlines()) or " ".join(
            observation_definition.strip().splitlines()
        )
        domain = " / ".join(values)
        rows.append(
            ObservationLine(
                field_key=field.field_key,
                enum_values=enum_values,
                criterion=criterion,
                text=f"- {field.field_key} [{domain}]: {criterion}",
            )
        )
    return rows


def observation_snippet(
    question: QuestionDefinition, fields: list[OutputFieldDefinition] | None = None
) -> ObservationSnippet:
    lines = _lines(
        question.output_fields if fields is None else fields,
        question.observation_definition,
    )
    text = "\n".join(line.text for line in lines)
    return ObservationSnippet(lines=lines, text=text, character_count=len(text))


def observation_preview(
    question: QuestionDefinition, draft_fields: list[OutputFieldDefinition] | None
) -> ObservationPreview:
    fields = question.output_fields if draft_fields is None else draft_fields
    contract = ObservationContract(
        ref=question.asset_ref,
        name=question.name,
        description=question.description,
        observation_definition=question.observation_definition,
        structured_prompt=question.structured_prompt,
        output_fields=fields,
    )
    return ObservationPreview(
        snippet=observation_snippet(question, fields),
        contract=contract,
    )


def scene_observation_preview(
    snapshot: DeclarativeSnapshot, bundle: CompiledBundle
) -> SceneObservationPreview:
    questions = {
        asset.asset_ref: asset
        for asset in snapshot.assets
        if isinstance(asset, QuestionDefinition)
    }
    lines: list[ObservationLine] = []
    groups = []
    for entry in bundle.n04_plan.question_catalog.entries:
        declaration = questions.get(entry.question_ref)
        if declaration is None:
            raise ValueError("compiled question is absent from its exact snapshot")
        question_lines = _lines(entry.output_fields, declaration.observation_definition)
        groups.append(
            ObservationPreviewGroup(
                question_ref=entry.question_ref,
                question_index=entry.question_index,
                first_line=len(lines),
                line_count=len(question_lines),
            )
        )
        lines.extend(question_lines)
    text = "\n".join([_SYSTEM, *(line.text for line in lines)])
    return SceneObservationPreview(
        bundle_hash=bundle.bundle_hash,
        system_prompt=_SYSTEM,
        lines=lines,
        question_groups=groups,
        character_count=len(text),
    )
