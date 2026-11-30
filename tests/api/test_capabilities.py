"""The FE-1 catalog writes through the persistent control-plane gates."""

import json

import pytest

from examples.m3_2_mask.scene import mask_release
from jimu.control_plane import AssetLibrary
from tests.api.test_workbench import request
from tests.control_plane.samples import sample_snapshot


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
