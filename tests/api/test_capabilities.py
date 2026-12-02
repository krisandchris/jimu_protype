"""The FE-1 catalog writes through the persistent control-plane gates."""

import asyncio
import json

import httpx
import pytest

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from examples.m3_2_parking.grounding_profile import parking_grounding
from jimu.api.app import app
from jimu.contracts import AssetVersionRef
from jimu.contracts.canonical import digest
from jimu.control_plane import AssetLibrary
from jimu.control_plane.assets import QuestionDefinition, ToolCapabilityDefinition
from jimu.control_plane.library import ImpactReviewRequired
from tests.api.test_workbench import request
from tests.bundle_samples import engineering_locks
from tests.control_plane.samples import sample_snapshot
from tests.graph_samples import graph_settings


@pytest.fixture
def library(tmp_path, monkeypatch):
    path = tmp_path / "catalog.sqlite"
    db = AssetLibrary(path)
    monkeypatch.setenv("JIMU_ASSET_DB", str(path))
    sample = mask_release()[0]
    db.import_json(json.dumps([a.model_dump() for a in sample.assets]))
    db.publish_json(sample.release.model_dump_json())
    return db


def change(asset, action, **kwargs):
    return request("capabilities/change", dict(expected=asset, action=action, **kwargs))


@pytest.mark.parametrize("version", ["1", "2"])
def test_historical_draft_is_read_only_and_uses_the_selected_wire_shape(
    library, version
):
    original = next(
        asset
        for asset in library.capability_catalog()
        if asset.asset_type == "question"
    )
    draft = change(
        original.model_dump(mode="json"), "derive", version="old-preview"
    ).json()
    ref = {
        "asset_id": draft["question_id"],
        "version": draft["version"],
        "content_hash": draft["content_hash"],
    }
    response = request(
        "capabilities/n04/historical-draft",
        {
            "ref": ref,
            "wire_version": version,
            "draft_definition": "观察蓝色玻璃",
            "draft_prompt": {"uncertainty": "看不清就报告 unknown"},
            "draft_fields": [draft["output_fields"][0] | {"name": "玻璃可观察性"}],
        },
    )
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["wire_version"] == version and preview["compiled_versions"] == []
    wire = preview["request"]
    [message] = wire["messages"]
    assert message["role"] == "user"
    assert [part["type"] for part in message["content"]] == [
        "image_url",
        "image_url",
        "text",
    ]
    assert all(part["image_url"]["url"] is None for part in message["content"][:2])
    assert wire["response_format"] == {"type": "json_object"}
    data = json.loads(message["content"][-1]["text"].split("\n", 1)[1])
    assert not data["tasks"] and not data["marks"]
    [question] = data["questions"]
    if version == "1":
        assert question["prompt_template"] == {"uncertainty": "看不清就报告 unknown"}
        assert question["output_fields"][0]["name"] == "玻璃可观察性"
    else:
        assert question["guidance"] == ["观察蓝色玻璃", "看不清就报告 unknown"]
        assert "name" not in question["output_fields"][0]
    assert (
        library.get_asset("question", AssetVersionRef.model_validate(ref)).model_dump(
            mode="json"
        )
        == draft
    )


