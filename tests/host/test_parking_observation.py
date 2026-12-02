"""Exercise the parking release, physical codec and formal N04 reconciliation."""

import asyncio
import base64
import json
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from examples.m3_2_parking.create_release import parking_release
from jimu.api.prompt_previews import observation_preview, scene_observation_preview
from jimu.compiler import compile_bundle
from jimu.contracts import (
    CompiledBundle,
    ImageExecutionInput,
    LogicalNodeRequest,
    ObservationInput,
    WireReply,
)
from jimu.control_plane import (
    DeclarativeSnapshot,
    QuestionDefinition,
    RuleDefinition,
    ScenarioReleaseSpec,
    seal_declaration,
    validate_declarative_snapshot,
)
from jimu.runtime.adapters import AdapterRegistry, InstalledSlot
from jimu_host.installation import approved_observation_endpoint
from jimu_host.observation_preview import historical_preview
from jimu_host.observation_readback import _processing, _response
from jimu_host.observation_renderer import ChatSettings, ObservationRenderer
from jimu_host.physical import PhysicalArchive, PhysicalExchange, byte_digest
from jimu_host.replay import RecordedRenderer, recorded_observation_revision, replay
from jimu_host.vllm_observation import OfflineChatSample, VllmObservationAdapter
from tests.bundle_samples import engineering_locks
from tests.graph_samples import graph_settings
from tests.runtime.graph_host import Host

SAMPLE = (
    Path(__file__).resolve().parents[2]
    / "examples/m3_2_parking/physical_samples"
    / "n04_offline_stop.json"
)
SETTINGS = ChatSettings(model="Qwen3_5-9B", max_tokens=512)


def png(width=640, height=480):
    def chunk(label, raw):
        return (
            struct.pack(">I", len(raw))
            + label
            + raw
            + struct.pack(">I", zlib.crc32(label + raw))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress((b"\0" + b"\xd7" * (width * 3)) * height))
        + chunk(b"IEND", b"")
    )


def parking_host(
    root,
    sample,
    *,
    limit=200_000,
    wire_version="2",
    release=None,
    chat_settings=SETTINGS,
):
    archive = PhysicalArchive(root)
    renderer = ObservationRenderer(
        chat_settings,
        archive,
        raster_python=Path("/usr/bin/python3"),
        wire_version=wire_version,
    )
    release = release or parking_release()
    assert validate_declarative_snapshot(release.model_dump_json()) == []
    locks = engineering_locks()
    settings = graph_settings(
        release,
        manifest=locks,
        config={
            "n04_capacity_bytes": limit,
            "n04_max_attempts": 1,
        },
    )
    lock_data = locks.model_dump()
    lock_data["renderer_refs"].append(renderer.revision.model_dump())
    graph_data = settings.model_dump()
    for b in graph_data["bindings"]:
        if b["stage"] == "n04":
            b["renderer_ref"] = renderer.revision.model_dump()
    compiled = compile_bundle(
        release.model_dump_json(),
        compiler_version="M3.1/2",
        engineering_manifest=lock_data,
        graph_settings=graph_data,
    )
    assert compiled.compile_status == "succeeded", compiled.errors
    bundle = CompiledBundle.model_validate_json(compiled.bundle.model_dump_json())
    assert not bundle.n05_plan.steps

    class ParkingHost(Host):
        @property
        def revision(self):
            return locks.renderer_refs[0]

        def install(self):
            return AdapterRegistry(
                "offline-parking",
                "1",
                [
                    InstalledSlot(
                        s.descriptor, VllmObservationAdapter(renderer, sample), renderer
                    )
                    if s.descriptor.stage == "n04"
                    else s
                    for s in super().install().slots.values()
                ],
            )

    host = ParkingHost(bundle)
    original = png()
    host.image = ImageExecutionInput(
        image_execution_id="offline-parking",
        image_ref="offline:png",
        content_base64=base64.b64encode(original).decode(),
        image_input_digest=byte_digest(original),
    )
    return host, renderer


