"""Workbench views of durable host bindings and operator-owned point settings."""

import os
from contextlib import closing
from pathlib import Path
from sqlite3 import Connection, connect
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field

from jimu.contracts import AssetVersionRef, BoundDeployment, CompiledBundle, StrictModel
from jimu.contracts.canonical import digest
from jimu.contracts.snapshot_values import Digest
from jimu.runtime.disposition import PolicyReceipt, UnknownPolicy

from .host_cli import (
    EngineeringRevision,
    HostCommandError,
    InstallApproval,
    InstallTrace,
    bind_release,
    build_release,
    read_install,
)
from .scenes import SceneIdentity, check_scene_gate, read_scene, scene_engineering
from .workbench import Evidence, GateConflict, Library, Policies, Source

router = APIRouter(
    prefix="/api/v1/operations", responses={503: {"model": GateConflict}}
)
PointName = Annotated[str, Field(min_length=1, max_length=120, pattern=r"\S")]


class InstallRequest(StrictModel):
    release_ref: AssetVersionRef
    bundle_digest: Digest
    approval: InstallApproval
    unknown_policy: UnknownPolicy


class InstallReceipt(StrictModel):
    trace: InstallTrace
    policy: PolicyReceipt | None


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


def _readonly(path: Path) -> Connection:
    return connect(path.as_uri() + "?mode=ro", uri=True)


def _policy_receipts() -> list[PolicyReceipt]:
    path = _configured("JIMU_POLICY_DB")
    if path is None or not path.is_file():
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


def _point_records(path: Path | None) -> list[PointRecord]:
    if path is None or not path.is_file():
        return []
    with closing(_readonly(path)) as db:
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
            keys = db.execute(
                "SELECT digest FROM binding_attempts ORDER BY digest"
            ).fetchall()
        policies = _policy_receipts()
        for (key,) in keys:
            try:
                trace = read_install(registry_path, key)
            except HostCommandError as exc:
                raise HTTPException(503, f"{exc.code}: {exc}") from exc
            matched: list[PolicyReceipt | None] = [
                p for p in policies if p.deployment == trace.binding.outcome
            ]
            attempts.extend(
                InstallReceipt(trace=trace, policy=p) for p in matched or [None]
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
    evidence: Evidence,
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
    gate = check_scene_gate(Source(snapshot_json=source.snapshot_json), evidence)
    if not gate.ready:
        raise HTTPException(409, gate.model_dump(mode="json"))
    engineering = scene_engineering()
    configuration = EngineeringRevision(
        configuration_id="workbench-scene-engineering",
        version=digest(engineering)[7:],
        compiler_version=engineering.compiler_version,
        engineering_manifest=engineering.engineering_manifest,
        graph_settings=engineering.graph_settings,
    )
    try:
        with TemporaryDirectory(prefix="jimu-deployment-request-") as temporary:
            release_file = Path(temporary) / "release.json"
            engineering_file = Path(temporary) / "engineering.json"
            approval_file = Path(temporary) / "approval.json"
            release_file.write_text(source.ref.model_dump_json(), encoding="utf-8")
            engineering_file.write_text(
                configuration.model_dump_json(), encoding="utf-8"
            )
            approval_file.write_text(body.approval.model_dump_json(), encoding="utf-8")
            build = build_release(path, library.path, release_file, engineering_file)
            if build.errors:
                raise HTTPException(
                    409, [item.model_dump(mode="json") for item in build.errors]
                )
            if build.bundle_digest != bundle.bundle_hash:
                raise HTTPException(
                    409, "engineering_changed_recompile_selected_release"
                )
            attempt = bind_release(
                path, build.build_digest, approval_file, installation
            )
            trace = read_install(path, attempt.attempt_digest)
    except HostCommandError as exc:
        status = (
            409
            if exc.code
            in {"configuration_conflict", "build_conflict", "binding_conflict"}
            else 503
        )
        raise HTTPException(status, f"{exc.code}: {exc}") from exc
    bound = trace.binding.outcome
    return InstallReceipt(
        trace=trace,
        policy=policies.register(bound, bundle, body.unknown_policy)
        if isinstance(bound, BoundDeployment)
        else None,
    )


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
