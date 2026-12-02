"""Exact datasets for offline execution of signed observation rules."""

from typing import Self

from pydantic import Field, TypeAdapter, model_validator

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.base import TargetKind
from jimu.contracts.canonical import digest

from .evaluation_reports import DatasetDescription, EvaluationSelection
from .offline_gate import Label


class ReplayScope(StrictModel):
    subject_ref: AssetVersionRef
    target_kind: TargetKind


class ReplayAnswer(StrictModel):
    question_ref: AssetVersionRef
    field_key: str
    value: bool | str | None


class ReplaySample(StrictModel):
    image_execution_id: str = Field(min_length=1)
    target_instance_id: str = Field(min_length=1)
    answers: list[ReplayAnswer]
    sample_id: str = Field(min_length=1)
    expected: Label
    observation_source: str = Field(min_length=1)
    label_source: str = Field(min_length=1)


class ScopedReplaySample(ReplaySample, ReplayScope):
    """An observed target and its actual scope travel together."""


class _ReplayDataset(StrictModel):
    dataset_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    name: str = Field(min_length=1)
    source: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    rule_ref: AssetVersionRef

    def observations(self) -> list[tuple[ReplayScope, ReplaySample]]:
        raise NotImplementedError

    @model_validator(mode="after")
    def check_samples(self) -> Self:
        samples = [sample for _, sample in self.observations()]
        if len({s.sample_id for s in samples}) != len(samples):
            raise ValueError("duplicate replay sample ID")
        if len({(s.image_execution_id, s.target_instance_id) for s in samples}) != len(
            samples
        ):
            raise ValueError("duplicate replay image and target")
        if not self.source.strip() or any(
            not s.observation_source.strip() or not s.label_source.strip()
            for s in samples
        ):
            raise ValueError("sample requires observation and label provenance")
        return self

    @property
    def dataset(self) -> DatasetDescription:
        return DatasetDescription(
            ref=AssetVersionRef(
                asset_id=self.dataset_id,
                version=self.version,
                content_hash=digest(self),
            ),
            name=self.name,
            source=self.source,
            scope=self.scope,
        )

    @property
    def selection(self) -> EvaluationSelection:
        return EvaluationSelection(
            kind="rule", target_ref=self.rule_ref, dataset_ref=self.dataset.ref
        )


class RegisteredRuleReplay(_ReplayDataset, ReplayScope):
    """Original single-scope dataset format, preserving its existing digest."""

    samples: list[ReplaySample] = Field(min_length=1)

    def observations(self) -> list[tuple[ReplayScope, ReplaySample]]:
        scope = ReplayScope(subject_ref=self.subject_ref, target_kind=self.target_kind)
        return [(scope, sample) for sample in self.samples]


class ScopedRuleReplay(_ReplayDataset):
    samples: list[ScopedReplaySample] = Field(min_length=1)

    def observations(self) -> list[tuple[ReplayScope, ReplaySample]]:
        return [
            (
                ReplayScope(
                    subject_ref=sample.subject_ref, target_kind=sample.target_kind
                ),
                sample,
            )
            for sample in self.samples
        ]


RuleReplayDataset = RegisteredRuleReplay | ScopedRuleReplay
REPLAY_DATASET = TypeAdapter(RuleReplayDataset)
