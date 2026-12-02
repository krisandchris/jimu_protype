"""Project known model input without inventing image bytes or deployment settings."""

import sys

from jimu.contracts import CompiledQuestionEntry
from jimu.contracts.adapter_io import ObservationInput
from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.observation_question import model_json
from jimu.contracts.observation_shards import (
    CompactObservationInput,
    stable_observation_prefix,
)

from .coordinate_observation import guided_schema
from .observation_renderer import _wire_field, _wire_guidance


def coordinate_preview(body: CompactObservationInput) -> dict[str, object]:
    return {
        "messages": [
            {
                "role": "system",
                "content": stable_observation_prefix(
                    {key: row.definition for key, row in body.catalog.items()}
                ),
            },
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": None}},
                    {
                        "type": "text",
                        "text": model_json(
                            [
                                owner.wire.model_dump(mode="json")
                                for owner in body.shard.owners
                            ]
                        ),
                    },
                ],
            },
        ],
        "structured_outputs": {"json": guided_schema(body)},
    }


def historical_preview(body: ObservationInput, version: str) -> dict[str, object]:
    issued = {task.question_index for task in body.tasks}
    questions = [q for q in body.question_catalog.entries if q.question_index in issued]
    return _historical_messages(
        questions,
        version,
        tasks=[
            {"target_index": t.target_index, "question_index": t.question_index}
            for t in body.tasks
        ],
        marks=[
            {
                "target_index": mark.target.target_ref_index,
                "label": mark.label,
                "bbox": mark.bbox,
                "members": mark.members,
            }
            for mark in body.visual.marks
        ],
    )


def historical_question_preview(
    question: CompiledQuestionEntry, version: str
) -> dict[str, object]:
    return _historical_messages([question], version, tasks=[], marks=[])


def _historical_messages(
    questions: list[CompiledQuestionEntry],
    version: str,
    *,
    tasks: list[dict[str, object]],
    marks: list[dict[str, object]],
) -> dict[str, object]:
    projection: dict[str, object] = {"tasks": tasks, "marks": marks}
    if version == "1":
        projection.update(questions=questions, prompt_assets=[])
    else:
        projection.update(
            questions=[
                {
                    "question_index": q.question_index,
                    "guidance": _wire_guidance(
                        q.question_ref,
                        q.observation_definition,
                        q.prompt_template,
                        question_index=q.question_index,
                    ),
                    "output_fields": [_wire_field(field) for field in q.output_fields],
                }
                for q in questions
            ],
            guidance=[],
        )
    return {
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": None}},
                    {"type": "image_url", "image_url": {"url": None}},
                    {
                        "type": "text",
                        "text": (
                            "第一张是原始图像，第二张是同尺寸同坐标的标注图。根据标注编号逐项观察原图，"
                            "仅对下发的 (target_index, question_index) 回答已定义字段。"
                            "返回含 results 数组的 JSON。"
                            "每项含 target_index、question_index、fields。"
                            "fields 每项含 field_key、status。"
                            "有依据时用 known，给出符合字段约束的 value。"
                            "字段约束优先于任务提示里的通用指引。"
                            "逐字段遵循 output_fields 的 unknown_allowed："
                            "无法判断且允许 unknown 时，"
                            "用 unknown 并给出 reason。"
                            "禁止 unknown 且无依据时省略字段，由运行端判定缺失。"
                            "不要猜测 value、用 null 代替未知或输出规则裁决。\n"
                        )
                        + canonical_bytes(projection).decode(),
                    },
                ],
            }
        ],
        "response_format": {"type": "json_object"},
    }


if __name__ == "__main__":
    from pydantic import TypeAdapter

    raw = sys.stdin.buffer.read()
    if sys.argv[1:] in (["draft", "1"], ["draft", "2"]):
        sys.stdout.write(
            model_json(
                historical_question_preview(
                    CompiledQuestionEntry.model_validate_json(raw), sys.argv[2]
                )
            )
        )
    elif sys.argv[1:] in (["1"], ["2"]):
        sys.stdout.write(
            model_json(
                historical_preview(
                    ObservationInput.model_validate_json(raw), sys.argv[1]
                )
            )
        )
    else:
        inputs = TypeAdapter(list[CompactObservationInput]).validate_json(raw)
        sys.stdout.write(model_json([coordinate_preview(body) for body in inputs]))
