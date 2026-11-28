import asyncio
import json
from pathlib import Path

import pytest

from examples.m3_2_mask.review_image import REFERENCES, registered_employee
from examples.m3_2_mask.scene import mask_approval, mask_release
from examples.m3_2_parking.create_release import parking_release_v2, parking_selection
from jimu.contracts import GroundingRow, RuleTargetEvaluation
from jimu.control_plane import validate_declarative_snapshot
from jimu.runtime.ast_engine import evaluate_rule
from jimu_host.physical import PhysicalArchive, byte_digest
from jimu_host.stage1_trigger import PARKING_APPROVAL, Stage1Trigger
from tests.ast_samples import TARGET, fact, snapshot
from tests.graph_samples import graph_bundle
from tests.host.test_parking_trigger import CALIBRATION, RecordedRoute, compiled, runner
from tests.runtime.graph_host import Host


def mask_bundle():
    release, selection = mask_release()
    assert validate_declarative_snapshot(release) == []
    (master,) = release.release.prompt_master_refs
    client = RecordedRoute()
    return compiled(release, client, master, selection), master, client


def test_mask_and_parking_deployment_authorizations_are_disjoint(tmp_path):
    bundle, master, client = mask_bundle()
    store = PhysicalArchive(tmp_path)
    Stage1Trigger(bundle, master, client, CALIBRATION, store, approval=mask_approval())
    with pytest.raises(ValueError, match="outside deployment scope"):
        Stage1Trigger(bundle, master, client, CALIBRATION, store)
    parking = parking_release_v2()
    (pm,) = parking.release.prompt_master_refs
    original = compiled(parking, client, pm, parking_selection(parking))
    Stage1Trigger(original, pm, client, CALIBRATION, store, approval=PARKING_APPROVAL)
    with pytest.raises(ValueError, match="outside deployment scope"):
        Stage1Trigger(
            original, pm, client, CALIBRATION, store, approval=mask_approval()
        )


@pytest.mark.parametrize(
    ("assessable", "absent", "expected"),
    [
        (True, True, "TRIGGERED"),
        (True, False, "NON_TRIGGERED"),
        (True, None, "UNCERTAIN"),
        (False, None, "UNCERTAIN"),
        (False, True, "UNCERTAIN"),
        (False, False, "UNCERTAIN"),
        (None, True, "UNCERTAIN"),
        (None, False, "UNCERTAIN"),
        (None, None, "UNCERTAIN"),
    ],
)
def test_visual_mask_rule_distinguishes_coverage_and_unassessable(
    assessable, absent, expected
):
    bundle, _, _ = mask_bundle()
    (rule,) = bundle.rules
    ref = rule.compiled_ast.bindings[0].dependency.question_ref
    evaluation = RuleTargetEvaluation(
        rule_ref=rule.rule_ref,
        target_instance_id=TARGET,
        target_kind="OBJECT",
        category_id=rule.category_id,
        applicable_subject_ref=rule.applicable_subject_refs[0],
    )
    final = snapshot(
        *(
            fact(k, "UNKNOWN" if v is None else "KNOWN", v, question=ref)
            for k, v in (("face_assessable", assessable), ("mask_absent", absent))
        )
    )
    result = evaluate_rule(rule.compiled_ast, evaluation, final)
    assert result.judgment.status == expected
    assert result.evidence.status == "COMPLETE"
    assert result.judgment.category_id == "visible_mask_absence"
    assert all(f.fact_ref.source == "observation" for f in result.trace.facts)


def test_synthetic_scene_plans_real_observations_and_skips_all_tools():
    release, _ = mask_release()
    bundle = graph_bundle(release)
    h = Host(bundle)

    def observe(req, reply):
        results = [
            dict(
                target_index=t.target_index,
                question_index=t.question_index,
                fields=[
                    dict(field_key="face_assessable", status="known", value=True),
                    dict(
                        field_key="mask_absent",
                        status="known",
                        value=t.target_index == 0,
                    ),
                ],
            )
            for t in req.logical.payload.tasks
        ]
        return reply.model_copy(update={"raw_text": json.dumps({"results": results})})

    h.override["n04"] = observe
    provisional = asyncio.run(h.run())
    assert provisional.rule_evaluation_count == 2
    assert {e.field_key for e in bundle.n04_plan.entries} == {
        "mask_absent",
        "face_assessable",
    }
    assert bundle.n05_plan.steps == []
    assert provisional.archive.n05.summary.final_status == "skipped"
    assert provisional.archive.n05.entries == []
    assert h.calls["n04"] == 1 and h.calls["n05"] == 0
    assert len(provisional.archive.receipts) == 2


def test_only_registered_synthetic_capture_and_unique_person_align_with_roster():
    roster = json.loads((REFERENCES / "kitchen_roster.json").read_bytes())
    images = json.loads((REFERENCES / "images.json").read_bytes())
    for image in images:
        assert (
            byte_digest(
                (
                    REFERENCES.parent / "images" / Path(image["image_ref"]).name
                ).read_bytes()
            )
            == image["digest"]
        )
    subject = mask_approval().bindings[0].subject_ref
    row = GroundingRow(
        target_instance_id="person1",
        target_ref_index=0,
        target_kind="OBJECT",
        subject_ref=subject,
        bbox=[560, 0, 1295, 1023],
        member_target_ids=[],
        visual_anchor="region/0",
        source_ref="native/0",
    )
    original = images[0]["digest"]
    assert registered_employee(roster, original, [row]) == "employee-01"
    assert registered_employee(None, original, [row]) is None
    assert registered_employee(roster | {"camera_id": "wrong"}, original, [row]) is None
    assert registered_employee(roster, images[1]["digest"], [row]) is None
    assert (
        registered_employee(
            roster, original, [row.model_copy(update={"bbox": [0, 0, 400, 1023]})]
        )
        is None
    )
    assert registered_employee(roster, original, [row, row]) is None


@pytest.mark.parametrize(
    ("score", "reason", "enabled", "ground_calls"),
    [
        (0.99, "threshold", True, 1),
        (0.62, "conservative_margin", True, 0),
        (0.04, "below_threshold", False, 0),
    ],
)
def test_person_scene_uses_only_its_issued_presence_threshold(
    tmp_path, score, reason, enabled, ground_calls
):
    release, selection = mask_release()
    client = RecordedRoute()
    native = next(r for r in client.result["objects"] if r["target_type"] == "person")
    native.update(
        presence_probability=score, selection_reason=reason, route_enabled=enabled
    )
    h = runner(tmp_path, release, client, selection=selection, approval=mask_approval())
    result = asyncio.run(h.run())
    assert len(client.calls) == 1 and h.calls["n03"] == ground_calls
    if reason == "conservative_margin":
        assert (
            result.failure_code == "n02_failed"
            and result.failure_reason == "unavailable"
        )
    elif reason == "below_threshold":
        assert result.violation_count == 0
