"""Real release and installation locks used by the M3 graph acceptance tests."""

from jimu.compiler import compile_bundle
from jimu.contracts import AssetVersionRef, CompiledBundle, GraphCompilationSettings
from jimu.contracts.canonical import digest
from tests.bundle_samples import engineering_locks, release_sample
from tests.control_plane.samples import asset


def pin(name, version="1"):
    return AssetVersionRef(
        asset_id=name, version=version, content_hash=digest([name, version])
    )


def graph_settings(release, *, config=None, edges=(), manifest=None):
    manifest = manifest or engineering_locks()
    slots = [(r, r) for r in ("n01", "n02", "n03", "n04", "n06", "condition")]
    slots += [("n05", r.asset_id) for r in release.release.tool_refs]
    slots += [("hook", h.hook_id) for h in manifest.scene_hooks]
    bindings = []
    for stage, slot in sorted(slots):
        model = stage in ("n02", "n03", "n04", "n06")
        impl = pin(stage)
        if stage == "n05":
            tool = asset(release, slot)
            impl = pin(tool.implementation_ref, tool.implementation_version)
        if stage == "hook":
            impl = pin(
                next(h.execution_ref for h in manifest.scene_hooks if h.hook_id == slot)
            )
        bindings.append(
            dict(
                stage=stage,
                slot_id=slot,
                io_version="M3.1/1",
                adapter_ref=manifest.adapter_refs[0],
                implementation_ref=impl,
                renderer_ref=manifest.renderer_refs[0] if model else None,
                model_binding_ref=manifest.model_binding_refs[int(stage == "n06")]
                if model
                else None,
            )
        )
    return GraphCompilationSettings.model_validate(
        dict(
            bindings=bindings,
            execution_config=dict(
                n04_max_attempts=2,
                retry_partial=False,
                n04_capacity_bytes=200000,
                n06_capacity_bytes=200000,
                timeout_ms=10000,
                capacity_estimator="utf8_bytes/v1",
                grounding_profile_version="1",
                condition_language="condition/v1",
                quality_measurement_version="1",
                som_rendering_version="1",
            )
            | (config or {}),
            grounding_profiles=[
                dict(subject_ref=r, profile={"subject": r.asset_id})
                for r in sorted(release.release.subject_refs, key=lambda r: r.asset_id)
            ],
            hook_schedules=[
                dict(
                    hook_id=h.hook_id,
                    run_on=[
                        "post_clean_frame",
                        "post_evaluated",
                        "post_quality_rejected",
                    ],
                )
                for h in manifest.scene_hooks
            ],
            data_edges=list(edges),
            evaluator_version_ref=pin("condition"),
        )
    )


def graph_bundle(release=None, *, config=None, edges=(), manifest=None):
    release = release or release_sample(variant="aliased")
    manifest = manifest or engineering_locks()
    settings = graph_settings(release, config=config, edges=edges, manifest=manifest)
    res = compile_bundle(
        release.model_dump_json(),
        compiler_version="M3.1/2",
        engineering_manifest=manifest,
        graph_settings=settings,
    )
    assert res.bundle is not None, res.errors
    restored = CompiledBundle.model_validate_json(res.bundle.model_dump_json())
    assert restored == res.bundle
    return restored
