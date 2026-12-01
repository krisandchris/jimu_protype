"""Workbench views of durable host bindings and operator-owned point settings."""

import os
from contextlib import closing
from json import dumps
from pathlib import Path
from sqlite3 import Connection, connect
from sqlite3 import Error as SQLiteError
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, cast, get_args

from fastapi import APIRouter, HTTPException
from pydantic import Field

from jimu.compiler import compile_bundle
from jimu.contracts import AssetVersionRef, BoundDeployment, CompiledBundle, StrictModel
from jimu.contracts.canonical import digest
from jimu.contracts.snapshot_values import Digest
from jimu.control_plane.evaluation_store import table_exists
from jimu.runtime.disposition import DeploymentPolicies, PolicyReceipt, UnknownPolicy

from .host_cli import (
    EngineeringRevision,
    HostCommandError,
    InstallApproval,
    InstallTrace,
    install_release,
    read_install,
    read_registered_bundle,
    verify_build_admission,
)
from .launch_evaluations import (
    LAUNCH_CONFIGURATION,
    InstallEvaluation,
    prepare_launch,
    read_launch,
)
from .scenes import (
    SceneGateRequest,
    SceneIdentity,
    read_scene,
    resolve_scene_gate,
    scene_engineering,
)
from .workbench import (
    AdmissionErrorCode,
    AdmissionViolation,
    GateConflict,
    Library,
    Policies,
)

router = APIRouter(
    prefix="/api/v1/operations", responses={503: {"model": GateConflict}}
)
PointName = Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]
LaunchStatus = Literal["recorded", "missing", "unavailable", "not_applicable"]


class InstallRequest(StrictModel):
    release_ref: AssetVersionRef
    bundle_digest: Digest
    approval: InstallApproval
    unknown_policy: UnknownPolicy


class InstallReceipt(StrictModel):
    trace: InstallTrace
    policy: PolicyReceipt | None
    policy_status: Literal[
        "registered",
        "not_registered",
        "not_applicable",
        "registration_failed",
        "storage_unavailable",
    ]
    requested_unknown_policy: UnknownPolicy | None = None
    launch_status: LaunchStatus
    launch_evaluation: InstallEvaluation | None


class PolicyRegistration(StrictModel):
    attempt_digest: Digest
    deployment_digest: Digest
    unknown_policy: UnknownPolicy


class PointScope(StrictModel):
    deployment_digest: Digest
    project: PointName
    point: PointName


class PointSettings(PointScope):
    policy_digest: Digest
    schedule: str = Field(min_length=1, max_length=160, pattern=r"\S")
    alert_level: Literal["high", "medium", "low"]
    desired_unknown_policy: UnknownPolicy


class PointRecord(PointSettings):
    revision: int = Field(gt=0)


class PointUpdate(StrictModel):
    settings: PointSettings
    expected_revision: int = Field(ge=0)


class OperationsCatalog(StrictModel):
    registry_status: Literal["available", "unconfigured"]
    settings_status: Literal["available", "unconfigured"]
    feedback_index_configured: bool
    attempts: list[InstallReceipt]
    points: list[PointRecord]


def _configured(name: str) -> Path | None:
    path = os.getenv(name)
    return Path(path).resolve() if path else None


_ADMISSION_CONFLICTS = frozenset(get_args(AdmissionErrorCode))


def _host_admission_error(exc: HostCommandError, ref: AssetVersionRef | None) -> None:
    if exc.code in _ADMISSION_CONFLICTS:
        violation = AdmissionViolation(
            code=cast(AdmissionErrorCode, exc.code),
            message=str(exc),
            release_ref=ref,
            report_ref=exc.report_ref,
        )
        raise HTTPException(
            409,
            violation.model_dump(mode="json", exclude_none=True),
        ) from exc


