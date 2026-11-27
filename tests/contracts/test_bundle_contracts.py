import json

import pytest
from pydantic import ValidationError

from jimu import contracts
from jimu.contracts.canonical import digest
from jimu.contracts.verify_schemas import M2_2_REQUIRED_SCHEMAS, export_schemas
from tests.bundle_samples import (
    engineering_locks,
    image_plan,
    materialize,
    release_sample,
)


def test_m22_inventory_recursive_schema_and_compiled_wire_round_trip():
    inventory = export_schemas()
    assert len(M2_2_REQUIRED_SCHEMAS) == 27
    for qualified in M2_2_REQUIRED_SCHEMAS:
        cls = getattr(contracts, qualified.rsplit(".", 1)[-1])
        assert cls.model_json_schema() == inventory[qualified]
    bundle = materialize(release_sample())
    raw = json.loads(bundle.model_dump_json())
    assert not {
        "entry_id",
        "target_instance_id",
        "tool_run_id",
        "image_execution_id",
    } & set(walk_keys(raw))
    assert raw["compiler_version"] == "M2.2/1"
    assert (
        raw["policy_lock"]["ranking_policy_ref"]
        == bundle.ranking_policy.asset_ref.model_dump()
    )
    assert bundle.bundle_hash == digest(
        {k: v for k, v in raw.items() if k != "bundle_hash"}
    )
    assert image_plan(bundle).bundle_digest == bundle.bundle_hash
    with pytest.raises(TypeError):
        bundle.n05_plan.steps[0].input_binding["mask"].append(4)
    with pytest.raises(TypeError):
        bundle.category_catalog.entries.clear()
    with pytest.raises(TypeError):
        bundle.rules[0].compiled_ast.bindings.pop()


def walk_keys(item):
    if isinstance(item, dict):
        for key, value in item.items():
            yield key
            yield from walk_keys(value)
    elif isinstance(item, list):
        for value in item:
            yield from walk_keys(value)


@pytest.mark.parametrize(
    ("defect", "message"),
    [
        ("malformed_hash", "pattern"),
        ("stale_seal", "bundle_hash"),
        ("empty_catalog", "at least 1 item"),
        ("dangling_template", "dangling template"),
        ("duplicate_template", "template steps"),
        ("entry_in_template", "Extra inputs"),
        ("dangling_predecessor", "dangling step"),
        ("unregistered_field", "locked question"),
        ("incomplete_sources", "N04 sources"),
        ("policy_mismatch", "policy revisions"),
        ("unknown_active", "active categories"),
        ("extra", "Extra inputs"),
    ],
)
def test_sealed_bundle_rejects_broken_internal_references(defect, message):
    bundle = materialize(release_sample())
    raw = bundle.model_dump()
    n05 = raw["n05_plan"]
    if defect == "empty_catalog":
        raw["category_catalog"]["entries"] = []
    elif defect == "dangling_template":
        raw["rules"][0]["tool_bindings"][0]["template_step_id"] = "absent"
    elif defect == "duplicate_template":
        n05["steps"] *= 2
    elif defect == "entry_in_template":
        n05["steps"][0]["entry_id"] = "physical"
    elif defect == "dangling_predecessor":
        n05["steps"][0]["dependency_template_step_ids"] = ["absent"]
    elif defect == "unregistered_field":
        raw["n04_plan"]["entries"][0]["field_key"] = "absent"
    elif defect == "incomplete_sources":
        raw["n04_plan"]["entries"][0]["sources"].pop(0)
    elif defect == "policy_mismatch":
        raw["policy_lock"]["ranking_policy_ref"]["content_hash"] = "sha256:" + "0" * 64
    elif defect == "unknown_active":
        raw["active_category_ids"].append("unknown")
    elif defect == "extra":
        raw["final_decision"] = True
    n05["compiled_tool_plan_digest"] = digest([n05["compiler_version"], n05["steps"]])
    raw["bundle_hash"] = digest({k: v for k, v in raw.items() if k != "bundle_hash"})
    if defect == "malformed_hash":
        raw["bundle_hash"] = "not-a-digest"
    elif defect == "stale_seal":
        raw["ranking_policy"]["policy_description"] += " (edited)"
    with pytest.raises(ValidationError, match=message):
        contracts.CompiledBundle.model_validate_json(json.dumps(raw))


