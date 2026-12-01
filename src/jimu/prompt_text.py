"""Model-independent selection of authored observation instructions."""

from collections.abc import Mapping
from typing import Literal

from pydantic import JsonValue

from jimu.contracts import AssetVersionRef, StrictModel

_BUSINESS_KEYS = (
    "task",
    "instruction",
    "instructions",
    "inspection_criteria",
    "sections",
    "uncertainty",
    "text",
)
_MANAGEMENT_KEYS = frozenset(
    {
        "id",
        "asset_id",
        "asset_ref",
        "question_id",
        "question_ref",
        "version",
        "content_hash",
        "hash",
        "name",
        "title",
        "label",
        "description",
        "summary",
        "metadata",
        "owner",
        "lifecycle_status",
        "updated_at",
        "audit_log",
        "editor_notes",
        "internal_only",
        "purpose",
        "component_refs",
    }
)


class GuidanceDiagnostic(StrictModel):
    path: str
    code: Literal["unmapped_member", "invalid_shape"]


class ObservationGuidance(StrictModel):
    texts: list[str]
    diagnostics: list[GuidanceDiagnostic]


class ObservationPromptError(ValueError):
    def __init__(
        self,
        ref: AssetVersionRef,
        diagnostics: list[GuidanceDiagnostic],
        *,
        question_index: int | None = None,
    ) -> None:
        index = "" if question_index is None else f" (question_index={question_index})"
        self.details = [
            f"{ref.asset_id}@{ref.version}{index}: {issue.path} ({issue.code})"
            for issue in diagnostics
        ]
        super().__init__("; ".join(self.details))


def _pointer(parent: str, key: str) -> str:
    return parent + "/" + key.replace("~", "~0").replace("/", "~1")


def observation_guidance(
    observation_definition: str,
    prompt: Mapping[str, JsonValue],
) -> ObservationGuidance:
    texts = [observation_definition]
    diagnostics = [
        GuidanceDiagnostic(path=_pointer("", key), code="unmapped_member")
        for key in sorted(prompt)
        if key not in _BUSINESS_KEYS and key not in _MANAGEMENT_KEYS
    ]

    def add_text(value: JsonValue, path: str) -> None:
        if isinstance(value, str):
            texts.append(value)
        else:
            diagnostics.append(GuidanceDiagnostic(path=path, code="invalid_shape"))

    for key in _BUSINESS_KEYS:
        if key not in prompt:
            continue
        value = prompt[key]
        path = _pointer("", key)
        items = (
            [(_pointer(path, str(index)), item) for index, item in enumerate(value)]
            if isinstance(value, list)
            else [(path, value)]
        )
        for location, item in items:
            if key == "sections" and isinstance(item, dict):
                diagnostics.extend(
                    GuidanceDiagnostic(
                        path=_pointer(location, member), code="unmapped_member"
                    )
                    for member in sorted(item)
                    if member != "text" and member not in _MANAGEMENT_KEYS
                )
                add_text(item.get("text"), _pointer(location, "text"))
            else:
                add_text(item, location)
    return ObservationGuidance(
        texts=list(dict.fromkeys(text.strip() for text in texts if text.strip())),
        diagnostics=sorted(diagnostics, key=lambda issue: issue.path),
    )
