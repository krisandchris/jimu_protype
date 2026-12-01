"""Verify installation receipts both at deployment and before the first image call."""

from collections.abc import Mapping

from jimu.contracts import (
    AssetVersionRef,
    BoundDeployment,
    ComparatorPolicyLock,
    CompiledBundle,
    DeploymentBindFailure,
    GraphEngineeringManifest,
    RegistrySnapshotRef,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.graph_engineering import BindCode

from .adapters import AdapterRegistry

_METHODS = {
    "n01": "assess",
    "n02": "select",
    "n03": "ground",
    "n04": "observe",
    "n05": "execute",
    "n06": "invoke",
    "hook": "execute",
}


def policy_matches(left: ComparatorPolicyLock, right: ComparatorPolicyLock) -> bool:
    try:
        return revalidate(ComparatorPolicyLock, left) == revalidate(
            ComparatorPolicyLock, right
        )
    except ValueError:
        return False


def graph_manifest(bundle: CompiledBundle) -> GraphEngineeringManifest:
    if not isinstance(bundle.engineering_manifest, GraphEngineeringManifest):
        raise ValueError("unsupported bundle version")
    return bundle.engineering_manifest


def _failure(
    code: BindCode,
    issues: list[str],
    expected: list[AssetVersionRef] | None = None,
    actual: list[AssetVersionRef] | None = None,
) -> DeploymentBindFailure:
    return DeploymentBindFailure(
        code=code,
        issues=sorted(issues),
        expected_refs=expected or [],
        actual_refs=actual or [],
    )


def bind_deployment(
    bundle: CompiledBundle | Mapping[str, object],
    *,
    expected_bundle_digest: str,
    policy_lock: ComparatorPolicyLock,
    registry: AdapterRegistry,
) -> BoundDeployment | DeploymentBindFailure:
    version = (
        bundle.compiler_version
        if isinstance(bundle, CompiledBundle)
        else bundle.get("compiler_version")
    )
    if version != "M3.1/2":
        return _failure("UNSUPPORTED_BUNDLE_VERSION", ["compiler_version"])
    try:
        bundle = revalidate(CompiledBundle, bundle)
        if bundle.bundle_digest != expected_bundle_digest:
            raise ValueError("bundle lock")
    except (TypeError, ValueError):
        return _failure("BUNDLE_DIGEST_MISMATCH", ["bundle_digest"])
    try:
        if not policy_matches(policy_lock, bundle.policy_lock):
            raise ValueError("policy lock")
    except (TypeError, ValueError):
        return _failure("PROVENANCE_MISMATCH", ["policy_lock"])
    manifest = graph_manifest(bundle)
    descriptors = [s.descriptor for _, s in sorted(registry.slots.items())]
    problems = []
    for b in manifest.graph.bindings:
        slot = registry.slots.get(b.key)
        if slot is None or slot.descriptor != b:
            problems.append("/".join(b.key))
            continue
        method = _METHODS.get(b.stage)
        if (
            b.stage == "n06" or (b.stage in ("n02", "n04") and b.io_version != "M3.1/1")
        ) and any(
            getattr(component, "io_version", "M3.1/1") != b.io_version
            for component in (slot.adapter, slot.renderer)
        ):
            problems.append("/".join(b.key) + "/io_version")
        if method and not callable(getattr(slot.adapter, method, None)):
            problems.append("/".join(b.key) + "/adapter")
        if (slot.renderer.revision if slot.renderer else None) != b.renderer_ref:
            problems.append("/".join(b.key) + "/renderer")
        if b.stage == "condition":
            from .conditions import ConditionEvaluator

            if (
                type(slot.adapter) is not ConditionEvaluator
                or slot.adapter.revision != b.implementation_ref
            ):
                problems.append("condition/evaluator")
    if problems:
        return _failure(
            "ENGINEERING_LOCK_MISMATCH",
            problems,
            [b.implementation_ref for b in manifest.graph.bindings],
            [b.implementation_ref for b in descriptors],
        )
    try:
        snap = RegistrySnapshotRef(
            registry_id=registry.registry_id,
            revision=registry.revision,
            snapshot_digest=digest(
                [
                    "M3.1/registry/1",
                    registry.registry_id,
                    registry.revision,
                    descriptors,
                ]
            ),
        )
        bindings = manifest.graph.bindings
        return BoundDeployment(
            compiler_version="M3.1/2",
            bundle_digest=bundle.bundle_hash,
            policy_lock=bundle.policy_lock,
            execution_config_digest=manifest.execution_config_digest,
            registry_snapshot_ref=snap,
            bindings=bindings,
            deployment_digest=digest(
                [
                    "M3.1/deployment/1",
                    "M3.1/2",
                    bundle.bundle_hash,
                    bundle.policy_lock,
                    manifest.execution_config_digest,
                    snap,
                    bindings,
                ]
            ),
        )
    except ValueError:
        return _failure("ENGINEERING_LOCK_MISMATCH", ["registry_snapshot"])