@pytest.mark.parametrize("wire_version", ["1", "2"])
def test_offline_joint_observation_physical_replay_and_no_tools(tmp_path, wire_version):
    raw = SAMPLE.read_bytes()
    host, renderer = parking_host(
        tmp_path / "source", OfflineChatSample(200, raw), wire_version=wire_version
    )
    result = asyncio.run(host.run())
    assert result.execution_outcome == "evaluated"
    assert len(result.comparisons) == 2
    n04, n05 = result.archive.n04, result.archive.n05
    assert n05.summary.final_status == "skipped" and n05.entries == []
    assert host.calls["n05"] == 0
    (attempt,) = n04.attempts
    assert attempt.invocation_status == "succeeded"
    rows = attempt.envelope.task_outcomes
    assert len(rows) == 2 and all(row.status == "complete" for row in rows)
    archive = renderer.archive
    (path,) = list((archive.root / "dispatches").iterdir())
    row = PhysicalExchange.model_validate_json(path.read_bytes())
    assert row.origin == "offline_sample" and archive.read(row.response_digest) == raw
    encoding = archive.encoding(row.key.logical_request_digest, renderer.revision)
    wire = json.loads(archive.read(encoding.request_digest))
    contents = wire["messages"][0]["content"]
    attachments = [
        base64.b64decode(v["image_url"]["url"].split(",", 1)[1], validate=True)
        for v in contents[:2]
    ]
    assert attachments == [png(), archive.read(encoding.marked_png)]
    assert (
        attachments[0] != attachments[1] and attachments[0][:24] == attachments[1][:24]
    )
    assert row.attachment_digests == [encoding.source_image, encoding.marked_png]
    assert (
        row.request_bytes + len(archive.read(encoding.som_svg))
        == n04.preflight.estimated_bytes
    )
    assert "wheel_on_tactile_paving" in contents[-1]["text"]
    projection = json.loads(contents[-1]["text"].split("\n", 1)[1])
    logical = LogicalNodeRequest.model_validate_json(
        archive.read(row.key.logical_request_digest)
    ).payload
    assert isinstance(logical, ObservationInput)
    preview = historical_preview(logical, wire_version)
    assert preview["response_format"] == wire["response_format"]
    [message] = preview["messages"]
    assert message["role"] == wire["messages"][0]["role"] == "user"
    assert message["content"] == [
        {"type": "image_url", "image_url": {"url": None}},
        {"type": "image_url", "image_url": {"url": None}},
        contents[-1],
    ]
    question = projection["questions"][0]
    if wire_version == "1":
        assert "question_ref" in question and "name" in question["output_fields"][0]
    else:
        assert set(question) == {"question_index", "guidance", "output_fields"}
        assert "name" not in question["output_fields"][0]
    assert recorded_observation_revision(archive, row) == renderer.revision
    recorded = RecordedRenderer(
        archive, PhysicalArchive(tmp_path / "replay"), renderer.revision, SETTINGS
    )
    output = asyncio.run(replay(row.key, recorded))
    assert isinstance(output, WireReply)
    assert output.raw_text == json.loads(raw)["choices"][0]["message"]["content"]
    assert output.catalog_digest == attempt.envelope.question_catalog.catalog_digest
    assert recorded.archive.lookup(row.key).origin == "replay"
    (archive.root / "blobs" / row.response_digest[7:]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="digest mismatch"):
        asyncio.run(replay(row.key, recorded))


