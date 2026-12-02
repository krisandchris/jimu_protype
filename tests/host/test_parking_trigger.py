"""Verify parking Master issuance and N02 admission on recorded native replies."""

import asyncio
import base64
import json
from contextlib import contextmanager
from pathlib import Path

import pytest

from examples.m3_2_parking.create_release import (
    parking_release,
    parking_release_v2,
    parking_selection,
)
from jimu.api.host_cli import read_execution
from jimu.compiler import compile_bundle
from jimu.contracts import CompiledBundle, GroundingCandidates, GroundingReply
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.engineering_manifest import BundleEngineeringManifest
from jimu.control_plane import (
    AssetLibrary,
    DeclarativeSnapshot,
    PromptMasterDefinition,
    RuleDefinition,
    ScenarioReleaseSpec,
    seal_declaration,
)
from jimu.runtime.adapters import AdapterRegistry
from jimu_host.deployment_registry import (
    BuildConfiguration,
    DeploymentApproval,
    DeploymentRegistry,
)
from jimu_host.execution_tasks import ExecutionTasks
from jimu_host.physical import PhysicalArchive, byte_digest
from jimu_host.stage1_trigger import (
    PARKING_APPROVAL,
    RoutingApproval,
    Stage1Trigger,
    TriggerRenderer,
)
from tests.bundle_samples import engineering_locks
from tests.graph_samples import graph_settings
from tests.runtime.graph_host import Host

SAMPLES = Path(__file__).resolve().parents[2] / "examples/m3_2_parking/physical_samples"
CALIBRATION = (SAMPLES / "n02_calibration.json").read_bytes()


class RecordedRoute:
    origin = "offline_sample"

    def __init__(self, sample="n02_parking.json", calibration=CALIBRATION):
        self.result = json.loads((SAMPLES / sample).read_bytes())
        self.calls = []
        cal = json.loads(calibration)
        self.ready = dict(
            model_id=cal["model_id"],
            policy_hash=cal["policy_hash"],
            checkpoint_version="attempt_1794067641121855970/best",
            policy_version="inspection-routing/1.0",
            calibration_digest=byte_digest(calibration),
            margin=cal["margin"],
            gates={
                k[9:]: v for k, v in cal["gates"].items() if k.startswith("presence.")
            },
        )

    def infer(self, key, raw):
        self.calls.append(json.loads(raw))
        return canonical_bytes(
            {"dispatch": [key, byte_digest(raw)], "result": self.result}
        )


def with_rule(base, *, third):
    original = next(r for r in base.assets if isinstance(r, RuleDefinition))
    fields = original.model_dump(exclude={"content_hash"})
    if third:
        fields.update(rule_id="parking_additional", category_id="additional")
    else:
        fields.update(version="2")
    revised = seal_declaration(RuleDefinition, fields)
    old = base.release
    selected = [
        c.model_dump()
        for c in old.categories
        if third or c.rule_ref != original.asset_ref
    ]
    selected.append({"category_id": revised.category_id, "rule_ref": revised.asset_ref})
    release = seal_declaration(
        ScenarioReleaseSpec,
        old.model_dump(exclude={"content_hash"})
        | {
            "categories": selected,
            "active_category_ids": [c["category_id"] for c in selected],
        },
    )
    rest = [a for a in base.assets if third or a != original]
    return DeclarativeSnapshot(release=release, assets=[*rest, revised])


def compiled(release, client, prompt, selection):
    locks = engineering_locks()
    slots = graph_settings(release, manifest=locks).model_dump()
    expected = Stage1Trigger.descriptor(
        TriggerRenderer(prompt, selection), client.origin
    )
    slots["bindings"] = [
        expected if b["stage"] == "n02" else b for b in slots["bindings"]
    ]
    eng = locks.model_dump()
    for key, val in [
        ("renderer_refs", expected.renderer_ref),
        ("adapter_refs", expected.adapter_ref),
        ("model_binding_refs", expected.model_binding_ref),
    ]:
        eng[key].append(val.model_dump())
    out = compile_bundle(
        release,
        compiler_version="M3.1/2",
        engineering_manifest=eng,
        graph_settings=slots,
    )
    assert out.bundle, out.errors
    return CompiledBundle.model_validate_json(out.bundle.model_dump_json())


def intake(bundle, prompt, client, archive, cal=CALIBRATION):
    return Stage1Trigger(bundle, prompt, client, cal, archive)


