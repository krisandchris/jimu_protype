"""Cross the process boundary via the host's existing public CLI protocols."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Literal

from pydantic import Field, TypeAdapter

from jimu.contracts import (
    AssetVersionRef,
    BoundDeployment,
    BundleCompileIssue,
    ComparatorPolicyLock,
    CompiledBundle,
    DeploymentBindFailure,
    FiniteScore,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    ImageObjectRuleResult,
    N01TechnicalFailure,
    NodeAdapterBinding,
    StrictModel,
    TargetASTExecution,
)
from jimu.contracts.image_execution import N02JointSelection, N02SubjectSelection
from jimu.contracts.observation_archive_view import ObservationArchive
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


def install_release(
    ledger: Path,
    request: Path,
    installation: str,
    library: Path,
    evaluation_store: Path,
) -> InstallTrace:
    result = _invoke(
        "deployment_cli",
        [
            "--db",
            str(ledger),
            "install",
            str(request),
            "--registry",
            installation,
            "--library",
            str(library),
            "--evaluation-store",
            str(evaluation_store),
        ],
    )
    if result.returncode:
        raise _failure(result)
    return InstallTrace.model_validate_json(result.stdout)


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


class NativeSubjectGate(StrictModel):
    label: Identifier
    threshold: FiniteScore = Field(ge=0, le=1)
    margin: FiniteScore = Field(ge=0, le=1)


class _NativeRoutingAudit(StrictModel):
    mode: Literal["subject", "rule_probability"]
    subject_gates: list[NativeSubjectGate] | None = None
    rule_threshold: FiniteScore | None = Field(default=None, ge=0, le=1)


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
    native_subject_gates: list[NativeSubjectGate] | None = None
    native_mode: Literal["subject", "rule_probability"] | None = None
    native_rule_threshold: FiniteScore | None = None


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
        execution = ArchiveExecution.model_validate_json(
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
        inference = execution.result
        matched = (
            inference.archive.matched
            if isinstance(inference, ImageInferenceResult)
            else None
        )
        if (
            isinstance(inference, ImageInferenceResult)
            and matched is not None
            and not isinstance(matched, N02JointSelection)
        ):
            node = next(
                (
                    row
                    for row in inference.archive.nodes
                    if row.stage == "n02" and row.key is not None
                ),
                None,
            )
            key = (
                node.key.model_dump(mode="json")
                if node is not None and node.key is not None
                else None
            )
            exchanges = [
                item
                for item in payload["physical"]
                if item["key"] == key
                and "interpretation_digest" in item
                and (
                    not isinstance(matched, N02SubjectSelection)
                    or (
                        item["request_digest"] == matched.request_ref
                        and item["response_digest"] == matched.response_ref
                    )
                )
            ]
            if len(exchanges) == 1:
                audit = _native_routing(
                    root,
                    execution_id,
                    exchanges[0]["interpretation_digest"],
                    allow_legacy_list=any(
                        binding.stage == "n02"
                        and binding.io_version == "M3.1/1"
                        and binding.renderer_ref is not None
                        and binding.renderer_ref.asset_id == "stage1-router-renderer"
                        for binding in inference.archive.bound.bindings
                    ),
                )
                if audit and (
                    not isinstance(matched, N02SubjectSelection)
                    or audit.mode == matched.mode
                ):
                    execution = execution.model_copy(
                        update={
                            "native_mode": audit.mode,
                            "native_subject_gates": audit.subject_gates,
                            "native_rule_threshold": audit.rule_threshold,
                        }
                    )
        return execution
    except (KeyError, TypeError) as exc:
        raise ValueError("invalid host execution readback") from exc


def _native_routing(
    root: Path,
    execution_id: str,
    ref: str,
    *,
    allow_legacy_list: bool = False,
) -> _NativeRoutingAudit | None:
    try:
        archive = _invoke(
            "execution_cli",
            ["--archive", str(root), "wire", "--execution-id=" + execution_id, ref],
        )
        if archive.returncode:
            return None
        audit = json.loads(archive.stdout)
        if isinstance(audit, list):
            if not allow_legacy_list or not audit:
                return None
            return _NativeRoutingAudit(
                mode="subject", subject_gates=_subject_gates(audit)
            )
        mode = audit["mode"]
        if mode == "rule_probability":
            return _NativeRoutingAudit(mode=mode, rule_threshold=audit.get("threshold"))
        if mode != "subject":
            return None
        gates = _subject_gates(audit["presence"])
        return _NativeRoutingAudit(mode=mode, subject_gates=gates)
    except (HostCommandError, KeyError, TypeError, ValueError):
        return None


def _subject_gates(rows: object) -> list[NativeSubjectGate]:
    if not isinstance(rows, list):
        raise ValueError("invalid native subject gates")
    validated = TypeAdapter(list[NativeSubjectGate]).validate_python(
        [{key: row[key] for key in ("label", "threshold", "margin")} for row in rows]
    )
    by_label: dict[str, NativeSubjectGate] = {}
    for gate in validated:
        if by_label.setdefault(gate.label, gate) != gate:
            raise ValueError("conflicting gates for the same native label")
    return list(by_label.values())


def read_execution_observation(
    root: Path, execution_id: str, deployment: str, attempt: str | None
) -> ObservationArchive:
    args = [
        "--archive",
        str(root),
        "show-n04",
        "--execution-id=" + execution_id,
        "--deployment=" + deployment,
    ]
    if attempt is not None:
        args.append("--attempt=" + attempt)
    result = _invoke("execution_cli", args)
    if result.returncode:
        raise _failure(result)
    view = ObservationArchive.model_validate_json(result.stdout)
    if (view.execution_id, view.deployment_digest) != (execution_id, deployment) or (
        attempt != (view.detail.archive_id if view.detail else None)
    ):
        raise ValueError("foreign N04 archive readback")
    return view