def _readonly(path: Path) -> Connection:
    return connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def _policy_receipts(path: Path | None) -> list[PolicyReceipt]:
    if path is None or not path.exists():
        return []
    with closing(_readonly(path)) as db:
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='dispositions' AND type='table'"
        ).fetchone()
        if exists is None:
            return []
        rows = db.execute("SELECT id,receipt,bundle FROM dispositions ORDER BY id")
        result = []
        for key, body, bundle_wire in rows:
            receipt = PolicyReceipt.model_validate_json(body)
            bundle = CompiledBundle.model_validate_json(bundle_wire)
            bound = receipt.deployment
            if (
                receipt.policy_digest != key
                or bundle.bundle_hash != bound.bundle_digest
                or key
                != digest(
                    [
                        "unknown-disposition/1",
                        bound.deployment_digest,
                        receipt.unknown_policy,
                    ]
                )
            ):
                raise ValueError("persisted policy identity mismatch")
            result.append(receipt)
    return result


def _preflight_policy_store(policies: DeploymentPolicies) -> None:
    try:
        with closing(connect(policies.path, timeout=1)) as db:
            db.execute("BEGIN IMMEDIATE")
            version = int(db.execute("PRAGMA main.user_version").fetchone()[0])
            # A reserved lock can succeed on a read-only file. Write the same
            # header value to exercise the real database, then roll it back.
            db.execute(f"PRAGMA main.user_version = {version}")
            if db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='dispositions'"
            ).fetchone():
                db.execute("SELECT id,receipt,bundle FROM dispositions LIMIT 0")
            db.rollback()
        _policy_receipts(policies.path)
    except (SQLiteError, OSError, ValueError) as exc:
        raise HTTPException(503, "policy_store_preflight_failed") from exc


def _register_policy(
    ledger: Path,
    trace: InstallTrace,
    bundle: CompiledBundle,
    policies: DeploymentPolicies,
    unknown_policy: UnknownPolicy,
) -> InstallReceipt:
    bound = trace.binding.outcome
    launch_status, launch = _launch_readback(ledger, policies.path, trace)
    if not isinstance(bound, BoundDeployment):
        return InstallReceipt(
            trace=trace,
            policy=None,
            policy_status="not_applicable",
            launch_status=launch_status,
            launch_evaluation=launch,
        )
    if (
        bound.bundle_digest != bundle.bundle_hash
        or bundle.source_snapshot_ref != trace.build.release_ref
    ):
        raise HTTPException(409, "policy_bundle_identity_mismatch")
    try:
        receipt = policies.register(bound, bundle, unknown_policy)
        if receipt not in _policy_receipts(policies.path):
            raise ValueError("registered disposition differs from durable readback")
    except (OSError, SQLiteError, ValueError):
        return InstallReceipt(
            trace=trace,
            policy=None,
            policy_status="registration_failed",
            requested_unknown_policy=unknown_policy,
            launch_status=launch_status,
            launch_evaluation=launch,
        )
    return InstallReceipt(
        trace=trace,
        policy=receipt,
        policy_status="registered",
        launch_status=launch_status,
        launch_evaluation=launch,
    )


def _launch_readback(
    ledger: Path, legacy_store: Path | None, trace: InstallTrace
) -> tuple[LaunchStatus, InstallEvaluation | None]:
    if trace.binding.deployment_digest is None:
        return "not_applicable", None
    try:
        launch = read_launch(ledger, legacy_store, trace)
    except (OSError, SQLiteError, ValueError):
        return "unavailable", None
    return ("recorded", launch) if launch is not None else ("missing", None)


def _point_records(path: Path | None) -> list[PointRecord]:
    if path is None or not path.is_file():
        return []
    with closing(_readonly(path)) as db:
        if not table_exists(db, "point_settings"):
            return []
        rows = db.execute(
            "SELECT deployment,project,point,revision,body FROM point_settings "
            "ORDER BY deployment,project,point"
        )
        output = []
        for deployment, project, point, revision, wire in rows:
            row = PointRecord.model_validate_json(wire)
            if (row.deployment_digest, row.project, row.point, row.revision) != (
                deployment,
                project,
                point,
                revision,
            ):
                raise ValueError("persisted point identity mismatch")
            output.append(row)
        return output