@pytest.mark.parametrize(
    ("case", "issue"),
    [
        ("400", "request_failed"),
        ("unknown_error", "request_failed"),
        ("length", "OUTPUT_TRUNCATED"),
        ("wrong_model", "request_failed"),
    ],
)
def test_physical_error_outcomes(tmp_path, case, issue):
    data = json.loads(SAMPLE.read_bytes())
    if case == "length":
        data["choices"][0].update(finish_reason="length", message={"content": "{"})
    if case == "wrong_model":
        data["model"] = "other"
    if case == "unknown_error":
        data = {"error": {"code": "private-key", "message": "http://private.invalid"}}
    status = 400 if case in ("400", "unknown_error") else 200
    raw = json.dumps(data).encode()
    host, renderer = parking_host(tmp_path, OfflineChatSample(status, raw))
    result = asyncio.run(host.run())
    (attempt,) = result.archive.n04.attempts
    assert [i.code for i in attempt.issues] == [issue]
    assert not result.comparisons and not host.calls["n06"]
    row = PhysicalExchange.model_validate_json(
        next((tmp_path / "dispatches").iterdir()).read_bytes()
    )
    assert (
        row.http_status == status and renderer.archive.read(row.response_digest) == raw
    )
    if case == "length":
        assert attempt.raw_response_ref == byte_digest(b"{")
    processing = _processing(result.archive.n04)
    assert set(processing) == {(row.key.attempt_id, row.key.logical_request_digest)}
    stored = processing[row.key.attempt_id, row.key.logical_request_digest]
    assert (stored.invocation, stored.reconciliation, stored.issue) == (
        attempt.invocation_status,
        attempt.final_reconciliation_status,
        issue,
    )
    response = _response(renderer.archive, row, stored)
    assert response.status == "undisplayable"
    assert response.text is response.error_code is response.description is None


def test_physical_pair_over_local_capacity_has_no_provider_attempt(tmp_path):
    host, renderer = parking_host(
        tmp_path, OfflineChatSample(200, SAMPLE.read_bytes()), limit=500
    )
    result = asyncio.run(host.run())
    summary = result.archive.n04
    assert summary.preflight.exceeded and summary.retry_state == "capacity_exceeded"
    assert not summary.attempts and not list(
        (renderer.archive.root / "dispatches").iterdir()
    )
    assert len(list((renderer.archive.root / "encodings").iterdir())) == 1


@pytest.mark.parametrize("wire_version", ["1", "2"])
def test_physical_prompt_uses_only_the_issued_n04_revision(tmp_path, wire_version):
    from jimu.contracts import LogicalNodeRequest, PromptProjection
    from tests.graph_samples import pin

    host, renderer = parking_host(
        tmp_path / "run", OfflineChatSample(200, SAMPLE.read_bytes())
    )
    result = asyncio.run(host.run())
    logical_id = result.archive.n04.attempts[0].logical_request_digest
    logical = LogicalNodeRequest.model_validate_json(renderer.archive.read(logical_id))
    allowed = PromptProjection(
        asset_ref=pin("observe"),
        component_refs=[],
        prompt={
            "purpose": "n04_observation",
            "text": "observation-instruction-only",
            "sections": [
                {
                    "text": "观察蓝色玻璃",
                    "audit_log": "仅后台审计条目 1037",
                    "editor_notes": "内部工单 8840",
                    "component_refs": ["归档内部键 551"],
                }
            ],
        },
    )
    private = PromptProjection(
        asset_ref=pin("route"),
        component_refs=[],
        prompt={"purpose": "n02_selection", "text": "private-route-policy"},
    )
    both = logical.model_copy(update={"prompts": [private, allowed]})
    scoped = ObservationRenderer(
        ChatSettings(
            model=SETTINGS.model,
            max_tokens=512,
            observation_prompt_refs=[allowed.asset_ref],
        ),
        renderer.archive,
        raster_python=Path("/usr/bin/python3"),
        wire_version=wire_version,
    )
    text = scoped.render(both).text
    assert "observation-instruction-only" in text and "private-route-policy" not in text
    wire = json.loads(text)
    data = json.loads(wire["messages"][0]["content"][-1]["text"].split("\n", 1)[1])
    if wire_version == "1":
        assert (
            data["prompt_assets"][0]["prompt"]["text"] == "observation-instruction-only"
        )
        assert data["questions"][0]["prompt_template"]["uncertainty"] == (
            "遮挡或边界不可辨时报告 unknown。"
        )
        assert data["questions"][0]["output_fields"][0]["name"] == "outside_marked_bay"
        assert (
            data["prompt_assets"][0]["prompt"]["sections"] == allowed.prompt["sections"]
        )
    else:
        assert "prompt_assets" not in data
        assert data["guidance"] == ["观察蓝色玻璃", "observation-instruction-only"]
        assert "仅后台审计条目" not in text
        assert "name" not in data["questions"][0]["output_fields"][0]
    wrong = allowed.model_copy(update={"prompt": private.prompt})
    with pytest.raises(ValueError, match="purpose or exact revision"):
        scoped.render(logical.model_copy(update={"prompts": [wrong]}))
    changed = allowed.model_copy(update={"asset_ref": pin("observe", "different")})
    with pytest.raises(ValueError, match="purpose or exact revision"):
        scoped.render(logical.model_copy(update={"prompts": [changed]}))


