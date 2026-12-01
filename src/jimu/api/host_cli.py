"""Cross the process boundary via the host's existing public CLI protocols."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from jimu.contracts import (
    AssetVersionRef,
    BoundDeployment,
    BundleCompileIssue,
    ComparatorPolicyLock,
    CompiledBundle,
    DeploymentBindFailure,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    ImageObjectRuleResult,
    N01TechnicalFailure,
    NodeAdapterBinding,
    StrictModel,
    TargetASTExecution,
)
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.control_plane.evaluation_reports import ReportSelectionIssue

from .scenes import SceneEngineering


class EngineeringRevision(SceneEngineering):
    configuration_id: Identifier
    version: Identifier


class BuildReadback(StrictModel):
    build_digest: Digest
    release_ref: AssetVersionRef
    configuration_ref: AssetVersionRef
    configuration: EngineeringRevision
    bundle_digest: Digest | None
    bundle_bytes_digest: Digest | None
    errors: list[BundleCompileIssue]


class InstallApproval(StrictModel):
    expected_bundle_digest: Digest
    policy_lock: ComparatorPolicyLock


class BindingReadback(StrictModel):
    attempt_digest: Digest
    build_digest: Digest
    approval: InstallApproval
    registry_id: str
    registry_revision: str
    installed_descriptors: list[NodeAdapterBinding]
    outcome: BoundDeployment | DeploymentBindFailure

    @property
    def deployment_digest(self) -> str | None:
        return (
            self.outcome.deployment_digest
            if isinstance(self.outcome, BoundDeployment)
            else None
        )


class InstallTrace(StrictModel):
    build: BuildReadback
    binding: BindingReadback


class HostFailure(StrictModel):
    code: str
    detail: str
    report_ref: AssetVersionRef | None = None


class HostCommandError(ValueError):
    def __init__(self, failure: HostFailure) -> None:
        self.code = failure.code
        self.report_ref = failure.report_ref
        super().__init__(failure.detail)


def _invoke(
    command: Literal["deployment_cli", "execution_cli"], args: list[str]
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            [sys.executable, "-m", f"jimu_host.{command}", *args],
            capture_output=True,
            check=False,
            timeout=60,
        )
    except OSError as exc:
        raise HostCommandError(
            HostFailure(code="host_unavailable", detail=str(exc))
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise HostCommandError(
            HostFailure(code="host_timeout", detail=str(exc))
        ) from exc


def _failure(result: subprocess.CompletedProcess[bytes]) -> HostCommandError:
    try:
        payload = json.loads(result.stderr)
        code = payload["code"]
        if code == "evaluation_report_corrupt":
            issue = ReportSelectionIssue.model_validate(payload["issues"][0])
            failure = HostFailure(
                code=code,
                detail="persisted evaluation report failed integrity validation",
                report_ref=issue.report_ref,
            )
        else:
            failure = HostFailure(code=code, detail=payload["detail"])
    except IndexError:
        failure = HostFailure(
            code="host_protocol_failure",
            detail="host returned no evaluation report issue",
        )
    except (ValueError, KeyError, TypeError):
        failure = HostFailure(
            code="host_protocol_failure",
            detail=result.stderr.decode(errors="replace").strip()
            or f"host process exit {result.returncode}",
        )
    return HostCommandError(failure)


def build_release(
    ledger: Path,
    library: Path,
    ref: Path,
    configuration: Path,
    evaluation_store: Path,
) -> BuildReadback:
    result = _invoke(
        "deployment_cli",
        [
            "--db",
            str(ledger),
            "build",
            "--library",
            str(library),
            "--evaluation-store",
            str(evaluation_store),
            str(ref),
            str(configuration),
        ],
    )
    try:
        return BuildReadback.model_validate_json(
            result.stderr if result.returncode else result.stdout
        )
    except ValidationError as exc:
        if result.returncode:
            raise _failure(result) from exc
        raise


def bind_release(
    ledger: Path,
    build: str,
    approval: Path,
    installation: str,
    library: Path,
    evaluation_store: Path,
) -> BindingReadback:
    result = _invoke(
        "deployment_cli",
        [
            "--db",
            str(ledger),
            "bind",
            build,
            str(approval),
            "--registry",
            installation,
            "--library",
            str(library),
            "--evaluation-store",
            str(evaluation_store),
        ],
    )
    try:
        return BindingReadback.model_validate_json(
            result.stderr if result.returncode else result.stdout
        )
    except ValidationError as exc:
        if result.returncode:
            raise _failure(result) from exc
        raise


def read_install(ledger: Path, attempt: str) -> InstallTrace:
    result = _invoke("deployment_cli", ["--db", str(ledger), "get-attempt", attempt])
    if result.returncode:
        raise _failure(result)
    return InstallTrace.model_validate_json(result.stdout)


def read_registered_bundle(ledger: Path, build: str) -> CompiledBundle:
    result = _invoke("deployment_cli", ["--db", str(ledger), "export-bundle", build])
    if result.returncode:
        raise _failure(result)
    return CompiledBundle.model_validate_json(result.stdout)


def verify_build_admission(
    ledger: Path, build: str, library: Path | None, evaluation_store: Path
) -> None:
    args = [
        "--db",
        str(ledger),
        "check-admission",
        build,
        "--evaluation-store",
        str(evaluation_store),
    ]
    if library is not None:
        args.extend(["--library", str(library)])
    result = _invoke("deployment_cli", args)
    if result.returncode:
        raise _failure(result)


class ArchiveExecution(StrictModel):
    execution_id: Identifier
    deployment_digest: Digest
    state: Literal[
        "completed",
        "awaiting_dispatch",
        "delivery_pending",
        "external_completion_unproven",
        "hook_completion_unproven",
    ]
    result: (
        ImageObjectRuleResult
        | ImageInferenceResult
        | ImageExecutionProtocolFailure
        | N01TechnicalFailure
        | None
    )
    ast: list[TargetASTExecution]


def read_execution(root: Path, execution_id: str) -> ArchiveExecution:
    result = _invoke(
        "execution_cli",
        ["--archive", str(root), "show", "--execution-id=" + execution_id],
    )
    if result.returncode:
        raise _failure(result)
    # The host validates the full archive before emitting it. This projection
    # retains only the fields consumed by the feedback view.
    try:
        payload = json.loads(result.stdout)
        task = payload["admission"]["task"]
        return ArchiveExecution.model_validate_json(
            json.dumps(
                {
                    "execution_id": task["execution_id"],
                    "deployment_digest": task["deployment_digest"],
                    "state": payload["state"],
                    "result": payload["result"],
                    "ast": payload["ast"],
                }
            )
        )
    except (KeyError, TypeError) as exc:
        raise ValueError("invalid host execution readback") from exc
