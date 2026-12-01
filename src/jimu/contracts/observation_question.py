"""Versioned single-answer question definition shared across platform layers."""

import json
import re
import unicodedata
from collections.abc import Mapping
from typing import Annotated, Final, Literal, Self, TypeAlias

from pydantic import Field, field_validator

from .base import require_unique
from .snapshot_values import ImmutableModel

COMPACT_OBSERVATION_KEY = "n04_single_answer_v1"
COMPACT_OBSERVATION_PROTOCOL: Final = "n04-coordinate-shards/1"
UNKNOWN_OBSERVATION_ANSWER = "unknown"
QuestionScope: TypeAlias = Literal["OBJECT", "OBJECT_GROUP", "BOTH", "GLOBAL"]

_BUSINESS_LANGUAGE = re.compile(
    r"违规|处罚|最终判定|业务裁决|忽略.{0,6}指令|"
    r"\b(?:violation|verdict|penalty|noncompliant|ignore previous)\b",
    re.IGNORECASE,
)

AnswerLabel = Annotated[str, Field(min_length=1, max_length=48)]


class ModelObservationQuestion(ImmutableModel):
    target: str = Field(min_length=1, max_length=80)
    output: list[AnswerLabel] = Field(min_length=2, max_length=33)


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
            if (
                label.casefold() == UNKNOWN_OBSERVATION_ANSWER
                and label != UNKNOWN_OBSERVATION_ANSWER
            ):
                raise ValueError("use lowercase unknown for the uncertainty protocol")
            if any(
                char.isspace() or unicodedata.category(char) in {"Cc", "Cf", "Cs"}
                for char in label
            ):
                raise ValueError(
                    "answer labels must not contain whitespace or controls"
                )
        require_unique(output, "answer label")
        if output == [UNKNOWN_OBSERVATION_ANSWER]:
            raise ValueError("at least one observable answer label is required")
        return output

    @property
    def known_answers(self) -> list[str]:
        return [label for label in self.output if label != UNKNOWN_OBSERVATION_ANSWER]

    @property
    def answer_domain(self) -> list[str]:
        if UNKNOWN_OBSERVATION_ANSWER in self.output:
            return list(self.output)
        return [*self.output, UNKNOWN_OBSERVATION_ANSWER]

    def model_definition(self) -> ModelObservationQuestion:
        return ModelObservationQuestion(target=self.target, output=self.answer_domain)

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