def test_single_answer_creation_save_and_exact_preview(library):
    create = "capabilities/observation-questions"
    preview = "capabilities/observation-preview"
    payload = {
        "question_id": "face-coverage",
        "version": "coordinate-1",
        "name": "平台名称",
        "description": "平台描述",
        "observation": {
            "target": "观察口鼻覆盖",
            "output": ["覆盖", "unknown", "裸露"],
        },
    }
    original = next(
        a for a in library.capability_catalog() if a.asset_type == "question"
    )
    response = request(create, payload)
    assert response.status_code == 200, response.text
    draft = response.json()
    assert request(create, payload).json() == draft
    assert (
        len(
            [
                a
                for a in library.capability_catalog()
                if a.asset_id == payload["question_id"]
            ]
        )
        == 1
    )
    lookup = {
        "asset_id": draft["question_id"],
        "version": draft["version"],
        "content_hash": draft["content_hash"],
    }
    baseline = request(preview, {"ref": lookup}).json()
    assert baseline["contract"]["ref"] == lookup
    assert baseline["contract"]["name"] == payload["name"]
    assert json.loads(baseline["snippet"]["text"]) == payload["observation"]
    assert baseline["model_definition"] == payload["observation"]
    assert baseline["contract"]["single_answer"] == payload["observation"]
    assert draft["output_fields"][0]["enum_values"] == ["覆盖", "裸露"]
    edited = {"target": "观察口罩覆盖口鼻", "output": ["完整覆盖", "清楚裸露"]}
    working = request(preview, {"ref": lookup, "draft_observation": edited}).json()
    assert working["working_copy"]["baseline_ref"] == lookup
    effective = edited | {"output": [*edited["output"], "unknown"]}
    assert json.loads(working["snippet"]["text"]) == effective
    assert working["model_definition"] == effective
    assert request("capabilities/new-observation-preview", edited).json() == effective
    for identity in ({}, {"ref": lookup}):
        mock = request(
            "capabilities/n04/single", identity | {"observation": edited}
        ).json()
        assert mock["source"] == "unsaved_draft"
        wire = mock["request"]
        assert json.loads(wire["messages"][0]["content"].split("\n", 1)[1]) == {
            "Q000000": effective
        }
        assert wire["messages"][1]["content"][0]["image_url"]["url"] is None
        constraints = wire["structured_outputs"]["json"]["properties"]["results"]
        assert (
            constraints["prefixItems"][0]["properties"]["answer"]["enum"]
            == (effective["output"])
        )
    assert request("capabilities/n04/single", {"ref": lookup}).json()["source"] == (
        "saved_question"
    )
    assert (
        request(
            "capabilities/n04/single", {"ref": original.asset_ref.model_dump()}
        ).json()["source"]
        == "legacy_protocol"
    )
    assert (
        request(preview, {"ref": lookup, "draft_definition": "旧格式"}).status_code
        == 422
    )
    assert change(draft, "save", fields={"structured_prompt": {}}).status_code == 422
    saved = change(draft, "save", fields={"name": "改名"}, observation=edited).json()
    assert saved["content_hash"] != draft["content_hash"]
    assert request(preview, {"ref": lookup}).status_code == 422
    lookup["content_hash"] = saved["content_hash"]
    read = request(preview, {"ref": lookup}).json()
    assert read["contract"]["name"] == "改名" and read["contract"]["ref"] == lookup
    assert json.loads(read["snippet"]["text"]) == effective
    assert library.get_asset("question", original.asset_ref) == original
    assert (
        change(
            saved, "save", observation={"target": "违规判定", "output": ["1"]}
        ).status_code
        == 422
    )
    assert request(create, payload | {"observation": edited}).status_code == 422
    next_definition = {"target": "观察口罩颜色", "output": ["蓝色", "白色"]}
    next_revision = request(
        create, payload | {"version": "coordinate-2", "observation": next_definition}
    ).json()
    new_ref = lookup | {
        "version": next_revision["version"],
        "content_hash": next_revision["content_hash"],
    }
    assert request(preview, {"ref": new_ref}).json()["model_definition"] == (
        next_definition | {"output": ["蓝色", "白色", "unknown"]}
    )
    assert request(preview, {"ref": lookup}).json()["model_definition"] == effective


@pytest.mark.parametrize(
    "observation",
    [
        {"target": " ", "output": ["x"]},
        {"target": "x\ny", "output": ["x"]},
        {"target": "检查是否违规", "output": ["x"]},
        {"target": "观察" * 41, "output": ["x"]},
        {"target": "观察颜色", "output": []},
        {"target": "观察颜色", "output": ["x", "x"]},
        {"target": "观察颜色", "output": ["Unknown"]},
        {"target": "观察颜色", "output": ["unknown"]},
        {"target": "观察颜色", "output": ["red", "unknown", "unknown"]},
        {"target": "观察颜色", "output": ["red blue"]},
        {"target": "观察颜色", "output": [1]},
        {"target": "观察颜色", "output": ["x"], "scope": "OBJECT"},
    ],
)
def test_single_answer_api_rejects_invalid_drafts(library, observation):
    assert (
        request("capabilities/new-observation-preview", observation).status_code == 422
    )
    response = request(
        "capabilities/observation-questions",
        {
            "question_id": "color",
            "version": "1",
            "name": "颜色",
            "observation": observation,
        },
    )
    assert response.status_code == 422
    assert all(asset.asset_id != "color" for asset in library.capability_catalog())


