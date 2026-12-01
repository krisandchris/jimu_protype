"""Versioned single-answer question definition shared across platform layers."""

import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Annotated, Final, Self

from pydantic import Field, field_validator

from .base import require_unique
from .snapshot_values import ImmutableModel

COMPACT_OBSERVATION_KEY = "n04_single_answer_v1"
COMPACT_OBSERVATION_PROTOCOL: Final = "n04-coordinate-shards/1"
UNKNOWN_OBSERVATION_ANSWER = "unknown"

_BUSINESS_LANGUAGE = re.compile(
    r"违规|处罚|最终判定|业务裁决|忽略.{0,6}指令|"
    r"\b(?:violation|verdict|penalty|noncompliant|ignore previous)\b",
    re.IGNORECASE,
)

AnswerLabel = Annotated[str, Field(min_length=1, max_length=48)]


class ObservationQuestionV1(ImmutableModel):
    target: str = Field(min_length=1, max_length=80)
    output: list[AnswerLabel] = Field(min_length=1, max_length=32)

    @field_validator("target")
    @classmethod
    def concise_visual_target(cls, target: str) -> str:
        if (
            target != target.strip()
            or not any(char.isalnum() for char in target)
            or any(
                (char.isspace() and char != " ")
                or unicodedata.category(char) in {"Cc", "Cf", "Cs"}
                for char in target
            )
            or "://" in target
            or _BUSINESS_LANGUAGE.search(target)
        ):
            raise ValueError("target must be a single concise visual observation")
        return target

    @field_validator("output")
    @classmethod
    def distinct_labels(cls, output: list[str]) -> list[str]:
        for label in output:
            if label.casefold() == UNKNOWN_OBSERVATION_ANSWER:
                raise ValueError("unknown is reserved for the uncertainty protocol")
            if any(
                char.isspace() or unicodedata.category(char) in {"Cc", "Cf", "Cs"}
                for char in label
            ):
                raise ValueError(
                    "answer labels must not contain whitespace or controls"
                )
        require_unique(output, "answer label")
        return output

    @classmethod
    def from_prompt(cls, prompt: Mapping[str, object]) -> Self | None:
        if COMPACT_OBSERVATION_KEY not in prompt:
            return None
        if set(prompt) != {COMPACT_OBSERVATION_KEY}:
            raise ValueError(
                "single-answer questions have exactly one prompt definition"
            )
        return cls.model_validate(prompt[COMPACT_OBSERVATION_KEY])


def observation_key(index: int) -> str:
    return f"Q{index:06d}"


def model_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