def runner(
    tmp,
    release,
    client,
    selection=None,
    calibration=CALIBRATION,
    *,
    approval=PARKING_APPROVAL,
):
    (prompt,) = release.release.prompt_master_refs
    sel = selection or parking_selection(release)
    bundle = compiled(release, client, prompt, sel)
    adapter = Stage1Trigger(
        bundle, prompt, client, calibration, PhysicalArchive(tmp), approval=approval
    ).slot()

    class ParkingHost(Host):
        def install(self):
            slots = [
                adapter if s.descriptor.stage == "n02" else s
                for s in super().install().slots.values()
            ]
            return AdapterRegistry("test-recorded-router", "1", slots)

    return ParkingHost(bundle)


def archive_legacy_routes(root):
    """Use the two recorded native replies through the original Stage1 host."""
    release = parking_release_v2()
    registered = runner(root / "install", release, RecordedRoute())
    bundle = registered.bundle
    manifest = bundle.engineering_manifest
    library = AssetLibrary(root / "capabilities.sqlite")
    library.import_json(canonical_bytes(release.assets))
    release_ref = library.publish_json(canonical_bytes(release.release))
    registry = DeploymentRegistry(root / "deployments.sqlite")
    configuration = BuildConfiguration(
        configuration_id="legacy-stage1-native",
        version="1",
        compiler_version="M3.1/2",
        engineering_manifest=BundleEngineeringManifest.model_validate(
            manifest.model_dump(include=set(BundleEngineeringManifest.model_fields))
        ),
        graph_settings=manifest.graph,
    )
    build = registry.build(library, release_ref, configuration)
    assert build.bundle_digest == bundle.bundle_digest
    binding = registry.bind(
        build.build_digest,
        DeploymentApproval(
            expected_bundle_digest=bundle.bundle_digest,
            policy_lock=bundle.policy_lock,
        ),
        registered.registry,
        library=library,
    )
    assert binding.outcome == registered.bound
    tasks = ExecutionTasks(root / "executions")
    runs = {}
    for execution_id, sample in (
        ("legacy-parking", "n02_parking.json"),
        ("legacy-empty", "n02_empty_pavement.json"),
    ):

        @contextmanager
        def install(issued, physical, _image):
            host = runner(physical.root, release, RecordedRoute(sample))
            assert host.bundle == issued
            yield host.registry

        runs[execution_id] = asyncio.run(
            tasks.run(
                registry,
                install,
                deployment_digest=registered.bound.deployment_digest,
                execution_id=execution_id,
                image=base64.b64decode(registered.image.content_base64),
                image_ref=execution_id,
            )
        )
    return registered, release, tasks, runs


def test_feedback_readback_recovers_legacy_gate_for_hit_and_clean_frame(tmp_path):
    _, _, tasks, runs = archive_legacy_routes(tmp_path)
    assert [result.execution_outcome for result in runs.values()] == [
        "evaluated",
        "clean_frame",
    ]
    assert [len(result.archive.matched.matches) for result in runs.values()] == [2, 0]
    for execution_id in runs:
        view = read_execution(tasks.root, execution_id)
        assert view.native_mode == "subject"
        [gate] = view.native_subject_gates
        assert (gate.label, gate.threshold, gate.margin) == (
            "non_motor_vehicle",
            1.0,
            0.05,
        )
        assert view.result == runs[execution_id]


@pytest.mark.parametrize(
    "sample,empty_ground,expected",
    [
        ("n02_empty_pavement.json", False, (0, 0, 0)),
        ("n02_parking.json", True, (1, 0, 0)),
        ("n02_parking.json", False, (1, 2, 4)),
    ],
)
def test_issued_two_rule_route_reaches_grounding_branches(
    tmp_path, sample, empty_ground, expected
):
    client = RecordedRoute(sample)
    host = runner(tmp_path, parking_release_v2(), client)
    if empty_ground:
        host.override["n03"] = lambda req, _: GroundingReply(
            key=req.key,
            grounding=GroundingCandidates(
                image_execution_id=req.key.image_execution_id, rows=[]
            ),
        )
    result = asyncio.run(host.run())
    assert len(client.calls) == 1
    assert (
        host.calls["n03"],
        result.target_count,
        result.rule_evaluation_count,
    ) == expected
    matches = result.archive.matched.matches
    assert {m.rule_ref.asset_id for m in matches} == (
        {"parking_outside_marked_bay", "parking_wheel_on_tactile_paving"}
        if expected[0]
        else set()
    )
    assert all(m.subject_refs[0].asset_id == "non_motor_vehicle" for m in matches)
    assert not host.bundle.n05_plan.steps
    assert all("parking-trigger" not in str(wire) for wire in client.calls)


