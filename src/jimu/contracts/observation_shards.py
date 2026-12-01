"""Strict model wire and archived ownership for the coordinate N04 protocol."""

import unicodedata
from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import Field, PositiveInt, field_validator, model_validator

from .base import (
    AssetVersionRef,
    NonNegativeInt,
    StrictModel,
    TargetKind,
    require_unique,
)
from .observation_question import (
    ObservationQuestionV1,
    model_json,
)
from .snapshot_values import Digest, Identifier, ImmutableModel

QuestionKey = Annotated[str, Field(pattern=r"^Q[0-9]{6,}$")]
Coordinate = Annotated[int, Field(ge=0, le=1000)]
CoordinateBox = tuple[Coordinate, Coordinate, Coordinate, Coordinate]

OBSERVATION_SYSTEM_TEXT = (
    "你是视觉观察员，只报告画面事实。每个 box 是原图 0–1000 坐标的 "
    "[x1,y1,x2,y2]；只在对应框内取证，不跨框借用其他对象的线索。"
    "box 为 null 时观察完整原图。依下发 i 和 q 顺序完整回答，每对只答一次。"
    "先用 evidence 描述可见依据或无法判断的原因，再给 answer。"
    "有据时从对应题的 output 选择一项，无法确定时用 unknown。"
    "返回 results，每项依次为 i、q、evidence、answer。"
)


def stable_observation_prefix(catalog: Mapping[str, ObservationQuestionV1]) -> str:
    directory = {
        key: item.model_definition().model_dump()
        for key, item in sorted(catalog.items())
    }
    return OBSERVATION_SYSTEM_TEXT + "\n" + model_json(directory)


class ObservationWireTask(StrictModel):
    i: NonNegativeInt
    box: CoordinateBox | None
    q: Annotated[tuple[QuestionKey, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def validate_coordinates(self) -> Self:
        if (self.i == 0) != (self.box is None):
            raise ValueError(
                "i=0 is reserved for the full image and requires a null box"
            )
        if self.box:
            x1, y1, x2, y2 = self.box
            if x1 >= x2 or y1 >= y2:
                raise ValueError("observation box must have positive area")
        if list(self.q) != sorted(set(self.q)):
            raise ValueError("question keys must be ordered and unique")
        return self


class ObservationWireAnswer(StrictModel):
    i: NonNegativeInt
    q: QuestionKey
    evidence: str = Field(min_length=1, max_length=512)
    answer: str = Field(min_length=1, max_length=48)

    @field_validator("evidence")
    @classmethod
    def visible_evidence(cls, value: str) -> str:
        categories = [(char, unicodedata.category(char)) for char in value]
        invisible_fillers = "\u115f\u1160\u2800\u3164\uffa0"
        if any(category in {"Cc", "Cs"} for _, category in categories) or not any(
            category[0] in "LNPS" and char not in invisible_fillers
            for char, category in categories
        ):
            raise ValueError("evidence requires visible text without controls")
        return value


class ObservationShardWire(ImmutableModel):
    results: list[ObservationWireAnswer] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_answers(self) -> Self:
        require_unique(((row.i, row.q) for row in self.results), "observation answer")
        return self


class ObservationOwner(ImmutableModel):
    i: NonNegativeInt
    target_instance_id: Identifier | None
    target_kind: TargetKind | Literal["GLOBAL"]
    box: CoordinateBox | None
    q: Annotated[tuple[QuestionKey, ...], Field(min_length=1)]

    @property
    def wire(self) -> ObservationWireTask:
        return ObservationWireTask(i=self.i, box=self.box, q=self.q)

    @model_validator(mode="after")
    def identity(self) -> Self:
        if (self.i == 0) != (self.target_kind == "GLOBAL") or (self.i == 0) != (
            self.target_instance_id is None
        ):
            raise ValueError("observation owner scope mismatch")
        self.wire
        return self


class ObservationQuestionOwner(ImmutableModel):
    ref: AssetVersionRef
    field_key: Identifier
    definition: ObservationQuestionV1


class ObservationShardPlan(ImmutableModel):
    ordinal: NonNegativeInt
    owners: list[ObservationOwner] = Field(min_length=1)

    @model_validator(mode="after")
    def owner_order(self) -> Self:
        if [row.i for row in self.owners] != sorted({row.i for row in self.owners}):
            raise ValueError("target indices must be ordered and unique")
        require_unique((row.target_instance_id for row in self.owners), "target owner")
        return self

    @property
    def pairs(self) -> list[tuple[int, str]]:
        return [(owner.i, q) for owner in self.owners for q in owner.q]


class CompactObservationInput(ImmutableModel):
    stage: Literal["n04"] = "n04"
    protocol: Literal["n04-coordinate-shards/1"] = "n04-coordinate-shards/1"
    plan_digest: Digest
    catalog_digest: Digest
    catalog: dict[QuestionKey, ObservationQuestionOwner]
    shard: ObservationShardPlan

    @model_validator(mode="after")
    def known_questions(self) -> Self:
        require_unique((row.ref for row in self.catalog.values()), "question owner")
        require_unique(
            (row.ref.asset_id for row in self.catalog.values()), "question ID"
        )
        if not {q for _, q in self.shard.pairs} <= self.catalog.keys():
            raise ValueError("task references unknown model question key")
        return self

    def answer_domain(self, q: str) -> list[str]:
        return self.catalog[q].definition.answer_domain


class ObservationShardAttempt(ImmutableModel):
    attempt_id: Identifier
    index: PositiveInt
    logical_request_digest: Digest
    raw_response_ref: Digest | None
    issue: Identifier | None
    retryable: bool

    @model_validator(mode="after")
    def outcome(self) -> Self:
        if self.issue is None and (self.raw_response_ref is None or self.retryable):
            raise ValueError("successful shard requires admitted raw response")
        return self