def multi_release(*, invalid=False):
    base = parking_release()
    original = next(a for a in base.assets if isinstance(a, QuestionDefinition))
    rule = next(a for a in base.assets if isinstance(a, RuleDefinition))
    questions = []
    rules = []
    for index, suffix in enumerate(("a", "b", "z")):
        template = {
            "inspection_criteria": (
                "REQUIRED: discard painted seams as false boundaries " + suffix
            ),
            "text": "REQUIRED: distinguish cable shadows from boundary paint " + suffix,
            "instruction": "Known instruction " + suffix,
            "editor_notes": "PLATFORM-ONLY: release review queue " + suffix,
            "description": "PRIVATE-MANAGEMENT-DESCRIPTION " + suffix,
        }
        if invalid and index == 1:
            template["unsupported/criteria"] = "private unprojected"
        question = seal_declaration(
            QuestionDefinition,
            original.model_dump(exclude={"content_hash"})
            | {
                "question_id": "review_question_" + suffix,
                "observation_definition": "Observe wheel position " + suffix,
                "structured_prompt": template,
            },
        )
        questions.append(question)
        ref = question.asset_ref.model_dump()
        ast = rule.ast_definition.model_dump()
        ast["root"]["declaration"]["fact_ref"]["question_ref"] = ref
        rules.append(
            seal_declaration(
                RuleDefinition,
                rule.model_dump(exclude={"content_hash"})
                | {
                    "rule_id": f"review_rule_{index}",
                    "category_id": f"review_category_{index}",
                    "question_dependencies": [
                        {"question_ref": ref, "target_scope": "OBJECT"}
                    ],
                    "ast_definition": ast,
                },
            )
        )
    release = seal_declaration(
        ScenarioReleaseSpec,
        base.release.model_dump(exclude={"content_hash"})
        | {
            "question_refs": [q.asset_ref for q in questions],
            "categories": [
                {"category_id": r.category_id, "rule_ref": r.asset_ref} for r in rules
            ],
            "active_category_ids": [r.category_id for r in rules],
        },
    )
    return DeclarativeSnapshot(
        release=release,
        assets=[
            *[
                a
                for a in base.assets
                if not isinstance(a, (QuestionDefinition, RuleDefinition))
            ],
            *questions,
            *rules,
        ],
    )