def test_regenerated_master_excludes_third_rule_and_dispatch_rejects_before_model(
    tmp_path,
):
    old = parking_release_v2()
    new = parking_release_v2(with_rule(parking_release(), third=True))
    assert old.release.prompt_master_refs == new.release.prompt_master_refs
    clause = next(
        a.structured_prompt for a in new.assets if isinstance(a, PromptMasterDefinition)
    )
    assert [r["rule_id"] for r in clause["rules"]] == [
        "parking_outside_marked_bay",
        "parking_wheel_on_tactile_paving",
    ]
    client = RecordedRoute()
    host = runner(tmp_path, new, client)
    result = asyncio.run(host.run())
    assert (
        result.status == "failed"
        and result.failure_code == "n02_failed"
        and result.failure_reason == "unavailable"
    )
    assert not client.calls and not host.calls["n03"]
    row = json.loads(next((tmp_path / "native").iterdir()).read_bytes())
    evidence = json.loads(PhysicalArchive(tmp_path).read(row["interpretation_digest"]))
    assert evidence[0]["unsupported_rule_subjects"] == [
        ["parking_additional", "non_motor_vehicle"]
    ]


@pytest.mark.parametrize(
    "change",
    [
        "v1",
        "rule_revision",
        "calibration",
        "missing_row",
        "duplicate_row",
        "missing_digest",
    ],
)
def test_installation_rejects_missing_stale_or_duplicate_scene_config(tmp_path, change):
    base = parking_release()
    new = parking_release_v2(base)
    client = RecordedRoute()
    (prompt,) = new.release.prompt_master_refs
    sel = parking_selection(base)
    cal = CALIBRATION
    if change == "v1":
        new = base
    elif change == "rule_revision":
        new = with_rule(
            new, third=False
        )  # keep the original Master, replace the actual Rule
    elif change == "calibration":
        cal += b" "
    else:
        master = next(a for a in new.assets if isinstance(a, PromptMasterDefinition))
        body = master.model_dump(exclude={"content_hash"})
        clause = body["structured_prompt"]
        if change == "missing_row":
            clause["rules"].pop()
        if change == "duplicate_row":
            clause["rules"].append(clause["rules"][0])
        if change == "missing_digest":
            del clause["binding_digest"]
        revised = seal_declaration(PromptMasterDefinition, body)
        rel = seal_declaration(
            ScenarioReleaseSpec,
            new.release.model_dump(exclude={"content_hash"})
            | {"prompt_master_refs": [revised.asset_ref]},
        )
        new = DeclarativeSnapshot(
            release=rel, assets=[a for a in new.assets if a != master] + [revised]
        )
        prompt = revised.asset_ref
    bundle = compiled(new, client, prompt, sel)
    with pytest.raises(ValueError):
        intake(bundle, prompt, client, PhysicalArchive(tmp_path), cal)
    assert client.calls == []


def test_screening_changes_only_versioned_scene_and_keeps_candidate_semantics():
    base = parking_release()
    new = parking_release_v2(base)
    assert base.release.asset_ref != new.release.asset_ref
    assert base.release.categories == new.release.categories
    assert [r for r in base.assets if isinstance(r, RuleDefinition)] == [
        r for r in new.assets if isinstance(r, RuleDefinition)
    ]
    assert digest(parking_selection(new)) == next(
        a.structured_prompt["binding_digest"]
        for a in new.assets
        if isinstance(a, PromptMasterDefinition)
    )


def test_preassembled_subset_cannot_hide_an_unsupported_active_rule(tmp_path):
    from jimu.contracts.adapter_io import TriggerInput
    from jimu.runtime.dispatch import Dispatch

    client = RecordedRoute()
    host = runner(
        tmp_path, parking_release_v2(with_rule(parking_release(), third=True)), client
    )
    d = Dispatch(host.image, host.bundle, host.bound, host.registry, host.archive)
    issued = d.manifest.selection
    body = TriggerInput(
        rules=[r for r in issued if r.rule_ref.asset_id != "parking_additional"],
        profiles=d.manifest.graph.grounding_profiles,
    )
    slot = host.registry.slots["n02", "n02"]
    with pytest.raises(ValueError, match="active scope"):
        asyncio.run(slot.adapter.select(d.request(body)))
    assert not client.calls


