"""Durable gate evidence pinned before the host can register a deployment."""

from contextlib import closing
from pathlib import Path
from sqlite3 import connect
from typing import Literal, Self

from pydantic import Field, TypeAdapter, model_validator

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.base import FiniteScore
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.snapshot_values import Digest
from jimu.control_plane.evaluation_reports import ReportSelection
from jimu.control_plane.offline_gate import OfflineEvidence, RuleGate

from .evaluations import unknown_rate
from .host_cli import InstallApproval, InstallTrace

LAUNCH_CONFIGURATION = "workbench-scene-launch"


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
    approval: InstallApproval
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


def stage_launch(
    path: Path,
    release_ref: AssetVersionRef,
    bundle_digest: str,
    engineering_digest: str,
    approval: InstallApproval,
    gates: list[RuleGate],
    evidence: OfflineEvidence,
    evaluation_reports: list[ReportSelection],
) -> str:
    runs = {run.rule_ref: run for run in evidence.runs}
    reports = []
    for gate in gates:
        run = runs[gate.rule_ref]
        if (
            gate.status != "passed"
            or gate.evidence_digest != digest(run)
            or gate.dataset_ref != run.dataset_ref
            or gate.precision is None
            or gate.recall is None
        ):
            raise ValueError("launch gate does not match the scored evaluation")
        reports.append(
            LaunchMetrics(
                rule_ref=gate.rule_ref,
                dataset_ref=run.dataset_ref,
                status="passed",
                evidence_digest=gate.evidence_digest,
                precision=gate.precision,
                recall=gate.recall,
                unknown_rate=unknown_rate(run),
            )
        )
    legacy = LaunchGateSnapshot(
        release_ref=release_ref,
        bundle_digest=bundle_digest,
        engineering_digest=engineering_digest,
        approval=approval,
        reports=reports,
    )
    snapshot: InstallEvaluation = (
        SelectedLaunchGateSnapshot(
            **legacy.model_dump(), evaluation_reports=evaluation_reports
        )
        if evaluation_reports
        else legacy
    )
    key, wire = digest(snapshot), canonical_bytes(snapshot)
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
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
            "SELECT body FROM workbench_launch_evaluations WHERE digest=?", (key,)
        ).fetchone() != (wire,):
            raise ValueError("launch evaluation snapshot conflict")
    return key


def read_launch(path: Path | None, trace: InstallTrace) -> InstallEvaluation | None:
    configuration = trace.build.configuration
    if configuration.configuration_id != LAUNCH_CONFIGURATION:
        return None
    # The public host trace validates the successful attempt, build and configuration.
    # The content-addressed key is part of that configuration's immutable version.
    key = "sha256:" + configuration.version
    if path is None or not path.is_file():
        raise ValueError("launch evaluation store unavailable")
    with closing(connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute(
            "SELECT body FROM workbench_launch_evaluations WHERE digest=?", (key,)
        ).fetchone()
    if row is None:
        raise ValueError("launch evaluation snapshot missing")
    snapshot = _INSTALL_EVALUATION.validate_json(row[0])
    if (
        digest(snapshot) != key
        or canonical_bytes(snapshot) != row[0]
        or snapshot.release_ref != trace.build.release_ref
        or snapshot.bundle_digest != trace.build.bundle_digest
        or snapshot.approval != trace.binding.approval
        or snapshot.engineering_digest
        != digest(configuration.model_dump(exclude={"configuration_id", "version"}))
    ):
        raise ValueError("launch evaluation snapshot identity mismatch")
    return snapshot
