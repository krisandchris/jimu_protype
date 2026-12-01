"""Physical N04 rendering for the two-image vLLM chat protocol."""

import base64
import json
import struct
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import Field, JsonValue, field_validator

from jimu.contracts import AssetVersionRef, LogicalNodeRequest, RenderedRequest
from jimu.contracts.adapter_io import ObservationInput
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.compiled_plans import CompiledQuestionField
from jimu.contracts.snapshot_values import CanonicalSnapshotModel, Digest, Identifier
from jimu.prompt_text import ObservationPromptError, observation_guidance

from .physical import ObservationEncoding, PhysicalArchive, byte_digest

WORKER = Path(__file__).with_name("raster_worker.py")
ObservationWireVersion = Literal["1", "2"]
# Source pins used to issue V1 bindings in feac98a. The V1 projection
# and request bytes retain that identity. V2 locks the active sources.
_V1_RENDERER_SOURCE = (
    "sha256:eb5aa93a2a0704c72df5c8945213f0c33ac4774e082857fad7d0b9c4ec3026b2"
)
_V1_GUIDANCE_SOURCE = (
    "sha256:28bab68137ff3d00fb2bdda89dcd4da1fd785b81af052a0f7385355f2273690d"
)


class ChatSettings(CanonicalSnapshotModel):
    model: Identifier
    max_tokens: int = Field(gt=0)
    allowed_image_digests: list[Digest] | None = None
    observation_prompt_refs: list[AssetVersionRef] = Field(default_factory=list)

    @field_validator("observation_prompt_refs")
    @classmethod
    def order_prompt_refs(cls, refs: list[AssetVersionRef]) -> list[AssetVersionRef]:
        if len({r.asset_id for r in refs}) != len(refs):
            raise ValueError("ambiguous N04 prompt revision")
        return sorted(refs, key=lambda ref: ref.asset_id)


