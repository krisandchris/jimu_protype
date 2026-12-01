"""Read and rescore installation-supplied, labelled offline observations."""

import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, TypeAdapter

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.base import FiniteScore
from jimu.contracts.canonical import digest
from jimu.control_plane.assets import QuestionDefinition
from jimu.control_plane.offline_gate import LabelPair, OfflineEvidence, OfflineRun

from .workbench import Evidence, Library

router = APIRouter(prefix="/api/v1/evaluations")


class DatasetDescription(StrictModel):
    ref: AssetVersionRef
    name: str = Field(min_length=1)
    source: str = Field(min_length=1)
    scope: str = Field(min_length=1)


class BlockEvidence(StrictModel):
    question_ref: AssetVersionRef
    field_key: str
    dataset_ref: AssetVersionRef
    minimum_precision: FiniteScore
    minimum_recall: FiniteScore
    samples: list[LabelPair] = Field(min_length=1)

    def scoring_input(self) -> OfflineRun:
        # Reuse the binary scorer for a single boolean output field.
        return OfflineRun(
            rule_ref=self.question_ref,
            dataset_ref=self.dataset_ref,
            minimum_precision=self.minimum_precision,
            minimum_recall=self.minimum_recall,
            samples=self.samples,
        )


class EvaluationSelection(StrictModel):
    kind: Literal["rule", "question"]
    target_ref: AssetVersionRef
    dataset_ref: AssetVersionRef
    field_key: str | None = None


class CaseDetail(LabelPair):
    kind: Literal["FP", "FN", "UNKNOWN"]


class EvaluationReport(StrictModel):
    selection: EvaluationSelection
    dataset: DatasetDescription
    target_name: str
    status: Literal["passed", "failed", "missing"]
    evidence_digest: str
    sample_count: int
    truth_known_count: int
    precision: FiniteScore | None
    recall: FiniteScore | None
    minimum_precision: FiniteScore
    minimum_recall: FiniteScore
    unknown_rate: FiniteScore
    f1: FiniteScore | None
    cases: list[CaseDetail]


class EvaluationExecution(StrictModel):
    evaluated_at: datetime
    report: EvaluationReport


_DATASETS = TypeAdapter(list[DatasetDescription])
_BLOCKS = TypeAdapter(list[BlockEvidence])


def _load_datasets() -> dict[AssetVersionRef, DatasetDescription]:
    path = os.getenv("JIMU_EVALUATION_DATASETS")
    if not path:
        return {}
    try:
        datasets = _DATASETS.validate_json(Path(path).read_bytes())
        result = {dataset.ref: dataset for dataset in datasets}
        if len(result) != len(datasets):
            raise ValueError("duplicate dataset identity")
        return result
    except (ValueError, OSError) as exc:
        raise HTTPException(503, "evaluation_datasets_unavailable") from exc


def _load_blocks() -> list[BlockEvidence]:
    path = os.getenv("JIMU_BLOCK_EVIDENCE")
    if not path:
        return []
    try:
        return _BLOCKS.validate_json(Path(path).read_bytes())
    except (ValueError, OSError) as exc:
        raise HTTPException(503, "block_evidence_unavailable") from exc


def _case(sample: LabelPair) -> CaseDetail | None:
    kind: Literal["FP", "FN", "UNKNOWN"]
    match sample.expected, sample.observed:
        case ("unknown", _) | (_, "unknown"):
            kind = "UNKNOWN"
        case ("true", "false"):
            kind = "FN"
        case ("false", "true"):
            kind = "FP"
        case _:
            return None
    return CaseDetail(
        sample_id=sample.sample_id,
        expected=sample.expected,
        observed=sample.observed,
        kind=kind,
    )


def unknown_rate(run: OfflineRun) -> float:
    return sum(sample.observed == "unknown" for sample in run.samples) / len(
        run.samples
    )