def test_observation_preview_uses_exact_fields_and_decodes_values(library):
    q = next(a for a in library.capability_catalog() if a.asset_type == "question")
    ref = q.asset_ref.model_dump()
    route = "capabilities/observation-preview"
    published = request(route, {"ref": ref}).json()
    assert published["contract"]["ref"] == ref
    assert published["contract"]["structured_prompt"] == q.structured_prompt
    assert q.name not in published["snippet"]["text"]
    assert "uncertainty" not in published["snippet"]["text"]

    draft = change(q.model_dump(), "derive", version="2").json()
    draft_ref = ref | {"version": "2", "content_hash": draft["content_hash"]}
    values = ['带"引号"', "换行\n复核😀"]
    field = {
        "field_key": "visibility",
        "name": "平台字段名称",
        "data_type": {"kind": "enum", "values": values},
        "required": True,
        "unknown_allowed": False,
        "description": "第一个依据\n第二个依据",
    }
    body = {"ref": draft_ref, "draft_fields": [field]}
    preview = request(route, body).json()
    snippet = preview["snippet"]
    assert preview["contract"]["ref"] == draft_ref
    assert snippet["lines"][0]["enum_values"] == sorted(values)
    assert snippet["lines"][0]["criterion"] == "第一个依据 第二个依据"
    assert snippet["character_count"] == len(snippet["text"])
    assert values[1] in snippet["text"] and "status=unknown" not in snippet["text"]
    assert request(route, body | {"ref": ref}).status_code == 409
    duplicate = request(route, body | {"draft_fields": [field, field]})
    assert duplicate.status_code == 422
    detail = duplicate.json()["detail"]
    assert "question field" in detail
    assert "duplicate question field: visibility" in detail
    wrong_ref = ref | {"content_hash": "sha256:" + "0" * 64}
    assert request(route, body | {"ref": wrong_ref}).status_code == 422
    assert request(route, {"ref": ref}).json() == published


def test_observation_working_copy_and_equal_length_prompt_diff(library):
    q = next(a for a in library.capability_catalog() if a.asset_type == "question")
    route = "capabilities/observation-preview"
    before_text = "审核哨兵：先观察车轮下方的白线。"
    after_text = "审核哨兵：再观察车轮上方的白线。"

    def save(version, task):
        draft = change(q.model_dump(), "derive", version=version).json()
        result = change(draft, "save", fields={"structured_prompt": {"task": task}})
        assert result.status_code == 200
        return q.asset_ref.model_dump() | {
            "version": version,
            "content_hash": result.json()["content_hash"],
        }

    before, after = save("2", before_text), save("3", after_text)
    persisted = request(route, {"ref": before}).json()
    field = persisted["contract"]["output_fields"][0] | {"description": "  "}
    body = {
        "ref": before,
        "draft_prompt": {"task": after_text, "internal_only": "平台内部"},
        "draft_fields": [field],
    }
    reply = request(route, body).json()
    assert reply["contract"] == persisted["contract"]
    assert reply["working_copy"]["baseline_ref"] == before
    assert reply["working_copy"]["output_fields"][0]["description"] == "  "
    assert reply["working_copy"]["structured_prompt"] == body["draft_prompt"]
    snippet = reply["snippet"]
    assert snippet["text"].count(after_text) == 1
    assert snippet["text"].count(q.observation_definition) == 1
    assert "平台内部" not in snippet["text"] and before_text not in snippet["text"]
    assert snippet["lines"][0]["criterion_source"] == "observation_definition"
    assert snippet["lines"][0]["criterion"] == q.observation_definition
    assert snippet["lines"][0]["text"].endswith("沿用题级观察定义")
    assert snippet["character_count"] == len(snippet["text"])
    assert request(route, {"ref": before}).json() == persisted

    diff = request(
        "inspection/impact",
        {"asset_type": "question", "before": before, "after": after},
    ).json()["observation_diff"]
    assert diff["before_character_count"] == diff["after_character_count"]
    assert f"-{before_text}" in diff["lines"]
    assert f"+{after_text}" in diff["lines"]


