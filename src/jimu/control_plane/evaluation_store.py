"""Append-only evaluation reports and projection into the existing release gate."""

from contextlib import closing
from pathlib import Path
from sqlite3 import Connection, connect

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.canonical import canonical_bytes

from .evaluation_reports import (
    CorruptEvaluationReport,
    ReportSelection,
    ReportSelectionIssue,
    RescoreSnapshot,
    SelectionError,
    StoredEvaluation,
    verify_projection,
)
from .offline_gate import OfflineEvidence

REPORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS evaluation_reports (
    id TEXT PRIMARY KEY NOT NULL, kind TEXT NOT NULL,
    target BLOB NOT NULL, digest TEXT NOT NULL, snapshot BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS evaluation_report_target
    ON evaluation_reports(kind, target);
"""


def table_exists(db: Connection, name: str) -> bool:
    return (
        db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        is not None
    )


def open_readonly(path: Path) -> Connection:
    return connect(path.resolve().as_uri() + "?mode=ro", uri=True)


class EvaluationStoreUninitialized(ValueError):
    pass


class EvaluationReportIdentityMismatch(ValueError):
    pass


class EvaluationReportCorrupt(ValueError):
    def __init__(self, ref: AssetVersionRef) -> None:
        super().__init__("persisted evaluation report failed integrity validation")
        self.ref = ref


def save_report(
    path: Path, snapshot: RescoreSnapshot, *, replay_dataset: bytes | None = None
) -> StoredEvaluation:
    ref = snapshot.ref
    with closing(connect(path)) as db, db:
        if not table_exists(db, "release_legacy_admissions"):
            raise EvaluationStoreUninitialized("asset_library_initialization_required")
        if replay_dataset is not None:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT digest,snapshot FROM evaluation_reports WHERE id=?",
                (ref.asset_id,),
            ).fetchone()
            if prior is not None:
                stored = _decode(_indexed_ref(ref.asset_id, prior[0]), prior[1])
                source = (
                    db.execute(
                        "SELECT body FROM evaluation_replay_sources WHERE report_id=?",
                        (ref.asset_id,),
                    ).fetchone()
                    if table_exists(db, "evaluation_replay_sources")
                    else None
                )
                expected = snapshot.model_copy(
                    update={"evaluated_at": stored.snapshot.evaluated_at}
                )
                if source != (replay_dataset,) or stored.snapshot != expected:
                    raise EvaluationReportCorrupt(stored.ref)
                return stored
            db.execute(
                "CREATE TABLE IF NOT EXISTS evaluation_replay_sources "
                "(report_id TEXT PRIMARY KEY, body BLOB NOT NULL)"
            )
            db.execute(
                "INSERT INTO evaluation_replay_sources VALUES (?,?)",
                (ref.asset_id, replay_dataset),
            )
        db.execute(
            "INSERT INTO evaluation_reports VALUES (?,?,?,?,?)",
            (
                ref.asset_id,
                snapshot.report.selection.kind,
                canonical_bytes(snapshot.report.selection.target_ref),
                ref.content_hash,
                canonical_bytes(snapshot),
            ),
        )
    return StoredEvaluation(ref=ref, snapshot=snapshot)


def read_replay_source(path: Path, ref: AssetVersionRef) -> bytes | None:
    with closing(open_readonly(path)) as db:
        if _read(db, ref) is None or not table_exists(db, "evaluation_replay_sources"):
            return None
        row = db.execute(
            "SELECT body FROM evaluation_replay_sources WHERE report_id=?",
            (ref.asset_id,),
        ).fetchone()
        return bytes(row[0]) if row else None


def _decode(ref: AssetVersionRef, body: bytes) -> StoredEvaluation:
    try:
        snapshot = RescoreSnapshot.model_validate_json(body)
        matches = snapshot.ref == ref and canonical_bytes(snapshot) == body
    except (TypeError, ValueError) as exc:
        raise EvaluationReportCorrupt(ref) from exc
    if not matches:
        raise EvaluationReportCorrupt(ref)
    return StoredEvaluation(ref=ref, snapshot=snapshot)


def _indexed_ref(report_id: str, key: str) -> AssetVersionRef:
    return AssetVersionRef(asset_id=report_id, version="1", content_hash=key)


def _read(db: Connection, expected: AssetVersionRef) -> StoredEvaluation | None:
    if not table_exists(db, "evaluation_reports"):
        return None
    row = db.execute(
        "SELECT digest,snapshot FROM evaluation_reports WHERE id=?",
        (expected.asset_id,),
    ).fetchone()
    if row is None:
        return None
    ref = _indexed_ref(expected.asset_id, row[0])
    if ref != expected:
        raise EvaluationReportIdentityMismatch("evaluation report reference mismatch")
    return _decode(ref, row[1])


def read_report(path: Path, ref: AssetVersionRef) -> StoredEvaluation | None:
    with closing(open_readonly(path)) as db:
        return _read(db, ref)


def list_reports(
    path: Path, kind: str
) -> list[StoredEvaluation | CorruptEvaluationReport]:
    with closing(open_readonly(path)) as db:
        if not table_exists(db, "evaluation_reports"):
            return []
        reports: list[StoredEvaluation | CorruptEvaluationReport] = []
        for report_id, key, body in db.execute(
            "SELECT id,digest,snapshot FROM evaluation_reports "
            "WHERE kind=? ORDER BY target,id",
            (kind,),
        ):
            ref = _indexed_ref(report_id, key)
            try:
                reports.append(_decode(ref, body))
            except EvaluationReportCorrupt as exc:
                reports.append(CorruptEvaluationReport(ref=exc.ref))
        return reports


def has_rule_reports(db: Connection, refs: list[AssetVersionRef]) -> bool:
    return table_exists(db, "evaluation_reports") and any(
        db.execute(
            "SELECT 1 FROM evaluation_reports WHERE kind='rule' AND target=? LIMIT 1",
            (canonical_bytes(ref),),
        ).fetchone()
        is not None
        for ref in refs
    )


class EvaluationProjection(StrictModel):
    evidence: OfflineEvidence
    selections: list[ReportSelection]
    issues: list[ReportSelectionIssue]


def project_selections(
    db: Connection, refs: list[AssetVersionRef], selected: list[ReportSelection]
) -> EvaluationProjection:
    issues: list[ReportSelectionIssue] = []
    chosen: dict[AssetVersionRef, list[AssetVersionRef]] = {}
    runs = []
    selections = []
    for item in selected:
        if item.rule_ref not in refs:
            issues.append(
                ReportSelectionIssue(
                    code="unexpected_rule",
                    rule_ref=item.rule_ref,
                    report_ref=item.report_ref,
                )
            )
        else:
            chosen.setdefault(item.rule_ref, []).append(item.report_ref)
    for ref in refs:
        candidates = chosen.get(ref, [])
        if len(candidates) != 1:
            issues.append(
                ReportSelectionIssue(
                    code="duplicate_rule_selection"
                    if candidates
                    else "report_required",
                    rule_ref=ref,
                )
            )
            continue
        report_ref = candidates[0]
        try:
            stored = _read(db, report_ref)
        except (EvaluationReportIdentityMismatch, EvaluationReportCorrupt) as exc:
            issues.append(
                ReportSelectionIssue(
                    code="evaluation_report_corrupt"
                    if isinstance(exc, EvaluationReportCorrupt)
                    else "report_identity_mismatch",
                    rule_ref=ref,
                    report_ref=report_ref,
                )
            )
            continue
        code: SelectionError
        if stored is None:
            code = "report_not_found"
        else:
            snapshot = stored.snapshot
            gate = OfflineEvidence(runs=[snapshot.original_run]).assess([ref])[0]
            if not verify_projection(stored, gate):
                code = "report_identity_mismatch"
            elif snapshot.gate_status != "passed" or gate.status != "passed":
                code = "report_gate_failed"
            else:
                runs.append(snapshot.original_run)
                selections.append(ReportSelection(rule_ref=ref, report_ref=report_ref))
                continue
        issues.append(
            ReportSelectionIssue(code=code, rule_ref=ref, report_ref=report_ref)
        )
    return EvaluationProjection(
        evidence=OfflineEvidence(runs=runs), selections=selections, issues=issues
    )