def _report(
    run: OfflineRun,
    selection: EvaluationSelection,
    target_name: str,
    datasets: dict[AssetVersionRef, DatasetDescription],
    evidence_digest: str | None = None,
) -> EvaluationReport:
    gate = OfflineEvidence(runs=[run]).assess([run.rule_ref])[0]
    assert gate.evidence_digest is not None
    precision, recall = gate.precision, gate.recall
    f1 = None
    if precision is not None and recall is not None:
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0
    variable = (
        "JIMU_OFFLINE_EVIDENCE" if selection.kind == "rule" else "JIMU_BLOCK_EVIDENCE"
    )
    dataset = datasets.get(run.dataset_ref) or DatasetDescription(
        ref=run.dataset_ref,
        name=run.dataset_ref.asset_id,
        source=Path(os.environ.get(variable, variable)).name,
        scope="已登记的二元离线标签与观测配对",
    )
    return EvaluationReport(
        selection=selection,
        dataset=dataset,
        target_name=target_name,
        status=gate.status,
        evidence_digest=evidence_digest or gate.evidence_digest,
        sample_count=len(run.samples),
        truth_known_count=sum(sample.expected != "unknown" for sample in run.samples),
        precision=precision,
        recall=recall,
        minimum_precision=run.minimum_precision,
        minimum_recall=run.minimum_recall,
        unknown_rate=unknown_rate(run),
        f1=f1,
        cases=[
            detail
            for sample in sorted(run.samples, key=lambda s: s.sample_id)
            if (detail := _case(sample)) is not None
        ],
    )


def _inputs(
    evidence: OfflineEvidence, library: Library, kind: Literal["rule", "question"]
) -> Iterator[tuple[OfflineRun, EvaluationSelection, str, str | None]]:
    catalog = {
        (asset.asset_type, asset.asset_ref): asset
        for asset in library.capability_catalog()
    }
    if kind == "rule":
        for run in evidence.runs:
            asset = catalog.get(("rule", run.rule_ref))
            yield (
                run,
                EvaluationSelection(
                    kind="rule", target_ref=run.rule_ref, dataset_ref=run.dataset_ref
                ),
                asset.name if asset is not None else run.rule_ref.asset_id,
                None,
            )
        return
    seen: set[tuple[AssetVersionRef, AssetVersionRef, str]] = set()
    for block in _load_blocks():
        key = (block.question_ref, block.dataset_ref, block.field_key)
        question = catalog.get(("question", block.question_ref))
        if (
            key in seen
            or not isinstance(question, QuestionDefinition)
            or not any(
                field.field_key == block.field_key and field.data_type.kind == "boolean"
                for field in question.output_fields
            )
        ):
            raise HTTPException(503, "invalid_block_evidence_target")
        seen.add(key)
        try:
            run = block.scoring_input()
        except ValueError as exc:
            raise HTTPException(503, "invalid_block_evidence_samples") from exc
        yield (
            run,
            EvaluationSelection(
                kind="question",
                target_ref=block.question_ref,
                dataset_ref=block.dataset_ref,
                field_key=block.field_key,
            ),
            question.name,
            digest(block),
        )


@router.get("", operation_id="listEvaluations")
def list_evaluations(
    kind: Literal["rule", "question"], evidence: Evidence, library: Library
) -> list[EvaluationReport]:
    datasets = _load_datasets()
    return sorted(
        (
            _report(run, selection, name, datasets, source_digest)
            for run, selection, name, source_digest in _inputs(evidence, library, kind)
        ),
        key=lambda r: (
            r.selection.kind,
            r.target_name,
            r.selection.target_ref.asset_id,
            r.selection.target_ref.version,
            r.selection.target_ref.content_hash,
            r.dataset.ref.asset_id,
            r.dataset.ref.version,
            r.dataset.ref.content_hash,
            r.selection.field_key or "",
        ),
    )


@router.post("", operation_id="runEvaluation")
def run_evaluation(
    body: EvaluationSelection, evidence: Evidence, library: Library
) -> EvaluationExecution:
    matches = [
        (run, selection, name, source_digest)
        for run, selection, name, source_digest in _inputs(evidence, library, body.kind)
        if selection == body
    ]
    if matches:
        run, selection, name, source_digest = matches[0]
        return EvaluationExecution(
            evaluated_at=datetime.now(UTC),
            report=_report(run, selection, name, _load_datasets(), source_digest),
        )
    raise HTTPException(404, "evaluation_input_not_registered_for_revision")