def test_observation_preview_reports_unmapped_members_and_values(library):
    question = next(
        a for a in library.capability_catalog() if a.asset_type == "question"
    )
    draft = QuestionDefinition.model_validate(
        change(question.model_dump(), "derive", version="prompt-diagnostic").json()
    )
    response = request(
        "capabilities/observation-preview",
        {
            "ref": draft.asset_ref.model_dump(),
            "draft_prompt": {
                "inspection_criteria": ["first", "second"],
                "sections": [
                    {
                        "text": "section business",
                        "title": "private title",
                        "v/x": "private unknown",
                    }
                ],
                "text": "last business",
                "editor_notes": {"text": "private editor note"},
                "unknown/key~": "private unknown",
                "instructions": ["valid sibling", {"text": "private invalid"}],
            },
        },
    )
    assert response.status_code == 200
    snippet = response.json()["snippet"]
    assert snippet["guidance"] == [
        question.observation_definition,
        "valid sibling",
        "first",
        "second",
        "section business",
        "last business",
    ]
    assert snippet["diagnostics"] == [
        {"path": "/instructions/1", "code": "invalid_shape"},
        {"path": "/sections/0/v~1x", "code": "unmapped_member"},
        {"path": "/unknown~1key~0", "code": "unmapped_member"},
    ]
    assert "private" not in snippet["text"]


@pytest.mark.parametrize(
    ("before_shape", "after_shape", "removed", "added"),
    [
        ({"0": "同一叶子"}, ["同一叶子"], "{", "["),
        (["同一叶子"], {"0": "同一叶子"}, "[", "{"),
        ({}, [], "{}", "[]"),
        ({"0": "旧叶子"}, ["新叶子"], "旧叶子", "新叶子"),
        ({"1": "其他", "0": "同一叶子"}, {"0": "同一叶子", "1": "其他"}, None, None),
    ],
)
def test_inspection_prompt_diff_retains_json_structure(
    library, before_shape, after_shape, removed, added
):
    question = next(
        a for a in library.capability_catalog() if a.asset_type == "question"
    )

    def saved_ref(version, shape):
        draft = change(question.model_dump(), "derive", version=version).json()
        template = {"task": "保持指引", "runtime_hint_shape": shape}
        result = change(draft, "save", fields={"structured_prompt": template})
        assert result.status_code == 200
        stored = result.json()
        assert stored["structured_prompt"] == template
        return question.asset_ref.model_dump() | {
            "version": version,
            "content_hash": stored["content_hash"],
        }

    before, after = saved_ref("2", before_shape), saved_ref("3", after_shape)
    result = request(
        "inspection/impact",
        {"asset_type": "question", "before": before, "after": after},
    )
    assert result.status_code == 200
    payload = result.json()
    assert payload["diff"]["before"] == before
    assert payload["diff"]["after"] == after
    projected = payload["observation_diff"]
    assert projected["before_character_count"] == projected["after_character_count"]
    assert projected["lines"] == []
    lines = payload["diff"]["prompt_diff"]
    if removed is None:
        assert lines == []
    else:
        assert any(line.startswith("- ") and removed in line for line in lines)
        assert any(line.startswith("+ ") and added in line for line in lines)
        assert any("runtime_hint_shape" in line for line in lines)


