import asyncio
import base64
import json
import sys
from pathlib import Path

from jimu.api.prompt_previews import observation_preview, scene_observation_preview
from jimu.contracts import LogicalNodeRequest
from jimu.control_plane import QuestionDefinition
from jimu_host.observation_renderer import ObservationRenderer
from jimu_host.physical import PhysicalArchive, PhysicalExchange
from jimu_host.replay import RecordedRenderer, recorded_observation_revision, replay
from tests.host import test_parking_observation as fixture

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "hold" / "physical"))
from independent import capture_n04, multi_release  # noqa: E402


def source(path):
    archive = PhysicalArchive(path)
    (file,) = (path / "dispatches").iterdir()
    return archive, PhysicalExchange.model_validate_json(file.read_bytes())


def body(raw):
    (message,) = json.loads(raw)["messages"]
    assert message["role"] == "user"
    first, second, instruction = message["content"]
    assert first["type"] == second["type"] == "image_url"
    assert instruction["type"] == "text"
    return message["content"], json.loads(instruction["text"].split("\n", 1)[1])


def dump(name, value):
    (ROOT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def project_same_input(path, label):
    archive, row = source(path)
    logical = LogicalNodeRequest.model_validate_json(
        archive.read(row.key.logical_request_digest)
    )
    renderer = ObservationRenderer(
        fixture.SETTINGS,
        PhysicalArchive(ROOT / ("same-" + label)),
        raster_python=Path("/usr/bin/python3"),
        wire_version="2",
    )
    rendered = renderer.render(logical)
    assert rendered.logical_request_digest == row.key.logical_request_digest
    (ROOT / ("same-logical-" + label + "-v2.json")).write_bytes(rendered.text.encode())
    dump(
        "same-logical-" + label + "-identity.json",
        {
            "deployment": logical.deployment_digest,
            "logical": rendered.logical_request_digest,
            "renderer": rendered.renderer_ref.model_dump(),
            "catalog": logical.payload.question_catalog.catalog_digest,
        },
    )


def capture(original):
    snapshot = multi_release()
    fixture.parking_release = lambda: snapshot
    for version in ("1", "2"):
        capture_n04(ROOT, version)
    archived, old_row = source(original / "multi-1")
    new_v1, v1 = source(ROOT / "multi-1")
    new_v2, v2 = source(ROOT / "multi-2")
    old_encoding = archived.encoding(
        old_row.key.logical_request_digest,
        recorded_observation_revision(archived, old_row),
    )
    assert recorded_observation_revision(
        archived, old_row
    ) == recorded_observation_revision(new_v1, v1)
    assert old_row.request_digest == v1.request_digest
    assert (ROOT / "multi-v1-wire.json").read_bytes() == (
        original / "multi-v1-wire.json"
    ).read_bytes()
    restored = RecordedRenderer(
        archived,
        PhysicalArchive(ROOT / "legacy-replay"),
        old_encoding.renderer_ref,
        fixture.SETTINGS,
    )
    prior = asyncio.run(replay(old_row.key, restored))
    dump("locked-v1-replay.json", prior.model_dump())
    fixed = (ROOT / "multi-v2-wire.json").read_bytes()
    attachments, after = body(fixed)
    old_attachments, before = body((original / "multi-v2-wire.json").read_bytes())
    assert attachments[:2] == old_attachments[:2]
    assert after["marks"] == before["marks"]
    assert (
        after["tasks"]
        == before["tasks"]
        == [{"target_index": t, "question_index": q} for t in (0, 1) for q in (0, 1)]
    )
    assert [q["question_index"] for q in after["questions"]] == [0, 1]
    assert [q["output_fields"] for q in after["questions"]] == [
        q["output_fields"] for q in before["questions"]
    ]
    logical = LogicalNodeRequest.model_validate_json(
        new_v2.read(v2.key.logical_request_digest)
    )
    encoding = new_v2.encoding(
        v2.key.logical_request_digest, recorded_observation_revision(new_v2, v2)
    )
    for item, blob in zip(attachments, (encoding.source_image, encoding.marked_png)):
        assert (
            item["image_url"]["url"]
            == "data:image/png;base64," + base64.b64encode(new_v2.read(blob)).decode()
        )
    assert encoding.source_image == logical.image.image_input_digest
    assert v2.attachment_digests == [encoding.source_image, encoding.marked_png]
    host, _ = fixture.parking_host(ROOT / "preview", None)
    scene = scene_observation_preview(snapshot, host.bundle)
    dump("scene-preview.json", scene.model_dump())
    questions = [
        item for item in snapshot.assets if isinstance(item, QuestionDefinition)
    ]
    for index, authored in enumerate(questions):
        preview = observation_preview(authored, None, None)
        dump(f"question-{index}-preview.json", preview.model_dump())
        dump(f"question-{index}-ref.json", authored.asset_ref.model_dump())
        if index == 2:
            continue
        guidance = after["questions"][index]["guidance"]
        assert (
            guidance
            == preview.snippet.guidance
            == scene.question_groups[index].guidance
        )
        for key in ("inspection_criteria", "text"):
            assert authored.structured_prompt[key] in guidance
            assert (
                authored.structured_prompt[key]
                not in before["questions"][index]["guidance"]
            )
    text = attachments[-1]["text"]
    for term in (
        "review_question_",
        '"question_ref"',
        '"version"',
        '"content_hash"',
        "PLATFORM-ONLY",
        "editor_notes",
        "Observe wheel position z",
        *[q.description for q in questions],
        *[q.name for q in questions],
    ):
        assert term not in text, term
    dump("v1-identity.json", old_encoding.renderer_ref.model_dump())
    dump("v2-encoding.json", encoding.model_dump())


if __name__ == "__main__":
    if sys.argv[1] == "project":
        project_same_input(Path(sys.argv[2]), sys.argv[3])
    else:
        capture(Path(sys.argv[2]))