@pytest.mark.parametrize("invalid", [False, True])
def test_v2_projects_the_issued_question_guidance_or_reports_exact_location(
    tmp_path,
    monkeypatch,
    invalid,
):
    snapshot = multi_release(invalid=invalid)
    monkeypatch.setattr(__name__ + ".parking_release", lambda: snapshot)
    sample = json.loads(SAMPLE.read_bytes())
    message = sample["choices"][0]["message"]
    original = json.loads(message["content"])
    original["results"] = [
        dict(row, question_index=index)
        for row in original["results"]
        for index in (0, 1)
    ]
    message["content"] = json.dumps(original)
    host, renderer = parking_host(
        tmp_path, OfflineChatSample(200, json.dumps(sample).encode())
    )
    host.override["n02"] = lambda _, reply: reply.model_copy(
        update={
            "matched": reply.matched.model_copy(
                update={
                    "matches": [
                        m
                        for m in reply.matched.matches
                        if m.rule_ref.asset_id != "review_rule_2"
                    ]
                }
            )
        }
    )
    result = asyncio.run(host.run())
    questions = [
        asset for asset in snapshot.assets if isinstance(asset, QuestionDefinition)
    ]
    preview = scene_observation_preview(snapshot, host.bundle)
    assert len(preview.question_groups) == 3
    if invalid:
        issue = result.archive.n04.preparation_issue
        assert issue.code == "N04_UNMAPPED_PROMPT"
        assert issue.details == [
            "review_question_b@1 (question_index=1): "
            "/unsupported~1criteria (unmapped_member)"
        ]
        assert (
            preview.question_groups[1].diagnostics[0].path == "/unsupported~1criteria"
        )
        assert not list((renderer.archive.root / "dispatches").iterdir())
        return

    assert result.execution_outcome == "evaluated"
    (dispatch,) = (renderer.archive.root / "dispatches").iterdir()
    row = PhysicalExchange.model_validate_json(dispatch.read_bytes())
    wire = json.loads(renderer.archive.read(row.request_digest))
    (message,) = wire["messages"]
    assert message["role"] == "user"
    source, marked, text = message["content"]
    assert source["image_url"]["url"].endswith(base64.b64encode(png()).decode())
    assert marked["image_url"]["url"] != source["image_url"]["url"]
    encoded = renderer.archive.encoding(
        row.key.logical_request_digest, renderer.revision
    )
    assert marked["image_url"]["url"].endswith(
        base64.b64encode(renderer.archive.read(encoded.marked_png)).decode()
    )
    projection = json.loads(text["text"].split("\n", 1)[1])
    assert projection["tasks"] == [
        {"target_index": target, "question_index": question}
        for target in (0, 1)
        for question in (0, 1)
    ]
    assert [mark["target_index"] for mark in projection["marks"]] == [0, 1]
    assert [q["question_index"] for q in projection["questions"]] == [0, 1]
    for authored, issued, group in zip(
        questions[:2], projection["questions"], preview.question_groups[:2], strict=True
    ):
        snippet = observation_preview(authored, None, None).snippet
        assert issued["guidance"] == snippet.guidance == group.guidance
        assert authored.structured_prompt["inspection_criteria"] in issued["guidance"]
        assert authored.structured_prompt["text"] in issued["guidance"]
        assert issued["output_fields"] == [
            f.model_dump(mode="json", exclude={"name"})
            for f in host.bundle.n04_plan.question_catalog.entries[
                group.question_index
            ].output_fields
        ]
    for missing in (
        "review_question_",
        "question_ref",
        "version",
        "PRIVATE-MANAGEMENT-DESCRIPTION",
        "PLATFORM-ONLY",
        "editor_notes",
        "Observe wheel position z",
    ):
        assert missing not in text["text"]


def test_service_discovery_pins_model_profile_and_rejects_ambiguity():
    from jimu_host.installation import AdvertisedModel

    listing = {
        "data": [
            {
                "object": "model",
                "id": "Qwen3_5-9B",
                "root": "/Qwen/Qwen3.5-9B-AWQ",
                "max_model_len": 16384,
                "created": 3,
            }
        ]
    }
    version = b'{"version":"0.29.0"}'
    a = AdvertisedModel.from_discovery(
        version, json.dumps(listing).encode(), "Qwen3_5-9B"
    ).ref
    listing["data"][0]["created"] += 1
    assert (
        AdvertisedModel.from_discovery(
            version, json.dumps(listing).encode(), "Qwen3_5-9B"
        ).ref
        == a
    )
    listing["data"][0]["root"] = "different"
    assert (
        AdvertisedModel.from_discovery(
            version, json.dumps(listing).encode(), "Qwen3_5-9B"
        ).ref
        != a
    )
    listing["data"] *= 2
    with pytest.raises(ValueError, match="one advertised"):
        AdvertisedModel.from_discovery(
            version, json.dumps(listing).encode(), "Qwen3_5-9B"
        )


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8029/v1/chat/completions",
        "http://192.168.32.6:8030/v1/chat/completions",
        "http://192.168.32.6:8029/v1/models",
        "https://192.168.32.6:8029/v1/chat/completions",
        "http://192.168.32.6:8029/v1/chat/completions?other=1",
    ],
)
def test_parking_launcher_rejects_unapproved_url_before_setup(url):
    from examples.m3_2_parking.run_trial import run

    # No image, models, archive or network transport have been supplied.
    with pytest.raises(ValueError, match="outside the approved deployment"):
        asyncio.run(run(SimpleNamespace(endpoint=url), None))


def test_approved_parking_endpoint_preserves_the_exact_live_destination():
    url = "http://192.168.32.6:8029/v1/chat/completions"
    assert approved_observation_endpoint(url).url == url