def test_capability_lifecycle_persistence_and_exact_dependencies(library):
    catalog = library.capability_catalog()
    q = next(a for a in catalog if a.asset_type == "question")
    published = q.model_dump()
    assert change(published, "save", fields={"description": "x"}).status_code == 422
    draft = change(published, "derive", version="2").json()
    assert change(published, "derive", version="2").status_code == 422
    fields = dict(
        structured_prompt={"task": "判断口鼻是否可见"},
        output_fields=[
            *draft["output_fields"],
            dict(
                field_key="additional",
                name="附加观察",
                required=False,
                data_type="boolean",
            ),
        ],
    )
    saved = change(draft, "save", fields=fields).json()
    assert saved["structured_prompt"] == fields["structured_prompt"]
    assert len(saved["output_fields"]) == 3
    assert saved["content_hash"] != draft["content_hash"]
    assert change(draft, "save", fields=fields).status_code == 422
    for state in ["candidate", "review", "approved", "published"]:
        previous = saved
        saved = change(saved, "advance").json()
        assert saved["lifecycle_status"] == state
        assert change(previous, "advance").status_code == 422
    assert library.get_asset("question", q.asset_ref).model_dump() == published
    assert not [
        s
        for s in library.capability_catalog()
        if s.asset_type == "rule"
        and s.question_dependencies[0].question_ref.version == "2"
    ]
    assert (
        "asset_in_use"
        in request(
            "capabilities/delete", {"kind": "question", "ref": q.asset_ref.model_dump()}
        ).text
    )


def test_destructive_change_requires_impact_review(library):
    q = next(a for a in library.capability_catalog() if a.asset_type == "question")
    draft = change(q.model_dump(), "derive", version="broken").json()
    draft = change(
        draft, "save", fields={"output_fields": draft["output_fields"][:1]}
    ).json()
    for _ in range(3):
        draft = change(draft, "advance").json()
    assert "breaking_change_requires_review" in change(draft, "advance").text
    assert (
        next(
            a for a in library.capability_catalog() if a.version == "broken"
        ).lifecycle_status
        == "approved"
    )


def test_tool_draft_and_unreferenced_delete_protection(library):
    tool = next(a for a in sample_snapshot().assets if a.asset_type == "tool")
    library.import_json(tool.model_dump_json())
    draft = change(tool.model_dump(), "derive", version="test").json()
    saved = change(draft, "save", fields={"output_schema": []}).json()
    assert saved["output_schema"] == []
    assert (
        "immutable_revision"
        in request(
            "capabilities/delete",
            {
                "kind": "tool",
                "ref": {
                    "asset_id": saved["tool_id"],
                    "version": "test",
                    "content_hash": saved["content_hash"],
                },
            },
        ).text
    )


def test_tool_input_contract_is_validated_and_reaches_impact_gate(library):
    sample = sample_snapshot()
    library.import_json(json.dumps([asset.model_dump() for asset in sample.assets]))
    library.publish_json(sample.release.model_dump_json())
    tool = next(asset for asset in sample.assets if asset.asset_type == "tool")
    draft = change(tool.model_dump(), "derive", version="input-revision").json()
    assert change(draft, "save", fields={"input_schema": []}).status_code == 422
    assert (
        change(draft, "save", fields={"implementation_ref": "unlocked"}).status_code
        == 422
    )
    updated_schema = {"type": "object", "properties": {"minimum": {"type": "number"}}}
    saved = change(draft, "save", fields={"input_schema": updated_schema}).json()
    exact = {
        "asset_id": saved["tool_id"],
        "version": saved["version"],
        "content_hash": saved["content_hash"],
    }
    assert (
        library.get_asset("tool", AssetVersionRef.model_validate(exact)).model_dump()
        == saved
    )
    for _ in range(3):
        saved = change(saved, "advance").json()
    conflict = change(saved, "advance")
    assert conflict.status_code == 422
    assert "breaking_change_requires_review" in conflict.text
    approved = ToolCapabilityDefinition.model_validate(saved)
    with pytest.raises(ImpactReviewRequired) as error:
        library.work_on_capability(approved, "advance")
    assert any(
        impact.reason == "tool_input_schema_changed"
        and impact.path == "tool_plan_steps[detect].tool_ref"
        for impact in error.value.impacts
    )


