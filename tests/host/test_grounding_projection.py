"""GAM projections on recorded model rows. The model runs outside the test process."""

import json
from pathlib import Path

import pytest

from examples.m3_2_parking.create_release import parking_release_v2
from examples.m3_2_parking.grounding_profile import parking_grounding
from jimu.contracts.canonical import canonical_bytes
from jimu.runtime.graph_plan import index_grounding
from jimu_host.grounding import GAMBlock, project_candidates
from jimu_host.physical import PhysicalArchive

RECORDED = (
    Path(__file__).resolve().parents[2]
    / "examples/m3_2_parking/physical_samples/n03_parking.json"
)


def capture():
    out = json.loads(RECORDED.read_bytes())["model_result"]
    assert out["finish_reason"] == "stop" and out["valid"]
    return [
        GAMBlock(phrase=block["label"], coordinates=block["coordinates"])
        for block in out["predictions"]
    ]


def projected(tmp_path, blocks, *, size=(1536, 1024)):
    profile = parking_grounding(parking_release_v2().release.subject_refs[0])
    store = PhysicalArchive(tmp_path)
    ref = store.put(canonical_bytes(blocks))
    result = index_grounding(
        project_candidates(
            profile,
            blocks,
            image_id="image",
            size=size,
            call_ref="call1",
            response_ref=ref,
            archive=store,
        )
    )
    return result.rows, [json.loads(store.read(r.source_ref)) for r in result.rows]


def test_four_native_boxes_become_two_traceable_objects_independent_of_order(tmp_path):
    blocks = capture()
    rows, traces = projected(tmp_path, blocks)
    assert len(rows) == 2 and [r.target_ref_index for r in rows] == [0, 1]
    assert sorted(
        (x["block_index"], x["box_index"]) for t in traces for x in t["inputs"]
    ) == [(0, 0), (0, 1), (1, 0), (1, 1)]
    for r, t in zip(rows, traces, strict=True):
        assert {x["term"] for x in t["inputs"]} == {"bicycle", "electric bicycle"}
        grid = t["inputs"][0]["grid"]
        assert r.bbox == [v / 999 * ([1535, 1023][i % 2]) for i, v in enumerate(grid)]
        assert t["call_ref"] == "call1"
    permuted = [
        b.model_copy(update={"coordinates": list(reversed(b.coordinates))})
        for b in reversed(blocks)
    ]
    other, _ = projected(tmp_path, permuted)
    assert [(r.target_instance_id, r.target_ref_index, r.bbox) for r in other] == [
        (r.target_instance_id, r.target_ref_index, r.bbox) for r in rows
    ]


def test_unpaired_and_near_grid_boxes_survive_pixel_rounding(tmp_path):
    a, b = capture()
    b = GAMBlock(phrase=b.phrase, coordinates=[b.coordinates[0]])
    rows, traces = projected(tmp_path, [a, b])
    assert len(rows) == 2 and sorted(len(t["inputs"]) for t in traces) == [1, 2]
    near = list(b.coordinates[0])
    near[0] += 1
    b = GAMBlock(phrase=b.phrase, coordinates=[near])
    rows, _ = projected(tmp_path, [a, b], size=(100, 100))
    assert len(rows) == 3 and len({tuple(map(round, r.bbox)) for r in rows}) == 2


@pytest.mark.parametrize(
    "case", ["repeat", "missing_block", "unexpected", "duplicate_block", "bad_box"]
)
def test_ambiguous_or_invalid_native_candidates_are_rejected(tmp_path, case):
    a, b = capture()
    blocks = {
        "repeat": [
            a,
            GAMBlock(phrase=b.phrase, coordinates=[b.coordinates[0], b.coordinates[0]]),
        ],
        "missing_block": [a],
        "unexpected": [a, GAMBlock(phrase="motorcycle", coordinates=None)],
        "duplicate_block": [a, b, a],
        "bad_box": [a, GAMBlock(phrase=b.phrase, coordinates=[[9, 2, 3, 5]])],
    }[case]
    with pytest.raises(ValueError):
        projected(tmp_path, blocks)


def test_express_negative_gam_blocks_have_no_targets(tmp_path):
    rows, traces = projected(
        tmp_path, [GAMBlock(phrase=b.phrase, coordinates=None) for b in capture()]
    )
    assert rows == [] and traces == []


def test_parking_profile_rejects_old_projection_and_different_issued_subject():
    from examples.m3_2_parking.create_release import parking_release
    from jimu.contracts import (
        GroundingInput,
        GroundingProfile,
        MatchedRuleSet,
        RuleMatch,
    )

    release = parking_release()
    ref = release.release.subject_refs[0]
    rule = release.release.categories[0].rule_ref
    p = parking_grounding(ref)

    def issued(subject, settings):
        return GroundingInput(
            matched=MatchedRuleSet(
                matches=[RuleMatch(rule_ref=rule, subject_refs=[subject])]
            ),
            profiles=[GroundingProfile(subject_ref=subject, profile=settings)],
        )

    p.check_request(issued(ref, p.model_dump()))
    for body in (
        issued(ref, {"subject": "non_motor_vehicle"}),
        issued(ref.model_copy(update={"version": "99"}), p.model_dump()),
        issued(ref, p.model_dump() | {"terms": list(reversed(p.terms))}),
    ):
        with pytest.raises(ValueError):
            p.check_request(body)
