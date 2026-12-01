"""GAM projections on recorded model rows. The model runs outside the test process."""

import asyncio
import base64
import json
from pathlib import Path

import pytest

from examples.m3_2_parking.create_release import parking_release_v2
from examples.m3_2_parking.grounding_profile import parking_grounding
from jimu.contracts import AdapterFailure, LogicalNodeRequest, NodeAdapterRequest
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.runtime.graph_plan import index_grounding
from jimu_host.grounding import GAMBlock, GroundingCodec, project_candidates
from jimu_host.grounding_adapter import (
    GROUND_LOAD_MANIFEST_DIGEST,
    GroundAnythingAdapter,
)
from jimu_host.native import NativeWorkerUnavailable
from jimu_host.physical import LocalModelExchange, PhysicalArchive, byte_digest
from jimu_host.stage1_trigger import PARKING_APPROVAL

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


@pytest.mark.parametrize(
    "error,kind,prompt_version,prompt",
    [
        (
            "OutOfMemoryError: CUDA out of memory.",
            "resource_exhausted",
            "1",
            "bicycle|electric bicycle",
        ),
        (
            "AcceleratorError: CUDA error: an illegal memory access was encountered",
            "fatal_cuda_context",
            "2",
            "bicycle, electric bicycle",
        ),
        (None, "worker_unavailable", "1", "bicycle|electric bicycle"),
    ],
)
def test_grounding_archives_the_native_failure_and_reports_unavailable_rebind(
    tmp_path, error, kind, prompt_version, prompt
):
    binding = PARKING_APPROVAL.bindings[0]
    profile = parking_grounding(binding.subject_ref)
    parser = tmp_path / "offline_prompt.py"
    parser.write_text("def build_dense_bbox_prompt(terms): return '|'.join(terms)")
    parser_ref = profile.parser_ref.model_copy(
        update={"content_hash": byte_digest(parser.read_bytes())}
    )
    profile = profile.model_copy(update={"parser_ref": parser_ref})
    codec = GroundingCodec(profile, parser, prompt_version=prompt_version)
    archive = PhysicalArchive(tmp_path / "archive")

    calls = []

    class Worker:
        origin = "offline_sample"
        ready = dict(
            load_manifest_digest=GROUND_LOAD_MANIFEST_DIGEST,
            model_hash=profile.model_ref.content_hash,
            parser_hash=parser_ref.content_hash,
            source_revision=parser_ref.version,
            decoding=profile.decoder,
            dtype="bfloat16",
        )

        def infer(self, key, raw):
            calls.append(key)
            assert json.loads(raw)["prompt"] == prompt
            if error is None:
                raise NativeWorkerUnavailable("installation differs")
            return canonical_bytes(
                {"dispatch": [key, byte_digest(raw)], "error": error}
            )

    worker = Worker()
    worker.prompt_version = prompt_version
    worker.comma_digest = byte_digest(b"test comma launcher")
    adapter = GroundAnythingAdapter(codec, worker, archive)
    logical = LogicalNodeRequest.model_validate(
        dict(
            image=dict(
                image_execution_id="cpu-case",
                image_ref="cpu-image",
                scene_ref=None,
                content_base64=base64.b64encode(b"cpu-image").decode(),
                image_input_digest=byte_digest(b"cpu-image"),
            ),
            deployment_digest=digest("offline"),
            role_ref=adapter.binding.implementation_ref,
            prompts=[],
            payload=dict(
                stage="n03",
                matched=dict(
                    matches=[
                        dict(
                            rule_ref=binding.rule_ref,
                            subject_refs=[binding.subject_ref],
                        )
                    ]
                ),
                profiles=[
                    dict(subject_ref=binding.subject_ref, profile=profile.model_dump())
                ],
            ),
        )
    )
    req = NodeAdapterRequest.model_validate(
        dict(
            key=dict(
                stage="n03",
                image_execution_id="cpu-case",
                deployment_digest=logical.deployment_digest,
                attempt_id="single",
                entry_id=None,
                tool_run_id=None,
                logical_request_digest=digest(logical),
            ),
            logical=logical,
            rendered=codec.render(logical),
        )
    )
    original_ready = adapter.client.ready.copy()
    expected = digest(
        [
            adapter.client.origin,
            original_ready,
            adapter.binding.adapter_ref,
            codec.revision,
        ]
    )
    assert adapter.binding.implementation_ref.content_hash == expected
    adapter.client.ready["load_manifest_digest"] = byte_digest(b"other installation")
    with pytest.raises(NativeWorkerUnavailable, match="manifest differs"):
        GroundAnythingAdapter(codec, adapter.client, archive)
    assert asyncio.run(adapter.ground(req)).failure == "unavailable"
    assert calls == []
    adapter.client.ready.update(original_ready)
    # Use a new pending call so the failed dispatch keeps its immutable audit row.
    key = req.key.model_copy(update={"attempt_id": "attested"})
    req = req.model_copy(update={"key": key})
    result = asyncio.run(adapter.ground(req))
    assert isinstance(result, AdapterFailure) and not result.retryable
    assert result.failure == ("request_failed" if error else "unavailable")
    path = archive.root / "native" / digest(req.key)[7:]
    row = LocalModelExchange.model_validate_json(path.read_bytes())
    assert row.key == req.key and row.origin == "offline_sample"
    assert json.loads(archive.read(row.request_digest))["prompt"] == prompt
    assert json.loads(archive.read(row.interpretation_digest)) == {
        "failure": error or "installation differs",
        "failure_kind": kind,
    }
    if error is None:
        assert row.response_digest is None
    else:
        assert json.loads(archive.read(row.response_digest)) == {
            "dispatch": [digest(req.key), row.request_digest],
            "error": error,
        }