@router.get("", operation_id="listOperations")
def list_operations() -> OperationsCatalog:
    registry_path = _configured("JIMU_DEPLOYMENT_DB")
    settings_path = _configured("JIMU_OPERATIONS_DB")
    archive = _configured("JIMU_EXECUTION_ARCHIVE")
    attempts: list[InstallReceipt] = []
    if registry_path is not None and registry_path.is_file():
        with closing(_readonly(registry_path)) as db:
            keys = (
                db.execute(
                    # The append order determines the first successful deployment
                    # for identical release, Bundle and installation locks.
                    "SELECT digest FROM binding_attempts ORDER BY rowid"
                ).fetchall()
                if table_exists(db, "binding_attempts")
                else []
            )
        policy_path = _configured("JIMU_POLICY_DB")
        try:
            policies = _policy_receipts(policy_path)
            store_available = policy_path is not None
        except (OSError, SQLiteError, ValueError):
            policies = []
            store_available = False
        for (key,) in keys:
            try:
                trace = read_install(registry_path, key)
            except HostCommandError as exc:
                raise HTTPException(503, f"{exc.code}: {exc}") from exc
            launch_status, launch = _launch_readback(registry_path, policy_path, trace)
            matched: list[PolicyReceipt | None] = [
                p for p in policies if p.deployment == trace.binding.outcome
            ]
            status: Literal[
                "not_applicable", "not_registered", "storage_unavailable"
            ] = (
                "not_applicable"
                if trace.binding.deployment_digest is None
                else "not_registered"
                if store_available
                else "storage_unavailable"
            )
            attempts.extend(
                InstallReceipt(
                    trace=trace,
                    policy=p,
                    policy_status="registered" if p else status,
                    launch_status=launch_status,
                    launch_evaluation=launch,
                )
                for p in matched or [None]
            )
    return OperationsCatalog(
        registry_status="available" if registry_path else "unconfigured",
        settings_status="available" if settings_path else "unconfigured",
        feedback_index_configured=(
            _configured("JIMU_EXECUTION_INDEX") is not None
            and archive is not None
            and archive.is_dir()
        ),
        attempts=attempts,
        points=_point_records(settings_path),
    )


@router.post(
    "/bind",
    operation_id="bindInstalledRelease",
    responses={409: {"model": GateConflict}},
)
def bind_installed(
    body: InstallRequest,
    library: Library,
    policies: Policies,
) -> InstallReceipt:
    path = _configured("JIMU_DEPLOYMENT_DB")
    if path is None:
        raise HTTPException(503, "deployment_registry_unavailable")
    installation = os.getenv("JIMU_REGISTRY_FACTORY")
    if not installation:
        raise HTTPException(503, "installed_registry_unavailable")
    source = read_scene(SceneIdentity(ref=body.release_ref), library)
    bundle = next(
        (b for b in source.bundles if b.bundle_hash == body.bundle_digest), None
    )
    if bundle is None:
        raise HTTPException(409, "compiled_bundle_not_found_for_release")
    gate, evidence = resolve_scene_gate(
        SceneGateRequest(snapshot_json=source.snapshot_json), library
    )
    if not gate.ready:
        raise HTTPException(409, gate.model_dump(mode="json"))
    engineering = scene_engineering()
    checked = compile_bundle(
        source.snapshot_json,
        compiler_version=engineering.compiler_version,
        engineering_manifest=engineering.engineering_manifest,
        graph_settings=engineering.graph_settings,
    )
    if checked.bundle is None:
        raise HTTPException(
            409, [item.model_dump(mode="json") for item in checked.errors]
        )
    if checked.bundle.bundle_digest != bundle.bundle_hash:
        raise HTTPException(409, "engineering_changed_recompile_selected_release")
    if policies.path.exists():
        _preflight_policy_store(policies)
    try:
        launch = prepare_launch(
            source.ref,
            bundle.bundle_hash,
            digest(engineering),
            body.approval,
            gate.offline,
            evidence,
            gate.evaluation_reports,
        )
    except (OSError, SQLiteError, ValueError) as exc:
        raise HTTPException(503, "launch_evaluation_store_write_failed") from exc
    configuration = EngineeringRevision(
        configuration_id=LAUNCH_CONFIGURATION,
        version=digest(launch)[7:],
        compiler_version=engineering.compiler_version,
        engineering_manifest=engineering.engineering_manifest,
        graph_settings=engineering.graph_settings,
    )
    try:
        with TemporaryDirectory(prefix="jimu-deployment-request-") as temporary:
            request = Path(temporary) / "install.json"
            request.write_text(
                dumps(
                    {
                        "configuration": configuration.model_dump(mode="json"),
                        "approval": body.approval.model_dump(mode="json"),
                        "launch": launch.model_dump(mode="json"),
                    }
                ),
                encoding="utf-8",
            )
            trace = install_release(
                path, request, installation, library.path, policies.path
            )
    except HostCommandError as exc:
        _host_admission_error(exc, body.release_ref)
        if exc.code == "engineering_changed_recompile_selected_release":
            raise HTTPException(409, exc.code) from exc
        if exc.code == "launch_evaluation_store_write_failed":
            raise HTTPException(503, exc.code) from exc
        status = (
            409
            if exc.code
            in {"configuration_conflict", "build_conflict", "binding_conflict"}
            else 503
        )
        raise HTTPException(status, f"{exc.code}: {exc}") from exc
    return _register_policy(path, trace, bundle, policies, body.unknown_policy)


