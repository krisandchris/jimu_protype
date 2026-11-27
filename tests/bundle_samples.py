"""Real M2.1 publication locks for cross-layer M2.2 tests."""

import json

from jimu.compiler import compile_bundle
from jimu.contracts import (
    BundleEngineeringManifest,
    BundleImagePlan,
    CompiledBundle,
    ImageTargetCatalog,
    RuleTargetEvaluation,
    TargetReferenceEntry,
)
from jimu.contracts.canonical import digest
from jimu.control_plane import (
    DeclarativeSnapshot,
    RuleDefinition,
    validate_declarative_snapshot,
)
from jimu.runtime import plan_bundle_image
from tests.ast_samples import binary, definition, observation, tool_fact
from tests.control_plane.samples import asset, revise, sample_snapshot


def select_rules(
    snapshot, replacements, *, active=None, extra_assets=(), **release_changes
):
    assets = [replacements.get(a.asset_id, a) for a in snapshot.assets] + list(
        extra_assets
    )
    rules = [r for r in assets if isinstance(r, RuleDefinition)]
    release = revise(
        snapshot.release,
        categories=[
            {"category_id": r.category_id, "rule_ref": r.asset_ref} for r in rules
        ],
        active_category_ids=[r.category_id for r in rules]
        if active is None
        else active,
        **release_changes,
    )
    return DeclarativeSnapshot(release=release, assets=assets)


def release_sample(*, tool_scope="GLOBAL", variant="shared", narrow=False):
    base = sample_snapshot()
    question = asset(base, "condition").asset_ref
    tool = asset(base, "detection")
    other_tool = revise(tool, tool_id="scanner") if variant == "tool" else None
    replacements = {}
    for category in ("blocked", "parking"):
        rule = asset(base, "rule-" + category)
        first = category == "blocked"
        scope_for_step = "TARGET" if first and variant == "scope" else tool_scope
        step_key = "scan" if variant == "aliased" and not first else "detect"
        producer = (
            other_tool.asset_ref if other_tool is not None and first else tool.asset_ref
        )
        params = {"scale": 1e20, "mask": [2, 1], "zero": -0.0}
        step = {
            "step_key": step_key,
            "tool_ref": producer,
            "tool_scope": scope_for_step,
            "input_binding": params,
            "precondition_expression": {"enabled": True},
        }
        if variant == "params" and first:
            step["input_binding"] = {**params, "mask": [1, 2]}
        if variant == "precondition" and first:
            step["precondition_expression"] = None
        expr = binary(
            "and",
            observation("visible", required=not first, producer=question),
            tool_fact(scope=scope_for_step, step=step_key, producer=producer),
        )
        scope = "OBJECT" if first else ("OBJECT_GROUP" if narrow else "BOTH")
        replacements[rule.rule_id] = revise(
            rule,
            ast_definition=definition(expr),
            tool_plan_steps=[step],
            question_dependencies=[{"question_ref": question, "target_scope": scope}],
        )
    extras = [other_tool] if other_tool is not None else []
    return select_rules(
        base,
        replacements,
        extra_assets=extras,
        tool_refs=[tool.asset_ref, *[t.asset_ref for t in extras]],
    )


def engineering_locks():
    def lock(name):
        return {"asset_id": name, "version": "1", "content_hash": digest(name)}

    quality = {
        "policy_version": "1",
        "degraded_action": "reject",
        "minimum_resolution": [320, 240],
        "minimum_usable_area_ratio": 0.4,
        "allowed_blur_range": None,
        "allowed_occlusion_ratio": None,
    }
    return BundleEngineeringManifest.model_validate(
        {
            "model_binding_refs": [lock("ranking-model"), lock("grounding-model")],
            "renderer_refs": [lock("renderer")],
            "adapter_refs": [lock("adapter")],
            "image_quality_policy": {**quality, "content_hash": digest(quality)},
            "scene_hooks": [
                {
                    "hook_id": "privacy",
                    "hook_version": "2",
                    "scope": "frame",
                    "execution_ref": "privacy/v2",
                    "required": True,
                }
            ],
        }
    )


def materialize(snapshot, *, engineering_manifest=None):
    wire = snapshot.model_dump_json()
    assert validate_declarative_snapshot(wire) == []
    manifest = (
        engineering_locks() if engineering_manifest is None else engineering_manifest
    )
    result = compile_bundle(wire, engineering_manifest=manifest)
    assert result.bundle is not None, result.errors
    restored = CompiledBundle.model_validate_json(result.bundle.model_dump_json())
    assert restored == result.bundle
    return restored


def image_plan(bundle, targets=(("O1", "OBJECT"),), *, image="image", selected=None):
    catalog = ImageTargetCatalog(
        image_execution_id=image,
        catalog_digest="target-catalog",
        entries=[
            TargetReferenceEntry(
                target_ref_index=i, target_instance_id=t, target_kind=k
            )
            for i, (t, k) in enumerate(targets)
        ],
    )
    evaluations = [
        RuleTargetEvaluation(
            target_instance_id=t,
            target_kind=k,
            rule_ref=r.rule_ref,
            applicable_subject_ref=r.applicable_subject_refs[0],
            category_id=r.category_id,
        )
        for t, k in targets
        for r in bundle.rules
        if r.compiled_ast.target_scope in ("BOTH", k)
        and (selected is None or (t, r.category_id) in selected)
    ]
    plan = plan_bundle_image(
        bundle, target_catalog=catalog, active_evaluations=evaluations
    )
    return BundleImagePlan.model_validate_json(plan.model_dump_json())


def shuffled(snapshot):
    data = json.loads(snapshot.model_dump_json())
    data["assets"].reverse()
    for key in (
        "categories",
        "subject_refs",
        "tool_refs",
        "active_category_ids",
        "component_refs",
        "question_refs",
        "prompt_master_refs",
    ):
        data["release"][key].reverse()
    for a in data["assets"]:
        for key in (
            "applicable_subject_refs",
            "question_dependencies",
            "tool_plan_steps",
            "target_kinds",
            "output_fields",
            "supported_scopes",
        ):
            if key in a:
                a[key].reverse()
        for step in a.get("tool_plan_steps", []):
            step["input_binding"] = dict(reversed(list(step["input_binding"].items())))
            step["depends_on_step_keys"].reverse()
    return data
