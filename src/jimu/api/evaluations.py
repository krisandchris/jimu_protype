"""Read and rescore installation-supplied, labelled offline observations."""

import os
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Self
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, HTTPException
from pydantic import Field, TypeAdapter, model_validator

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.base import FiniteScore
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.control_plane.assets import QuestionDefinition, RuleDefinition
from jimu.control_plane.evaluation_reports import (
    CaseDetail,
    ConfusionCell,
    CorruptEvaluationReport,
    DatasetDescription,
    EvaluationKind,
    EvaluationReport,
    EvaluationRescore,
    EvaluationSelection,
    StoredEvaluation,
    rescore,
)
from jimu.control_plane.evaluation_store import (
    EvaluationReportCorrupt,
    EvaluationReportIdentityMismatch,
    EvaluationStoreUninitialized,
    list_reports,
    read_replay_source,
    read_report,
    save_report,
)
from jimu.control_plane.library import LibraryError
from jimu.control_plane.offline_gate import (
    Label,
    LabelPair,
    OfflineEvidence,
    OfflineRun,
)
from jimu.runtime.ast_engine.trials import ObservationTrialTarget

from .rule_drafts import compile_saved_rule, evaluate_observation_trial
from .workbench import Library, offline_evidence

router = APIRouter(prefix="/api/v1")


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


class EvaluationExecution(StrictModel):
    evaluated_at: datetime
    report: EvaluationReport


class ReplaySample(ObservationTrialTarget):
    sample_id: str = Field(min_length=1)
    expected: Label
    observation_source: str = Field(min_length=1)
    label_source: str = Field(min_length=1)


class RegisteredRuleReplay(StrictModel):
    dataset_id: str = Field(min_length=1)
    version: str = Field(min_length=1)
    name: str = Field(min_length=1)
    source: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    rule_ref: AssetVersionRef
    subject_ref: AssetVersionRef
    target_kind: Literal["OBJECT", "OBJECT_GROUP"]
    samples: list[ReplaySample] = Field(min_length=1)

    @model_validator(mode="after")
    def check_samples(self) -> Self:
        if len({s.sample_id for s in self.samples}) != len(self.samples):
            raise ValueError("duplicate replay sample ID")
        if len(
            {(s.image_execution_id, s.target_instance_id) for s in self.samples}
        ) != len(self.samples):
            raise ValueError("duplicate replay image and target")
        if any(
            not s.observation_source.strip() or not s.label_source.strip()
            for s in self.samples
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


class ReplayOption(StrictModel):
    selection: EvaluationSelection
    dataset: DatasetDescription
    target_name: str
    sample_count: int


_REPLAYS = TypeAdapter(list[RegisteredRuleReplay])


def _registered_replays() -> list[RegisteredRuleReplay]:
    path = os.getenv("JIMU_RULE_REPLAY_DATASETS")
    if not path:
        return []
    try:
        rows = _REPLAYS.validate_json(Path(path).read_bytes())
        if len({(row.dataset_id, row.version) for row in rows}) != len(rows):
            raise ValueError("duplicate replay dataset revision")
        return rows
    except (ValueError, OSError) as exc:
        raise HTTPException(503, "rule_replay_datasets_unavailable") from exc


def _replay_selection(row: RegisteredRuleReplay) -> EvaluationSelection:
    return EvaluationSelection(
        kind="rule", target_ref=row.rule_ref, dataset_ref=row.dataset.ref
    )


@router.get("/evaluations/rule-replays", operation_id="listRuleReplays")
def list_rule_replays(library: Library) -> list[ReplayOption]:
    rules = {
        row.asset_ref: row.name
        for row in library.capability_catalog()
        if isinstance(row, RuleDefinition) and row.lifecycle_status == "published"
    }
    return [
        ReplayOption(
            selection=_replay_selection(row),
            dataset=row.dataset,
            target_name=rules[row.rule_ref],
            sample_count=len(row.samples),
        )
        for row in _registered_replays()
        if row.rule_ref in rules
    ]


@router.post(
    "/evaluations/rule-replays", operation_id="executeRuleReplay", status_code=201
)
def execute_rule_replay(body: EvaluationRescore, library: Library) -> StoredEvaluation:
    row = next(
        (
            row
            for row in _registered_replays()
            if _replay_selection(row) == body.selection
        ),
        None,
    )
    if row is None:
        raise HTTPException(404, "rule_replay_not_registered_for_revision")
    rule = library.get_asset("rule", row.rule_ref)
    assert isinstance(rule, RuleDefinition)
    if rule.lifecycle_status != "published":
        raise HTTPException(409, "rule_replay_requires_signed_revision")
    library.get_asset("subject", row.subject_ref)
    compiled = compile_saved_rule(rule, library)
    samples = []
    for sample in row.samples:
        result = evaluate_observation_trial(
            rule, compiled, sample, row.subject_ref, row.target_kind
        )
        truth = result.trace.nodes[-1].truth if result.trace.nodes else None
        if truth is None:
            raise HTTPException(422, "rule_replay_evaluation_failed")
        samples.append(
            LabelPair(
                sample_id=sample.sample_id,
                expected=sample.expected,
                observed=truth.value,
            )
        )
    # Measured policy thresholds are stored on the report. The legacy projection
    # below still requires defined P/R for scene admission.
    dataset = row.dataset
    run = OfflineRun(
        rule_ref=row.rule_ref,
        dataset_ref=dataset.ref,
        minimum_precision=0,
        minimum_recall=0,
        samples=samples,
    )
    report = _report(run, body.selection, rule.name, {dataset.ref: dataset})
    snapshot = rescore(
        report, body.metrics, run, f"WP-A1 已登记目标观察回放 · {row.source}"
    )
    operation = str(uuid5(NAMESPACE_URL, "jimu-rule-replay:" + digest(body)))
    try:
        return save_report(
            library.path,
            snapshot.model_copy(update={"report_id": operation}),
            replay_dataset=canonical_bytes(row),
        )
    except EvaluationStoreUninitialized as exc:
        raise HTTPException(503, str(exc)) from exc


@router.post("/evaluations/rule-replay-source", operation_id="readRuleReplaySource")
def rule_replay_source(ref: AssetVersionRef, library: Library) -> RegisteredRuleReplay:
    try:
        raw = read_replay_source(library.path, ref)
        stored = read_report(library.path, ref)
    except (EvaluationReportCorrupt, EvaluationReportIdentityMismatch) as exc:
        raise HTTPException(409, str(exc)) from exc
    if raw is None or stored is None:
        raise HTTPException(404, "rule_replay_source_not_found")
    row = RegisteredRuleReplay.model_validate_json(raw)
    if _replay_selection(row) != stored.snapshot.report.selection:
        raise HTTPException(409, "rule_replay_source_mismatch")
    return row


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
    dataset = datasets.get(run.dataset_ref) or DatasetDescription(
        ref=run.dataset_ref,
        name=run.dataset_ref.asset_id,
        source=_source(selection.kind),
        scope="已登记的二元离线标签与观测配对",
    )
    labels: tuple[Label, ...] = ("true", "false", "unknown")
    counts = Counter((sample.expected, sample.observed) for sample in run.samples)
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
        confusion=[
            ConfusionCell(
                expected=truth, observed=prediction, count=counts[truth, prediction]
            )
            for truth in labels
            for prediction in labels
        ],
    )