class ObservationRenderer:
    def __init__(
        self,
        settings: ChatSettings,
        archive: PhysicalArchive,
        *,
        raster_python: Path,
        wire_version: ObservationWireVersion = "2",
    ) -> None:
        if wire_version not in ("1", "2"):
            raise ValueError("unknown N04 wire version")
        self.settings = revalidate(ChatSettings, settings)
        self.archive = archive
        self.raster_python = raster_python.resolve(strict=True)
        raster_id = json.loads(self._worker("fingerprint", b""))
        if wire_version == "1":
            renderer_source, guidance_source = _V1_RENDERER_SOURCE, _V1_GUIDANCE_SOURCE
        else:
            renderer_source = byte_digest(Path(__file__).read_bytes())
            guidance_source = byte_digest(
                Path(__file__).parents[1].joinpath("jimu/prompt_text.py").read_bytes()
            )
        self._revision = AssetVersionRef(
            asset_id="n04-vllm-double-png",
            version=wire_version,
            content_hash=digest(
                {
                    "raster": raster_id,
                    "settings": self.settings,
                    "renderer_source": renderer_source,
                    "guidance_source": guidance_source,
                }
            ),
        )

    def _worker(self, action: str, data: bytes) -> bytes:
        return subprocess.run(
            [str(self.raster_python), "-I", str(WORKER), action],
            input=data,
            capture_output=True,
            check=True,
            timeout=60,
        ).stdout

    @property
    def revision(self) -> AssetVersionRef:
        return self._revision

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        body = req.payload
        if not isinstance(body, ObservationInput):
            raise ValueError("observation renderer requires N04 input")
        if (
            self.settings.allowed_image_digests is not None
            and req.image.image_input_digest not in self.settings.allowed_image_digests
        ):
            raise ValueError("source image is outside the remote deployment scope")
        prompts = {p.asset_ref.asset_id: p for p in req.prompts}
        selected = []
        for ref in self.settings.observation_prompt_refs:
            prompt = prompts.get(ref.asset_id)
            if (
                prompt is None
                or prompt.asset_ref != ref
                or prompt.prompt.get("purpose") != "n04_observation"
            ):
                raise ValueError("N04 prompt purpose or exact revision mismatch")
            selected.append(prompt)
        original = base64.b64decode(req.image.content_base64, validate=True)
        if (
            original[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
            or len(original) < 24
            or struct.unpack(">II", original[16:24])
            != (body.visual.width, body.visual.height)
        ):
            raise ValueError("original PNG must match the sealed SoM dimensions")
        svg = body.visual.overlay_svg.encode()
        marked = self._worker(
            "render", len(original).to_bytes(8, "big") + original + svg
        )
        if marked[:24] != original[:24]:
            raise ValueError("marked PNG dimensions differ from original PNG")
        source_ref, svg_ref = self.archive.put(original), self.archive.put(svg)
        if (source_ref, svg_ref) != (
            req.image.image_input_digest,
            body.visual.artifact_ref,
        ):
            raise ValueError("source or overlay differs from its locked content")
        marked_ref = self.archive.put(marked)
        issued = {t.question_index for t in body.tasks}
        questions = [
            q for q in body.question_catalog.entries if q.question_index in issued
        ]
        projection = {
            "tasks": [
                {"target_index": t.target_index, "question_index": t.question_index}
                for t in body.tasks
            ],
            "marks": [
                {
                    "target_index": mark.target.target_ref_index,
                    "label": mark.label,
                    "bbox": mark.bbox,
                    "members": mark.members,
                }
                for mark in body.visual.marks
            ],
        }
        if self.revision.version == "1":
            projection.update(questions=questions, prompt_assets=selected)
        else:
            projection.update(
                questions=[
                    {
                        "question_index": question.question_index,
                        "guidance": _wire_guidance(
                            question.question_ref,
                            question.observation_definition,
                            question.prompt_template,
                            question_index=question.question_index,
                        ),
                        "output_fields": [
                            _wire_field(field) for field in question.output_fields
                        ],
                    }
                    for question in questions
                ],
                guidance=list(
                    dict.fromkeys(
                        text
                        for prompt in selected
                        for text in _wire_guidance(prompt.asset_ref, "", prompt.prompt)
                    )
                ),
            )
        instruction = (
            "第一张是原始图像，第二张是同尺寸同坐标的标注图。根据标注编号逐项观察原图，"
            "仅对下发的 (target_index, question_index) 回答已定义字段。"
            "返回含 results 数组的 JSON。"
            "每项含 target_index、question_index、fields。"
            "fields 每项含 field_key、status。"
            "有依据时用 known，给出符合字段约束的 value。"
            "字段约束优先于任务提示里的通用指引。"
            "逐字段遵循 output_fields 的 unknown_allowed：无法判断且允许 unknown 时，"
            "用 unknown 并给出 reason。"
            "禁止 unknown 且无依据时省略字段，由运行端判定缺失。"
            "不要猜测 value、用 null 代替未知或输出规则裁决。\n"
        ) + canonical_bytes(projection).decode()
        content = [
            {
                "type": "image_url",
                "image_url": {"url": "data:image/png;base64," + encoded},
            }
            for encoded in (req.image.content_base64, base64.b64encode(marked).decode())
        ]
        wire = canonical_bytes(
            {
                "model": self.settings.model,
                "max_tokens": self.settings.max_tokens,
                "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False},
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            *content,
                            {"type": "text", "text": instruction},
                        ],
                    }
                ],
            }
        )
        logical = digest(req)
        physical = ObservationEncoding(
            logical_request_digest=logical,
            renderer_ref=self.revision,
            source_image=source_ref,
            som_svg=svg_ref,
            marked_png=marked_ref,
            request_digest=self.archive.put(wire),
            request_bytes=len(wire),
            attachment_bytes=[len(original), len(marked)],
        )
        self.archive.save_encoding(physical)
        return RenderedRequest(
            logical_request_digest=logical,
            renderer_ref=self.revision,
            text=wire.decode(),
        )


def _wire_guidance(
    ref: AssetVersionRef,
    definition: str,
    prompt: Mapping[str, JsonValue],
    *,
    question_index: int | None = None,
) -> list[str]:
    guidance = observation_guidance(definition, prompt)
    if guidance.diagnostics:
        raise ObservationPromptError(
            ref, guidance.diagnostics, question_index=question_index
        )
    return guidance.texts


def _wire_field(field: CompiledQuestionField) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = field.model_dump(
        mode="json", exclude={"name", "nested_fields"}
    )
    result["nested_fields"] = [_wire_field(child) for child in field.nested_fields]
    return result
