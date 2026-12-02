"""Offline rescoring policy and immutable report identity."""

from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import Field, field_validator

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.canonical import digest
from jimu.contracts.snapshot_values import Digest

from .offline_gate import EvaluationScore, Label, LabelPair, OfflineRun, RuleGate

EvaluationKind = Literal["rule", "question"]
MetricName = Literal["precision", "recall", "unknown_rate", "f1"]


class DatasetDescription(StrictModel):
    ref: AssetVersionRef
    name: str = Field(min_length=1)
    source: str = Field(min_length=1)
    scope: str = Field(min_length=1)


class EvaluationSelection(StrictModel):
    kind: EvaluationKind
    target_ref: AssetVersionRef
    dataset_ref: AssetVersionRef
    field_key: str | None = None


class CaseDetail(LabelPair):
    kind: Literal["FP", "FN", "UNKNOWN"]


class ConfusionCell(StrictModel):
    expected: Label
    observed: Label
    count: int = Field(ge=0)


class EvaluationReport(StrictModel):
    selection: EvaluationSelection
    dataset: DatasetDescription
    target_name: str
    status: Literal["passed", "failed", "missing"]
    evidence_digest: str
    sample_count: int
    truth_known_count: int
    precision: EvaluationScore | None
    recall: EvaluationScore | None
    minimum_precision: EvaluationScore
    minimum_recall: EvaluationScore
    unknown_rate: EvaluationScore
    f1: EvaluationScore | None
    cases: list[CaseDetail]
    confusion: list[ConfusionCell]


class MetricThreshold(StrictModel):
    metric: MetricName
    operator: Literal["gte", "lte"]
    threshold: EvaluationScore
    enabled: bool


class EvaluationRescore(StrictModel):
    selection: EvaluationSelection
    metrics: list[MetricThreshold] = Field(min_length=1, max_length=4)

    @field_validator("metrics")
    @classmethod
    def valid_metrics(cls, metrics: list[MetricThreshold]) -> list[MetricThreshold]:
        if len({row.metric for row in metrics}) != len(metrics):
            raise ValueError("duplicate evaluation metric")
        if not any(row.enabled for row in metrics):
            raise ValueError("enable at least one applicable metric")
        return metrics


class MetricResult(MetricThreshold):
    measured: EvaluationScore | None
    conclusion: Literal["passed", "failed", "uncomputable", "disabled"]


class RescoreSnapshot(StrictModel):
    report_id: str
    evaluated_at: str
    policy_version: Literal["registered-binary-gate/1"] = "registered-binary-gate/1"
    evidence_source: str
    report: EvaluationReport
    metrics: list[MetricResult]
    gate_status: Literal["passed", "failed"]
    original_run: OfflineRun

    @property
    def ref(self) -> AssetVersionRef:
        return AssetVersionRef(
            asset_id=self.report_id, version="1", content_hash=digest(self)
        )


class StoredEvaluation(StrictModel):
    ref: AssetVersionRef
    snapshot: RescoreSnapshot


class ReportSelection(StrictModel):
    rule_ref: AssetVersionRef
    report_ref: AssetVersionRef


class CorruptEvaluationReport(StrictModel):
    ref: AssetVersionRef
    status: Literal["corrupt"] = "corrupt"
    code: Literal["evaluation_report_corrupt"] = "evaluation_report_corrupt"


SelectionError = Literal[
    "report_required",
    "duplicate_rule_selection",
    "unexpected_rule",
    "report_not_found",
    "report_identity_mismatch",
    "report_gate_failed",
    "report_replay_source_required",
    "report_replay_source_invalid",
    "report_scope_incomplete",
    "release_evaluation_unproven",
    "release_evaluation_not_published",
    "release_evaluation_conflict",
    "release_evaluation_lock_corrupt",
    "evaluation_report_corrupt",
]


class ReportSelectionIssue(StrictModel):
    code: SelectionError
    rule_ref: AssetVersionRef
    report_ref: AssetVersionRef | None = None


def rescore(
    report: EvaluationReport,
    metrics: list[MetricThreshold],
    original_run: OfflineRun,
    evidence_source: str,
) -> RescoreSnapshot:
    results = []
    for metric in metrics:
        measured = getattr(report, metric.metric)
        conclusion: Literal["passed", "failed", "uncomputable", "disabled"]
        if not metric.enabled:
            conclusion = "disabled"
        elif measured is None:
            conclusion = "uncomputable"
        else:
            passed = (
                measured >= metric.threshold
                if metric.operator == "gte"
                else measured <= metric.threshold
            )
            conclusion = "passed" if passed else "failed"
        results.append(
            MetricResult(
                **metric.model_dump(), measured=measured, conclusion=conclusion
            )
        )
    return RescoreSnapshot(
        report_id=str(uuid4()),
        evaluated_at=datetime.now(UTC).isoformat(),
        evidence_source=evidence_source,
        report=report,
        metrics=results,
        gate_status="passed"
        if all(row.conclusion in ("passed", "disabled") for row in results)
        else "failed",
        original_run=original_run,
    )


def verify_projection(stored: StoredEvaluation, gate: RuleGate) -> bool:
    report = stored.snapshot.report
    return (
        report.selection.kind == "rule"
        and report.selection.target_ref == gate.rule_ref
        and report.dataset.ref == report.selection.dataset_ref == gate.dataset_ref
        and report.evidence_digest == gate.evidence_digest
        and digest(stored.snapshot.original_run) == gate.evidence_digest
        and stored.ref == stored.snapshot.ref
    )


class ReleaseEvaluationLock(StrictModel):
    release_ref: AssetVersionRef
    selections: list[ReportSelection] = Field(min_length=1)
    selection_digest: Digest

    @classmethod
    def freeze(
        cls, release_ref: AssetVersionRef, selections: list[ReportSelection]
    ) -> "ReleaseEvaluationLock":
        return cls(
            release_ref=release_ref,
            selections=selections,
            selection_digest=digest([release_ref, selections]),
        )


LegacyBoundary = Literal["pre_report_schema", "before_rule_reports"]


class LegacyReleaseAdmission(StrictModel):
    kind: Literal["legacy"] = "legacy"
    release_ref: AssetVersionRef
    boundary: LegacyBoundary


class ReportReleaseAdmission(StrictModel):
    kind: Literal["selected"] = "selected"
    lock: ReleaseEvaluationLock


ReleaseAdmission = LegacyReleaseAdmission | ReportReleaseAdmission