@router.put(
    "/policy",
    operation_id="registerBoundPolicy",
    responses={409: {"model": GateConflict}},
)
def register_bound_policy(
    body: PolicyRegistration, policies: Policies
) -> InstallReceipt:
    path = _configured("JIMU_DEPLOYMENT_DB")
    if path is None or not path.is_file():
        raise HTTPException(503, "deployment_registry_unavailable")
    ref: AssetVersionRef | None = None
    try:
        trace = read_install(path, body.attempt_digest)
        ref = trace.build.release_ref
        if trace.binding.deployment_digest != body.deployment_digest:
            raise HTTPException(409, "policy_deployment_identity_mismatch")
        verify_build_admission(
            path, trace.build.build_digest, _configured("JIMU_ASSET_DB"), policies.path
        )
        bundle = read_registered_bundle(path, trace.build.build_digest)
    except HostCommandError as exc:
        _host_admission_error(exc, ref)
        status = 409 if exc.code == "attempt_not_found" else 503
        raise HTTPException(status, f"{exc.code}: {exc}") from exc
    return _register_policy(path, trace, bundle, policies, body.unknown_policy)


@router.put(
    "/point", operation_id="savePointSettings", responses={409: {"model": GateConflict}}
)
def save_point(body: PointUpdate) -> PointRecord:
    path = _configured("JIMU_OPERATIONS_DB")
    if path is None:
        raise HTTPException(503, "point_settings_unavailable")
    settings = body.settings
    registered = list_operations()
    if not any(
        row.policy
        and row.policy.policy_digest == settings.policy_digest
        and row.policy.deployment.deployment_digest == settings.deployment_digest
        for row in registered.attempts
    ):
        raise HTTPException(409, "point_requires_registered_deployment_policy")
    if body.expected_revision != 0 and not path.exists():
        raise HTTPException(409, "point_settings_revision_conflict")
    key = (settings.deployment_digest, settings.project, settings.point)
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "CREATE TABLE IF NOT EXISTS point_settings (deployment TEXT, project TEXT, "
            "point TEXT, revision INTEGER NOT NULL, body TEXT NOT NULL, "
            "PRIMARY KEY(deployment,project,point))"
        )
        existing = db.execute(
            "SELECT revision FROM point_settings "
            "WHERE deployment=? AND project=? AND point=?",
            key,
        ).fetchone()
        revision = existing[0] if existing else 0
        if revision != body.expected_revision:
            raise HTTPException(409, "point_settings_revision_conflict")
        record = PointRecord(**settings.model_dump(), revision=revision + 1)
        db.execute(
            "INSERT INTO point_settings VALUES (?,?,?,?,?) "
            "ON CONFLICT(deployment,project,point) DO UPDATE SET "
            "revision=excluded.revision,body=excluded.body",
            (*key, record.revision, record.model_dump_json()),
        )
    return record
