"""Durable gate evidence pinned before the host can register a deployment."""

from pathlib import Path

from jimu.contracts import AssetVersionRef
from jimu.contracts.canonical import digest
from jimu.control_plane.evaluation_reports import ReportSelection
from jimu.control_plane.launch_evaluation import (
    LAUNCH_CONFIGURATION as LAUNCH_CONFIGURATION,
)
from jimu.control_plane.launch_evaluation import (
    InstallEvaluation as InstallEvaluation,
)
from jimu.control_plane.launch_evaluation import (
    LaunchApproval,
    SelectedLaunchGateSnapshot,
    read_launch_evidence,
)
from jimu.control_plane.launch_evaluation import (
    LaunchGateSnapshot as LaunchGateSnapshot,
)
from jimu.control_plane.launch_evaluation import (
    LaunchMetrics as LaunchMetrics,
)
from jimu.control_plane.offline_gate import OfflineEvidence, RuleGate

from .evaluations import unknown_rate
from .host_cli import InstallApproval, InstallTrace


def prepare_launch(
    release_ref: AssetVersionRef,
    bundle_digest: str,
    engineering_digest: str,
    approval: InstallApproval,
    gates: list[RuleGate],
    evidence: OfflineEvidence,
    evaluation_reports: list[ReportSelection],
) -> InstallEvaluation:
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
        approval=LaunchApproval.model_validate(approval.model_dump()),
        reports=reports,
    )
    snapshot: InstallEvaluation = (
        SelectedLaunchGateSnapshot(
            **legacy.model_dump(), evaluation_reports=evaluation_reports
        )
        if evaluation_reports
        else legacy
    )
    return snapshot


def read_launch(
    ledger: Path, legacy_store: Path | None, trace: InstallTrace
) -> InstallEvaluation | None:
    configuration = trace.build.configuration
    if configuration.configuration_id != LAUNCH_CONFIGURATION:
        return None
    # The public host trace validates the successful attempt, build and configuration.
    # The content-addressed key is part of that configuration's immutable version.
    key = "sha256:" + configuration.version
    snapshot = read_launch_evidence(ledger, key)
    if snapshot is None:
        snapshot = read_launch_evidence(legacy_store, key)
    if snapshot is None:
        raise ValueError("launch evaluation snapshot missing")
    if (
        snapshot.release_ref != trace.build.release_ref
        or snapshot.bundle_digest != trace.build.bundle_digest
        or snapshot.approval.model_dump() != trace.binding.approval.model_dump()
        or snapshot.engineering_digest
        != digest(configuration.model_dump(exclude={"configuration_id", "version"}))
    ):
        raise ValueError("launch evaluation snapshot identity mismatch")
    return snapshot
