"""Content-addressed launch evidence shared by the workbench and host registry."""

from contextlib import closing
from pathlib import Path
from sqlite3 import Connection
from typing import Literal, Self

from pydantic import Field, TypeAdapter, model_validator

from jimu.contracts import AssetVersionRef, ComparatorPolicyLock, StrictModel
from jimu.contracts.base import FiniteScore
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.snapshot_values import Digest

from .evaluation_reports import ReportSelection
from .evaluation_store import open_readonly, table_exists

LAUNCH_CONFIGURATION = "workbench-scene-launch"


class LaunchApproval(StrictModel):
    expected_bundle_digest: Digest
    policy_lock: ComparatorPolicyLock


class LaunchMetrics(StrictModel):
    rule_ref: AssetVersionRef
    dataset_ref: AssetVersionRef
    status: Literal["passed"]
    evidence_digest: Digest
    precision: FiniteScore
    recall: FiniteScore
    unknown_rate: FiniteScore


class LaunchGateSnapshot(StrictModel):
    release_ref: AssetVersionRef
    bundle_digest: Digest
    engineering_digest: Digest
    approval: LaunchApproval
    reports: list[LaunchMetrics] = Field(min_length=1)

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        refs = [report.rule_ref for report in self.reports]
        if len(set(refs)) != len(refs):
            raise ValueError("duplicate launch evaluation Rule")
        return self


class SelectedLaunchGateSnapshot(LaunchGateSnapshot):
    evaluation_reports: list[ReportSelection] = Field(min_length=1)

    @model_validator(mode="after")
    def check_report_locks(self) -> Self:
        if [item.rule_ref for item in self.evaluation_reports] != [
            item.rule_ref for item in self.reports
        ]:
            raise ValueError("launch evaluation references do not match scored rules")
        return self


InstallEvaluation = SelectedLaunchGateSnapshot | LaunchGateSnapshot
_INSTALL_EVALUATION: TypeAdapter[InstallEvaluation] = TypeAdapter(InstallEvaluation)


def read_launch_evidence(path: Path | None, key: str) -> InstallEvaluation | None:
    if path is None or not path.is_file():
        return None
    with closing(open_readonly(path)) as db:
        return load_launch_evidence(db, key)


def load_launch_evidence(db: Connection, key: str) -> InstallEvaluation | None:
    if not table_exists(db, "workbench_launch_evaluations"):
        return None
    row = db.execute(
        "SELECT body FROM workbench_launch_evaluations WHERE digest=?", (key,)
    ).fetchone()
    if row is None:
        return None
    snapshot = _INSTALL_EVALUATION.validate_json(row[0])
    if digest(snapshot) != key or canonical_bytes(snapshot) != row[0]:
        raise ValueError("persisted launch evaluation snapshot mismatch")
    return snapshot


def write_launch_evidence(db: Connection, snapshot: InstallEvaluation) -> None:
    """Write launch evidence inside the host ledger transaction."""
    key, wire = digest(snapshot), canonical_bytes(snapshot)
    db.execute(
        "CREATE TABLE IF NOT EXISTS workbench_launch_evaluations "
        "(digest TEXT PRIMARY KEY NOT NULL, body BLOB NOT NULL)"
    )
    db.execute(
        "INSERT INTO workbench_launch_evaluations VALUES (?,?) "
        "ON CONFLICT(digest) DO NOTHING",
        (key, wire),
    )
    if db.execute(
        "SELECT body FROM workbench_launch_evaluations WHERE digest=?",
        (key,),
    ).fetchone() != (wire,):
        raise ValueError("launch evaluation snapshot conflict")