def _inputs(
    library: Library, kind: EvaluationKind
) -> Iterator[tuple[OfflineRun, EvaluationSelection, str, str | None]]:
    catalog = {
        (asset.asset_type, asset.asset_ref): asset
        for asset in library.capability_catalog()
    }
    if kind == "rule":
        for run in offline_evidence().runs:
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


@router.get("/evaluations", operation_id="listEvaluations")
def list_evaluations(kind: EvaluationKind, library: Library) -> list[EvaluationReport]:
    return _reports(kind, library, _load_datasets())


def _reports(
    kind: EvaluationKind,
    library: Library,
    datasets: dict[AssetVersionRef, DatasetDescription],
) -> list[EvaluationReport]:
    return sorted(
        (
            _report(run, selection, name, datasets, source_digest)
            for run, selection, name, source_digest in _inputs(library, kind)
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


@router.post("/evaluations", operation_id="runEvaluation")
def run_evaluation(body: EvaluationSelection, library: Library) -> EvaluationExecution:
    matches = [
        (run, selection, name, source_digest)
        for run, selection, name, source_digest in _inputs(library, body.kind)
        if selection == body
    ]
    if matches:
        run, selection, name, source_digest = matches[0]
        return EvaluationExecution(
            evaluated_at=datetime.now(UTC),
            report=_report(run, selection, name, _load_datasets(), source_digest),
        )
    raise HTTPException(404, "evaluation_input_not_registered_for_revision")


class EvaluationInput(StrictModel):
    report: EvaluationReport
    evidence_source: str


class DatasetUsage(StrictModel):
    selection: EvaluationSelection
    target_name: str
    sample_count: int
    evidence_source: str


class DatasetEntry(StrictModel):
    dataset: DatasetDescription
    catalog_source: str | None
    usages: list[DatasetUsage]


SourceKind = Literal["catalog", "rule", "question"]
_SOURCE_VARS = {
    "catalog": "JIMU_EVALUATION_DATASETS",
    "rule": "JIMU_OFFLINE_EVIDENCE",
    "question": "JIMU_BLOCK_EVIDENCE",
}


class EvaluationSourceStatus(StrictModel):
    kind: SourceKind
    source: str | None
    status: Literal["available", "unconfigured", "unavailable"]
    code: str | None = None


class EvaluationDatasetCatalog(StrictModel):
    datasets: list[DatasetEntry]
    sources: list[EvaluationSourceStatus]


def _source(kind: SourceKind) -> str:
    variable = _SOURCE_VARS[kind]
    return Path(os.environ.get(variable, variable)).name


def _source_status(
    kind: SourceKind, problem: HTTPException | None
) -> EvaluationSourceStatus:
    configured = bool(os.getenv(_SOURCE_VARS[kind]))
    return EvaluationSourceStatus(
        kind=kind,
        source=_source(kind) if configured else None,
        status="unavailable"
        if problem is not None
        else "available"
        if configured
        else "unconfigured",
        code=str(problem.detail) if problem is not None else None,
    )


def _catalog() -> tuple[
    dict[AssetVersionRef, DatasetDescription], EvaluationSourceStatus
]:
    try:
        return _load_datasets(), _source_status("catalog", None)
    except HTTPException as exc:
        return {}, _source_status("catalog", exc)


@router.get("/evaluation-inputs", operation_id="listEvaluationInputs")
def list_inputs(kind: EvaluationKind, library: Library) -> list[EvaluationInput]:
    datasets, _ = _catalog()
    return [
        EvaluationInput(report=report, evidence_source=_source(kind))
        for report in _reports(kind, library, datasets)
    ]


@router.get("/evaluation-datasets", operation_id="listEvaluationDatasets")
def list_datasets(library: Library) -> EvaluationDatasetCatalog:
    registered, catalog_status = _catalog()
    datasets = registered.copy()
    sources = [catalog_status]
    usages: dict[AssetVersionRef, list[DatasetUsage]] = {}
    for kind in ("rule", "question"):
        try:
            reports = _reports(kind, library, registered)
        except HTTPException as exc:
            sources.append(_source_status(kind, exc))
            continue
        sources.append(_source_status(kind, None))
        for report in reports:
            ref = report.dataset.ref
            datasets.setdefault(ref, report.dataset)
            usages.setdefault(ref, []).append(
                DatasetUsage(
                    selection=report.selection,
                    target_name=report.target_name,
                    sample_count=report.sample_count,
                    evidence_source=_source(kind),
                )
            )
    return EvaluationDatasetCatalog(
        sources=sources,
        datasets=[
            DatasetEntry(
                dataset=datasets[ref],
                catalog_source=catalog_status.source if ref in registered else None,
                usages=usages.get(ref, []),
            )
            for ref in sorted(
                datasets, key=lambda r: (r.asset_id, r.version, r.content_hash)
            )
        ],
    )


@router.get("/evaluation-reports", operation_id="listStoredEvaluationReports")
def stored_reports(
    kind: EvaluationKind, library: Library
) -> list[StoredEvaluation | CorruptEvaluationReport]:
    return list_reports(library.path, kind)


class EvaluationReportReadIssue(StrictModel):
    code: Literal["evaluation_report_corrupt"] = "evaluation_report_corrupt"
    report_ref: AssetVersionRef


class EvaluationReportReadConflict(StrictModel):
    detail: EvaluationReportReadIssue | Literal["evaluation_report_identity_mismatch"]


@router.get(
    "/evaluation-reports/{report_id}",
    operation_id="readStoredEvaluationReport",
    responses={409: {"model": EvaluationReportReadConflict}},
)
def exact_report(
    report_id: str, version: str, content_hash: str, library: Library
) -> StoredEvaluation:
    ref = AssetVersionRef(
        asset_id=report_id, version=version, content_hash=content_hash
    )
    try:
        stored = read_report(library.path, ref)
    except EvaluationReportIdentityMismatch as exc:
        raise HTTPException(409, "evaluation_report_identity_mismatch") from exc
    except EvaluationReportCorrupt as exc:
        raise HTTPException(
            409, EvaluationReportReadIssue(report_ref=exc.ref).model_dump(mode="json")
        ) from exc
    if stored is None:
        raise HTTPException(404, "evaluation_report_not_found")
    return stored


@router.post(
    "/evaluation-reports", operation_id="rescoreEvaluationEvidence", status_code=201
)
def rescore_evidence(body: EvaluationRescore, library: Library) -> StoredEvaluation:
    selection = body.selection
    matches = [
        (run, name, source_digest)
        for run, candidate, name, source_digest in _inputs(library, selection.kind)
        if candidate == selection
    ]
    if not matches:
        raise HTTPException(404, "evaluation_input_not_registered_for_revision")
    try:
        library.get_asset(selection.kind, selection.target_ref)
    except LibraryError as exc:
        raise HTTPException(409, f"evaluation_target_{exc.code}") from exc
    [(run, name, source_digest)] = matches
    datasets, _ = _catalog()
    report = _report(run, selection, name, datasets, source_digest)
    snapshot = rescore(report, body.metrics, run, _source(selection.kind))
    try:
        return save_report(library.path, snapshot)
    except EvaluationStoreUninitialized as exc:
        raise HTTPException(503, str(exc)) from exc
