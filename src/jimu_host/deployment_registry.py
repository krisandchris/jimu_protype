"""Persistent build and binding receipts at the host composition boundary."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from jimu.compiler import compile_bundle
from jimu.contracts import (
    AssetVersionRef,
    BoundDeployment,
    BundleEngineeringManifest,
    ComparatorPolicyLock,
    CompiledBundle,
    DeploymentBindFailure,
    GraphCompilationSettings,
    GraphEngineeringManifest,
    NodeAdapterBinding,
    StrictModel,
)
from jimu.contracts.base import revalidate
from jimu.contracts.bundle import BundleCompileIssue
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.control_plane import AssetLibrary
from jimu.runtime.adapters import AdapterRegistry
from jimu.runtime.bindings import bind_deployment


class BuildConfiguration(StrictModel):
    """Version-controlled authoring inputs to the existing Bundle compiler."""

    configuration_id: Identifier
    version: Identifier
    compiler_version: Literal["M2.2/1", "M3.1/2"]
    engineering_manifest: BundleEngineeringManifest
    graph_settings: GraphCompilationSettings | None

    @model_validator(mode="after")
    def check_protocol(self) -> Self:
        if (self.compiler_version == "M3.1/2") != (self.graph_settings is not None):
            raise ValueError("graph settings are required exactly for M3.1/2")
        return self

    @property
    def ref(self) -> AssetVersionRef:
        return AssetVersionRef(
            asset_id=self.configuration_id,
            version=self.version,
            content_hash=digest(self),
        )


class BuildRecord(StrictModel):
    build_digest: Digest
    release_ref: AssetVersionRef
    configuration_ref: AssetVersionRef
    configuration: BuildConfiguration
    bundle_digest: Digest | None
    bundle_bytes_digest: Digest | None
    errors: list[BundleCompileIssue]

    @model_validator(mode="after")
    def check_record(self) -> Self:
        if self.configuration_ref != self.configuration.ref or (
            self.build_digest
            != digest(["jimu/build/1", self.release_ref, self.configuration_ref])
        ):
            raise ValueError("build identity mismatch")
        if (self.bundle_digest is None) != (self.bundle_bytes_digest is None) or (
            self.bundle_digest is None
        ) != bool(self.errors):
            raise ValueError("build output disagrees with diagnostics")
        if self.errors != sorted(self.errors, key=lambda e: e.sort_key):
            raise ValueError("build diagnostics must be sorted")
        return self


class DeploymentApproval(StrictModel):
    expected_bundle_digest: Digest
    policy_lock: ComparatorPolicyLock


class BindRecord(StrictModel):
    attempt_digest: Digest
    build_digest: Digest
    approval: DeploymentApproval
    registry_id: str
    registry_revision: str
    installed_descriptors: list[NodeAdapterBinding]
    outcome: BoundDeployment | DeploymentBindFailure

    @model_validator(mode="after")
    def check_record(self) -> Self:
        keys = [item.key for item in self.installed_descriptors]
        if keys != sorted(set(keys)):
            raise ValueError("registry descriptors must be unique and ordered")
        if self.attempt_digest != digest(
            ["jimu/bind/1", self.model_dump(exclude={"attempt_digest"})]
        ):
            raise ValueError("binding attempt identity mismatch")
        if isinstance(self.outcome, BoundDeployment):
            snapshot = self.outcome.registry_snapshot_ref
            if (
                self.outcome.bundle_digest != self.approval.expected_bundle_digest
                or self.outcome.policy_lock != self.approval.policy_lock
                or snapshot.registry_id != self.registry_id
                or snapshot.revision != self.registry_revision
                or snapshot.snapshot_digest
                != digest(
                    [
                        "M3.1/registry/1",
                        self.registry_id,
                        self.registry_revision,
                        self.installed_descriptors,
                    ]
                )
            ):
                raise ValueError("deployment receipt disagrees with binding inputs")
        return self

    @property
    def deployment_digest(self) -> str | None:
        if isinstance(self.outcome, BoundDeployment):
            return self.outcome.deployment_digest
        return None


class DeploymentTrace(StrictModel):
    binding: BindRecord
    build: BuildRecord

    @model_validator(mode="after")
    def check_trace(self) -> Self:
        if self.binding.build_digest != self.build.build_digest:
            raise ValueError("deployment trace build identity mismatch")
        if isinstance(self.binding.outcome, BoundDeployment) and (
            self.binding.outcome.bundle_digest != self.build.bundle_digest
        ):
            raise ValueError("deployment trace Bundle identity mismatch")
        return self


class RegistryError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class DeploymentRegistry:
    """SQLite ledger. Each operation owns its connection and commit."""

    def __init__(self, path: str | Path) -> None:
        self._path = path
        with closing(self._connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS engineering_revisions (
                    configuration_id TEXT NOT NULL,
                    version TEXT NOT NULL,
                    body BLOB NOT NULL,
                    PRIMARY KEY (configuration_id, version)
                );
                CREATE TABLE IF NOT EXISTS builds (
                    digest TEXT PRIMARY KEY NOT NULL,
                    body BLOB NOT NULL,
                    bundle BLOB
                );
                CREATE TABLE IF NOT EXISTS binding_attempts (
                    digest TEXT PRIMARY KEY NOT NULL,
                    build_digest TEXT NOT NULL REFERENCES builds(digest),
                    deployment_digest TEXT,
                    body BLOB NOT NULL
                );
                CREATE INDEX IF NOT EXISTS binding_attempts_by_deployment
                    ON binding_attempts(deployment_digest, digest);
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._path, timeout=30)
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def build(
        self,
        library: AssetLibrary,
        release_ref: AssetVersionRef,
        configuration: BuildConfiguration,
    ) -> BuildRecord:
        configuration = revalidate(BuildConfiguration, configuration)
        release_ref = revalidate(AssetVersionRef, release_ref)
        result = compile_bundle(
            library.export_snapshot(release_ref),
            engineering_manifest=configuration.engineering_manifest,
            compiler_version=configuration.compiler_version,
            graph_settings=configuration.graph_settings,
        )
        bundle = result.bundle
        wire = canonical_bytes(bundle) if bundle is not None else None
        record = BuildRecord(
            build_digest=digest(["jimu/build/1", release_ref, configuration.ref]),
            release_ref=release_ref,
            configuration_ref=configuration.ref,
            configuration=configuration,
            bundle_digest=bundle.bundle_digest if bundle is not None else None,
            bundle_bytes_digest=_bytes_digest(wire) if wire is not None else None,
            errors=result.errors,
        )
        _validate_bundle(record, wire)
        config_wire = canonical_bytes(configuration)
        body = canonical_bytes(record)
        key = (configuration.configuration_id, configuration.version)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT body FROM engineering_revisions "
                "WHERE configuration_id=? AND version=?",
                key,
            ).fetchone()
            if prior is None:
                db.execute(
                    "INSERT INTO engineering_revisions VALUES (?,?,?)",
                    (*key, config_wire),
                )
            elif prior[0] != config_wire:
                raise RegistryError("configuration_conflict", repr(key))
            prior = db.execute(
                "SELECT body,bundle FROM builds WHERE digest=?",
                (record.build_digest,),
            ).fetchone()
            if prior is None:
                db.execute(
                    "INSERT INTO builds VALUES (?,?,?)",
                    (record.build_digest, body, wire),
                )
            elif tuple(prior) != (body, wire):
                raise RegistryError("build_conflict", record.build_digest)
        return record

    def _read_build(self, build_digest: str) -> tuple[BuildRecord, bytes | None]:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT body,bundle FROM builds WHERE digest=?",
                (build_digest,),
            ).fetchone()
            if row is None:
                raise RegistryError("build_not_found", build_digest)
            record = BuildRecord.model_validate_json(row[0])
            key = (record.configuration_ref.asset_id, record.configuration_ref.version)
            configuration = db.execute(
                "SELECT body FROM engineering_revisions "
                "WHERE configuration_id=? AND version=?",
                key,
            ).fetchone()
        if (
            record.build_digest != build_digest
            or canonical_bytes(record) != row[0]
            or configuration is None
            or configuration[0] != canonical_bytes(record.configuration)
        ):
            raise RegistryError("build_integrity_error", build_digest)
        return record, row[1]

    def get_build(self, build_digest: str) -> BuildRecord:
        record, wire = self._read_build(build_digest)
        _validate_bundle(record, wire)
        return record

    def export_bundle(self, build_digest: str) -> bytes:
        record, wire = self._read_build(build_digest)
        _validate_bundle(record, wire)
        if wire is None:
            raise RegistryError("build_blocked", build_digest)
        return wire

    def bind(
        self,
        build_digest: str,
        approval: DeploymentApproval,
        registry: AdapterRegistry,
    ) -> BindRecord:
        approval = revalidate(DeploymentApproval, approval)
        record, wire = self._read_build(build_digest)
        bundle = _validate_bundle(record, wire)
        if bundle is None:
            raise RegistryError("build_blocked", build_digest)
        outcome = bind_deployment(
            bundle,
            expected_bundle_digest=approval.expected_bundle_digest,
            policy_lock=approval.policy_lock,
            registry=registry,
        )
        payload = dict(
            build_digest=build_digest,
            approval=approval,
            registry_id=registry.registry_id,
            registry_revision=registry.revision,
            installed_descriptors=[
                s.descriptor for _, s in sorted(registry.slots.items())
            ],
            outcome=outcome,
        )
        attempt = BindRecord.model_validate(
            {**payload, "attempt_digest": digest(["jimu/bind/1", payload])}
        )
        body = canonical_bytes(attempt)
        key = (attempt.attempt_digest, build_digest, attempt.deployment_digest)
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT digest,build_digest,deployment_digest,body "
                "FROM binding_attempts WHERE digest=?",
                (attempt.attempt_digest,),
            ).fetchone()
            if prior is None:
                db.execute(
                    "INSERT INTO binding_attempts VALUES (?,?,?,?)", (*key, body)
                )
            elif tuple(prior) != (*key, body):
                raise RegistryError("binding_conflict", attempt.attempt_digest)
        return attempt

    def get_attempt(self, attempt_digest: str) -> DeploymentTrace:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT digest,build_digest,deployment_digest,body "
                "FROM binding_attempts WHERE digest=?",
                (attempt_digest,),
            ).fetchone()
        if row is None:
            raise RegistryError("attempt_not_found", attempt_digest)
        return self._trace(*row)

    def get_deployment(self, deployment_digest: str) -> list[DeploymentTrace]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT digest,build_digest,deployment_digest,body "
                "FROM binding_attempts WHERE deployment_digest=? ORDER BY digest",
                (deployment_digest,),
            ).fetchall()
        if not rows:
            raise RegistryError("deployment_not_found", deployment_digest)
        return [self._trace(*row) for row in rows]

    def _trace(
        self,
        attempt_digest: str,
        build_digest: str,
        deployment_digest: str | None,
        body: bytes,
    ) -> DeploymentTrace:
        attempt = BindRecord.model_validate_json(body)
        if (
            attempt.attempt_digest,
            attempt.build_digest,
            attempt.deployment_digest,
        ) != (attempt_digest, build_digest, deployment_digest) or canonical_bytes(
            attempt
        ) != body:
            raise RegistryError("binding_integrity_error", attempt_digest)
        record, wire = self._read_build(build_digest)
        bundle = _validate_bundle(record, wire)
        if isinstance(attempt.outcome, BoundDeployment):
            manifest = bundle.engineering_manifest if bundle is not None else None
            if (
                not isinstance(manifest, GraphEngineeringManifest)
                or attempt.outcome.bindings != manifest.graph.bindings
                or attempt.outcome.execution_config_digest
                != manifest.execution_config_digest
                or not set(manifest.graph.bindings)
                <= set(attempt.installed_descriptors)
                or bundle is None
                or attempt.outcome.policy_lock != bundle.policy_lock
            ):
                raise RegistryError("binding_integrity_error", attempt_digest)
        return DeploymentTrace(binding=attempt, build=record)


def _validate_bundle(record: BuildRecord, wire: bytes | None) -> CompiledBundle | None:
    if wire is None and record.bundle_digest is None:
        return None
    if wire is None or _bytes_digest(wire) != record.bundle_bytes_digest:
        raise RegistryError("bundle_integrity_error", record.build_digest)
    bundle = CompiledBundle.model_validate_json(wire)
    manifest = bundle.engineering_manifest
    configuration = record.configuration
    base_manifest = BundleEngineeringManifest.model_validate(
        manifest.model_dump(include=set(BundleEngineeringManifest.model_fields))
    )
    graph = manifest.graph if isinstance(manifest, GraphEngineeringManifest) else None
    if (
        canonical_bytes(bundle) != wire
        or bundle.bundle_digest != record.bundle_digest
        or bundle.source_snapshot_ref != record.release_ref
        or bundle.compiler_version != configuration.compiler_version
        or base_manifest != configuration.engineering_manifest
        or graph != configuration.graph_settings
    ):
        raise RegistryError("bundle_integrity_error", record.build_digest)
    return bundle


def _bytes_digest(wire: bytes) -> str:
    return "sha256:" + hashlib.sha256(wire).hexdigest()
