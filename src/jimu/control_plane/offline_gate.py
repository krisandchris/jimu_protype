"""Offline labelled evaluation evidence supplied by the operator, pinned per rule."""

from typing import Annotated, Literal, Self, TypeAlias

from pydantic import Field, PlainSerializer, model_validator

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.base import FiniteScore
from jimu.contracts.canonical import digest

Label = Literal["true", "false", "unknown"]

# The report digest distinguishes 1 from 1.0. Pydantic 2.7's union serializer
# can emit an integer as a float even though validation preserved the type.
EvaluationScore: TypeAlias = Annotated[
    FiniteScore, PlainSerializer(lambda score: score, when_used="json")
]


class LabelPair(StrictModel):
    sample_id: str = Field(min_length=1)
    expected: Label
    observed: Label


class OfflineRun(StrictModel):
    rule_ref: AssetVersionRef
    dataset_ref: AssetVersionRef
    minimum_precision: EvaluationScore
    minimum_recall: EvaluationScore
    samples: list[LabelPair] = Field(min_length=1)

    @model_validator(mode="after")
    def distinct_samples(self) -> Self:
        if len({s.sample_id for s in self.samples}) != len(self.samples):
            raise ValueError("duplicate offline sample")
        return self


class RuleGate(StrictModel):
    rule_ref: AssetVersionRef
    status: Literal["passed", "failed", "missing"]
    dataset_ref: AssetVersionRef | None = None
    evidence_digest: str | None = None
    precision: float | None = None
    recall: float | None = None
    minimum_precision: FiniteScore | None = None
    minimum_recall: FiniteScore | None = None


class OfflineEvidence(StrictModel):
    runs: list[OfflineRun]

    @model_validator(mode="after")
    def distinct_rules(self) -> Self:
        if len({r.rule_ref for r in self.runs}) != len(self.runs):
            raise ValueError("ambiguous offline evidence for the same rule revision")
        return self

    def assess(self, refs: list[AssetVersionRef]) -> list[RuleGate]:
        runs = {run.rule_ref: run for run in self.runs}
        results = []
        for ref in refs:
            run = runs.get(ref)
            if run is None:
                results.append(RuleGate(rule_ref=ref, status="missing"))
                continue
            # Unassessable ground truth contributes to neither denominator.
            labelled = [s for s in run.samples if s.expected != "unknown"]
            tp = sum(s.expected == s.observed == "true" for s in labelled)
            predictions = sum(s.observed == "true" for s in labelled)
            positives = sum(s.expected == "true" for s in labelled)
            precision = tp / predictions if predictions else None
            recall = tp / positives if positives else None
            passed = (
                precision is not None
                and precision >= run.minimum_precision
                and recall is not None
                and recall >= run.minimum_recall
            )
            results.append(
                RuleGate(
                    rule_ref=ref,
                    status="passed" if passed else "failed",
                    dataset_ref=run.dataset_ref,
                    evidence_digest=digest(run),
                    precision=precision,
                    recall=recall,
                    minimum_precision=run.minimum_precision,
                    minimum_recall=run.minimum_recall,
                )
            )
        return results