@pytest.mark.parametrize(
    "outcome", ["threshold", "mismatch", "empty_packet", "invalid_score"]
)
def test_router_preserves_native_gate_evidence_and_failure(outcome, tmp_path):
    client = RecordedRoute()
    obj = client.result["objects"][0]
    if outcome == "threshold":
        obj.update(presence_probability=1.0, selection_reason="threshold")
    elif outcome == "mismatch":
        obj.update(route_enabled=False)
    elif outcome == "empty_packet":
        client.result["objects"] = []
    else:
        obj["presence_probability"] = 1.1
    host = runner(tmp_path, parking_release_v2(), client)
    res = asyncio.run(host.run())
    assert len(client.calls) == 1
    row = json.loads(next((tmp_path / "native").iterdir()).read_bytes())
    observations = json.loads(
        PhysicalArchive(tmp_path).read(row["interpretation_digest"])
    )
    if outcome == "threshold":
        assert res.rule_evaluation_count == 4
        assert [(x["reason"], x["score"], x["threshold"]) for x in observations] == [
            ("threshold", 1, 1)
        ] * 2
    else:
        assert (
            res.failure_code == "n02_failed" and res.failure_reason == "request_failed"
        )
        assert not host.calls["n03"]
        assert "failure" in observations[-1]


def test_locked_fallback_gate_records_insufficient_evidence_and_rejects_frame(tmp_path):
    base = parking_release()
    calibration = json.loads(CALIBRATION)
    calibration["gates"]["presence.non_motor_vehicle"]["fallback"] = True
    raw = canonical_bytes(calibration)
    sel = parking_selection(base)
    sel = sel.model_copy(
        update={
            "calibration_ref": sel.calibration_ref.model_copy(
                update={"content_hash": byte_digest(raw)}
            )
        }
    )
    master = seal_declaration(
        PromptMasterDefinition,
        dict(
            master_id="test-alternate-calibration",
            version="1",
            component_refs=[],
            structured_prompt=sel.declaration(),
        ),
    )
    release = seal_declaration(
        ScenarioReleaseSpec,
        base.release.model_dump(exclude={"content_hash"})
        | {"version": "offline", "prompt_master_refs": [master.asset_ref]},
    )
    snapshot = DeclarativeSnapshot(release=release, assets=[*base.assets, master])
    client = RecordedRoute(calibration=raw)
    client.result["objects"][0].update(
        route_enabled=True, selection_reason="insufficient_evidence"
    )
    # This separately issued offline deployment tests the native fallback gate.
    with pytest.raises(ValueError, match="outside deployment scope"):
        runner(tmp_path, snapshot, client, sel, raw)
    host = runner(
        tmp_path,
        snapshot,
        client,
        sel,
        raw,
        approval=RoutingApproval(master.asset_ref, tuple(sel.bindings)),
    )
    result = asyncio.run(host.run())
    assert (
        result.failure_code == "n02_failed" and result.failure_reason == "unavailable"
    )
    assert len(client.calls) == 1 and not host.calls["n03"]
    row = json.loads(next((tmp_path / "native").iterdir()).read_bytes())
    audit = json.loads(PhysicalArchive(tmp_path).read(row["interpretation_digest"]))
    assert audit[0]["reason"] == "insufficient_evidence"


@pytest.mark.parametrize("change", ["master", "rule_version", "label", "one_rule"])
def test_parking_installation_rejects_a_self_consistent_unapproved_release(
    tmp_path, change
):
    base = parking_release()
    if change == "rule_version":
        base = with_rule(base, third=False)
    sel = parking_selection(base)
    if change == "label":
        edit = sel.bindings[0].model_copy(update={"label": "person"})
        sel = sel.model_copy(update={"bindings": [edit, *sel.bindings[1:]]})
    if change == "one_rule":
        sel = sel.model_copy(update={"bindings": sel.bindings[:1]})
    master = seal_declaration(
        PromptMasterDefinition,
        dict(
            master_id="another-master"
            if change == "master"
            else "parking-subject-selection",
            version="1",
            component_refs=[],
            structured_prompt=sel.declaration(),
        ),
    )
    release = seal_declaration(
        ScenarioReleaseSpec,
        base.release.model_dump(exclude={"content_hash"})
        | {"version": "2", "prompt_master_refs": [master.asset_ref]},
    )
    snapshot = DeclarativeSnapshot(release=release, assets=[*base.assets, master])
    client = RecordedRoute()
    with pytest.raises(ValueError, match="outside deployment scope"):
        runner(tmp_path, snapshot, client, sel)
    assert not client.calls


def test_parking_approval_requires_exact_subject_pin_in_each_binding():
    rows = list(PARKING_APPROVAL.bindings)
    new_subject = rows[0].subject_ref.model_copy(update={"version": "2"})
    rows[0] = rows[0].model_copy(update={"subject_ref": new_subject})
    with pytest.raises(ValueError, match="outside deployment scope"):
        PARKING_APPROVAL.check(PARKING_APPROVAL.master_ref, rows)