def test_subject_terms_and_exact_legacy_grounding(library, tmp_path, monkeypatch):
    release = parking_release()
    (ref,) = release.release.subject_refs
    assert ref.content_hash == (
        "sha256:379c9c11286a7678a96b5b65271265b246d1f5b367f2e335df36904d461cd6f7"
    )
    library.import_json(
        json.dumps([a.model_dump(exclude={"grounding_terms"}) for a in release.assets])
    )
    old = library.get_asset("subject", ref).model_dump()
    graph = graph_settings(release).model_dump()
    native = parking_grounding(ref)
    profile = {"subject_ref": ref.model_dump(), "profile": native.model_dump()}
    graph["grounding_profiles"] = [profile]
    engineering = tmp_path / "engineering.json"
    engineering.write_text(
        json.dumps(
            {
                "compiler_version": "M3.1/2",
                "engineering_manifest": engineering_locks().model_dump(),
                "graph_settings": graph,
            }
        )
    )
    monkeypatch.setenv("JIMU_SCENE_ENGINEERING", str(engineering))

    async def read(ref):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://workbench"
        ) as client:
            return await client.get(
                "/api/v1/capabilities/subject-grounding", params=ref
            )

    response = asyncio.run(read(ref.model_dump()))
    assert response.status_code == 200 and response.json() == {
        "subject_ref": ref.model_dump(),
        "profile_digest": digest(profile),
        "terms": native.terms,
    }
    assert (
        asyncio.run(
            read(ref.model_dump() | {"content_hash": "sha256:" + "0" * 64})
        ).status_code
        == 422
    )
    draft = change(old, "derive", version="terms-2").json()
    draft_ref = ref.model_dump() | {
        "version": draft["version"],
        "content_hash": draft["content_hash"],
    }
    assert asyncio.run(read(draft_ref)).json() is None
    for invalid, index, code in (
        ([" 自行车 ", "电动车", "两轮车"], 0, "grounding_term_whitespace"),
        (["自行车", " 自行车 "], 1, "grounding_term_whitespace"),
        (["自行车", "自行车"], 1, "grounding_term_duplicate"),
        (["自行车", "cafe\u0301"], 1, "grounding_term_not_nfc"),
        (["自行车", "café", "cafe\u0301"], 2, "grounding_term_not_nfc"),
        (["\u3000"], 0, "grounding_term_empty"),
        (["bike\u200b"], 0, "grounding_term_control"),
        (["bike</c>"], 0, "grounding_term_reserved"),
        ([123], 0, "string_type"),
    ):
        response = change(
            draft, "save", fields={"grounding_terms": invalid, "description": "partial"}
        )
        assert response.status_code == 422
        (issue,) = response.json()["detail"]
        assert issue["loc"] == ["body", "fields", "grounding_terms", index]
        assert issue["type"] == code
        assert (
            next(
                a.model_dump()
                for a in library.capability_catalog()
                if a.version == "terms-2"
            )
            == draft
        )
    for invalid in ([], None):
        assert (
            change(draft, "save", fields={"grounding_terms": invalid}).status_code
            == 422
        )
    source = draft | {"grounding_terms": [" 自行车 "], "description": "partial"}
    del source["content_hash"]
    rejected_hash = request("assets/hash", {"asset_json": json.dumps(source)})
    assert (
        rejected_hash.status_code == 422 and "grounding_terms.0" in rejected_hash.text
    )

    english = change(old, "derive", version="native-english").json()
    english_terms = ["electric bicycle", "cargo  bicycle"]
    english = change(english, "save", fields={"grounding_terms": english_terms})
    assert english.status_code == 200
    assert english.json()["grounding_terms"] == english_terms
    terms = ["自行车", "电动车", "两轮车"]
    saved = change(draft, "save", fields={"grounding_terms": terms}).json()
    assert saved["content_hash"] != draft["content_hash"]
    assert saved["grounding_terms"] == terms
    for state in ("candidate", "review", "approved", "published"):
        saved = change(saved, "advance").json()
        assert saved["lifecycle_status"] == state
    assert library.get_asset("subject", ref).model_dump() == old
    assert (
        next(
            a
            for a in AssetLibrary(library.path).capability_catalog()
            if a.version == "terms-2"
        ).model_dump()
        == saved
    )