def test_reloaded_physical_plan_rejects_duplicate_entries_and_stale_identity():
    plan = image_plan(materialize(release_sample(tool_scope="TARGET"))).tool_plan
    for defect in ("duplicate", "renamed", "dangling", "wrong_template"):
        raw = plan.model_dump()
        if defect == "duplicate":
            raw["entries"] *= 2
        elif defect == "dangling":
            raw["entries"][0]["dependency_entry_ids"] = ["unplanned"]
        elif defect == "wrong_template":
            raw["entries"][0]["tool_ref"]["content_hash"] = digest("another tool")
        else:
            raw["entries"][0]["target_instance_id"] = "another"
        raw["runtime_tool_plan_hash"] = digest(
            [
                raw["compiled_tool_plan_digest"],
                raw["image_execution_id"],
                raw["entries"],
            ]
        )
        with pytest.raises(ValidationError):
            contracts.ExecutableToolPlan.model_validate(raw)


def test_external_engineering_locks_and_quality_policy_survive_bundle_seal():
    snapshot = release_sample()
    manifest = engineering_locks()
    bundle = materialize(snapshot, engineering_manifest=manifest)
    assert bundle.engineering_manifest == manifest
    assert bundle.bundle_hash == materialize(snapshot).bundle_hash
    wire = manifest.model_dump()
    wire["model_binding_refs"].reverse()
    reordered = contracts.BundleEngineeringManifest.model_validate(wire)
    assert (
        materialize(snapshot, engineering_manifest=reordered).model_dump_json()
        == bundle.model_dump_json()
    )
    wire["adapter_refs"][0]["content_hash"] = digest("new implementation")
    changed = contracts.BundleEngineeringManifest.model_validate(wire)
    assert (
        materialize(snapshot, engineering_manifest=changed).bundle_hash
        != bundle.bundle_hash
    )
    wire["image_quality_policy"]["degraded_action"] = "continue"
    with pytest.raises(ValidationError, match="quality policy content hash"):
        contracts.BundleEngineeringManifest.model_validate(wire)


@pytest.mark.parametrize(
    ("kind", "field", "old", "new"),
    [
        ("ranking_policy", "min_candidate_score", 0.6, 1.0),
        ("mapping_policy", "margin", 0.1, 0.7),
        ("mapping_policy", "empty_ranking_non_violation_threshold", 0.75, 0.95),
    ],
)
def test_resealing_bundle_cannot_replace_policy_body_under_original_locks(
    kind, field, old, new
):
    raw = materialize(release_sample()).model_dump()
    assert raw[kind][field] == old
    raw[kind][field] = new
    raw["bundle_hash"] = digest({k: v for k, v in raw.items() if k != "bundle_hash"})
    with pytest.raises(ValidationError, match=kind + " policy revisions"):
        contracts.CompiledBundle.model_validate(raw)
    with pytest.raises(ValidationError, match=kind + " policy revisions"):
        contracts.CompiledBundle.model_validate_json(json.dumps(raw))


@pytest.mark.parametrize("kind", ["ranking_policy", "mapping_policy"])
def test_resealing_bundle_requires_the_same_policy_revision_in_source_assets(kind):
    raw = materialize(release_sample()).model_dump()
    lock = next(a["ref"] for a in raw["source_assets"] if a["asset_type"] == kind)
    lock["content_hash"] = digest("different revision")
    raw["bundle_hash"] = digest({k: v for k, v in raw.items() if k != "bundle_hash"})
    with pytest.raises(ValidationError, match=kind + " policy revisions"):
        contracts.CompiledBundle.model_validate(raw)


@pytest.mark.parametrize("omit", [True, False])
def test_resealed_bundle_requires_an_engineering_manifest_on_read(omit):
    raw = materialize(release_sample()).model_dump()
    if omit:
        del raw["engineering_manifest"]
    else:
        raw["engineering_manifest"] = None
    raw["bundle_hash"] = digest({k: v for k, v in raw.items() if k != "bundle_hash"})
    with pytest.raises(ValidationError, match="engineering_manifest"):
        contracts.CompiledBundle.model_validate(raw)


def test_image_plan_rejects_wrong_task_identity_or_inactive_physical_target():
    plan = image_plan(materialize(release_sample(tool_scope="TARGET")))
    for key in ("task_id", "active_evaluations"):
        raw = plan.model_dump()
        if key == "task_id":
            raw["observation_tasks"][0]["task_id"] = "other"
        else:
            raw["active_evaluations"].clear()
            raw["observation_tasks"].clear()
        raw["target_planning_snapshot_hash"] = digest(
            {k: v for k, v in raw.items() if k != "target_planning_snapshot_hash"}
        )
        with pytest.raises(
            ValidationError, match="invalid target or source|outside active"
        ):
            contracts.BundleImagePlan.model_validate(raw)
