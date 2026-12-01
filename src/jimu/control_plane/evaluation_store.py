"""Append-only evaluation reports and projection into the existing release gate."""

from contextlib import closing
from pathlib import Path
from sqlite3 import Connection, connect

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.canonical import canonical_bytes

from .evaluation_reports import (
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


def save_report(path: Path, snapshot: RescoreSnapshot) -> StoredEvaluation:
    ref = snapshot.ref
    with closing(connect(path)) as db, db:
        if not table_exists(db, "release_legacy_admissions"):
            raise EvaluationStoreUninitialized("asset_library_initialization_required")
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


def _decode(report_id: str, key: str, body: bytes) -> StoredEvaluation:
    snapshot = RescoreSnapshot.model_validate_json(body)
    ref = snapshot.ref
    if (
        ref.asset_id != report_id
        or ref.content_hash != key
        or canonical_bytes(snapshot) != body
    ):
        raise ValueError("persisted evaluation report identity mismatch")
    return StoredEvaluation(ref=ref, snapshot=snapshot)


def _read(db: Connection, report_id: str) -> StoredEvaluation | None:
    if not table_exists(db, "evaluation_reports"):
        return None
    row = db.execute(
        "SELECT digest,snapshot FROM evaluation_reports WHERE id=?", (report_id,)
    ).fetchone()
    return _decode(report_id, *row) if row is not None else None


def read_report(path: Path, report_id: str) -> StoredEvaluation | None:
    with closing(open_readonly(path)) as db:
        return _read(db, report_id)


def list_reports(path: Path, kind: str) -> list[StoredEvaluation]:
    with closing(open_readonly(path)) as db:
        if not table_exists(db, "evaluation_reports"):
            return []
        return [
            _decode(*row)
            for row in db.execute(
                "SELECT id,digest,snapshot FROM evaluation_reports "
                "WHERE kind=? ORDER BY target,id",
                (kind,),
            )
        ]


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
        stored = _read(db, report_ref.asset_id)
        code: SelectionError
        if stored is None:
            code = "report_not_found"
        else:
            snapshot = stored.snapshot
            gate = OfflineEvidence(runs=[snapshot.original_run]).assess([ref])[0]
            if stored.ref != report_ref or not verify_projection(stored, gate):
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
