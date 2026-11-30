"""Exercise workbench mappings through HTTP against locked declarations and WP-A1."""

import asyncio
import json
from sqlite3 import connect

import httpx
import pytest

from examples.m3_2_mask.scene import mask_release
from jimu.api.app import app
from jimu.api.scenes import ScenePublishConflict
from jimu.api.workbench import installed_registry
from jimu.control_plane import AssetLibrary
from jimu.control_plane.offline_gate import OfflineEvidence
from tests.control_plane.samples import revise
from tests.host.deployment_fixture import INPUTS, installed, wrong_renderer
from tests.samples import case_bytes


def request(route, payload):
    async def send():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://workbench"
        ) as client:
            return await client.post("/api/v1/" + route, json=payload)

    return asyncio.run(send())


@pytest.fixture
def scene():
    return mask_release()[0]


def source(scene):
    return {"snapshot_json": scene.model_dump_json()}


def rule_ref(scene):
    return scene.release.categories[0].rule_ref.model_dump()


def evidence(scene, tmp_path, monkeypatch, prediction="true"):
    ref = rule_ref(scene)
    report = {
        "runs": [
            {
                "rule_ref": ref,
                "dataset_ref": dict(ref, asset_id="labelled-mask-test"),
                "minimum_precision": 1,
                "minimum_recall": 1,
                "samples": [
                    {"sample_id": "a", "expected": "true", "observed": prediction},
                    {"sample_id": "b", "expected": "false", "observed": "false"},
                ],
            }
        ]
    }
    path = tmp_path / "evaluation.json"
    path.write_text(json.dumps(report))
    monkeypatch.setenv("JIMU_OFFLINE_EVIDENCE", str(path))
    return report


def test_semantic_hash_and_revision_identity(scene):
    asset = next(a for a in scene.assets if a.asset_type == "question")
    body = asset.model_dump()
    del body["content_hash"]
    response = request("assets/hash", {"asset_json": json.dumps(body)})
    assert response.json() == asset.asset_ref.model_dump()
    body["structured_prompt"]["new"] = "different question"
    assert (
        request("assets/hash", {"asset_json": json.dumps(body)}).json()
        != response.json()
    )


def test_publication_issues_and_two_independent_gates(scene, monkeypatch, tmp_path):
    evidence(scene, tmp_path, monkeypatch)
    assert request("releases/gate", source(scene)).json()["ready"]
    raw = scene.model_dump()
    raw["assets"] = [a for a in raw["assets"] if a["asset_type"] != "question"]
    gate = request("releases/gate", {"snapshot_json": json.dumps(raw)}).json()
    assert not gate["ready"] and gate["offline_status"] == "passed"
    causes = [
        i for i in gate["structural"]["issues"] if i["code"] == "missing_reference"
    ]
    assert len({i["path"] for i in causes}) >= 3
    assert len({i["reference"]["content_hash"] for i in causes}) == 1
    report = evidence(scene, tmp_path, monkeypatch, "unknown")
    gate = request("releases/gate", source(scene)).json()
    assert not gate["ready"] and gate["offline"][0]["recall"] == 0
    report["runs"][0]["rule_ref"]["version"] = "old"
    (tmp_path / "evaluation.json").write_text(json.dumps(report))
    assert (
        request("releases/gate", source(scene)).json()["offline"][0]["status"]
        == "missing"
    )
    report["runs"] *= 2
    with pytest.raises(ValueError, match="ambiguous offline evidence"):
        OfflineEvidence.model_validate(report)


def test_scene_publication_rechecks_gate_and_compiles_exact_persisted_snapshot(
    scene, monkeypatch, tmp_path
):
    database = tmp_path / "scenes.db"
    monkeypatch.setenv("JIMU_ASSET_DB", str(database))
    monkeypatch.delenv("JIMU_OFFLINE_EVIDENCE", raising=False)
    library = AssetLibrary(database)
    library.import_json(json.dumps([asset.model_dump() for asset in scene.assets]))
    base = library.publish_json(scene.release.model_dump_json())
    selection = {
        "scenario_id": "new_mask",
        "version": "1",
        "name": "新巡检场景",
        "base_ref": base.model_dump(),
        "categories": [category.model_dump() for category in scene.release.categories],
        "active_category_ids": scene.release.active_category_ids,
    }
    complete = request("scenes/candidate", selection)
    assert complete.status_code == 200, complete.text
    candidate = {"snapshot_json": complete.json()["snapshot_json"]}
    structural_only = request("scenes/gate", candidate).json()
    assert structural_only["structural"]["snapshot"] and not structural_only["ready"]
    denied = request("scenes/publish", candidate)
    assert denied.status_code == 409
    assert denied.json()["detail"] == {"kind": "gate_rejected", "gate": structural_only}

    evidence(scene, tmp_path, monkeypatch)
    assert request("scenes/gate", candidate).json()["ready"]
    question = scene.release.question_refs[0].model_dump()
    incomplete = request(
        "scenes/candidate", dict(selection, omitted_questions=[question])
    )
    blocked = request(
        "scenes/publish", {"snapshot_json": incomplete.json()["snapshot_json"]}
    )
    assert blocked.status_code == 409
    rejection = blocked.json()["detail"]
    assert rejection["kind"] == "gate_rejected"
    detail = rejection["gate"]
    assert detail["offline_status"] == "passed"
    issues = detail["structural"]["issues"]
    assert len(issues) == 5
    assert all(
        issue["code"] == "missing_reference" and issue["reference"] == question
        for issue in issues
    )
    with connect(database) as db:
        assert db.execute("SELECT id FROM releases").fetchall() == [(base.asset_id,)]

    locked = request("scenes/publish", candidate)
    assert locked.status_code == 200, locked.text
    published = locked.json()
    identity = {"ref": published["ref"]}
    assert request("scenes/read", identity).json() == published
    config = json.loads((INPUTS / "mask.engineering.json").read_bytes())
    engineering = tmp_path / "engineering.json"
    engineering.write_text(
        json.dumps(
            {
                key: config[key]
                for key in (
                    "compiler_version",
                    "engineering_manifest",
                    "graph_settings",
                )
            }
        )
    )
    monkeypatch.setenv("JIMU_SCENE_ENGINEERING", str(engineering))
    compiled = request("scenes/compile", identity)
    assert compiled.status_code == 200, compiled.text
    bundle = compiled.json()["bundle"]
    assert bundle["source_snapshot_ref"] == published["ref"]
    assert request("scenes/read", identity).json()["bundles"] == [bundle]
    assert request("scenes/compile", identity).json() == compiled.json()


def test_scene_write_checks_reports_for_inactive_selected_revisions(
    scene, monkeypatch, tmp_path
):
    from examples.m3_2_parking.create_release import parking_release

    database = tmp_path / "scenes.db"
    monkeypatch.setenv("JIMU_ASSET_DB", str(database))
    library = AssetLibrary(database)
    parking = parking_release()
    for original in (scene, parking):
        library.import_json(
            json.dumps([asset.model_dump() for asset in original.assets])
        )
    base = library.publish_json(scene.release.model_dump_json())
    evidence(scene, tmp_path, monkeypatch)
    selection = {
        "scenario_id": "mask_plus_parking",
        "version": "1",
        "name": "组合场景",
        "base_ref": base.model_dump(),
        "categories": [
            row.model_dump()
            for row in [*scene.release.categories, parking.release.categories[0]]
        ],
        "active_category_ids": scene.release.active_category_ids,
    }
    snapshot = request("scenes/candidate", selection)
    assert snapshot.status_code == 200, snapshot.text
    candidate = {"snapshot_json": snapshot.json()["snapshot_json"]}
    check = request("scenes/gate", candidate).json()
    assert check["structural"]["snapshot"] and not check["ready"]
    assert {row["status"] for row in check["offline"]} == {"passed", "missing"}
    assert request("scenes/publish", candidate).status_code == 409


def test_scene_publish_conflicts_match_documented_discriminated_response(
    scene, monkeypatch, tmp_path
):
    database = tmp_path / "scenes.db"
    monkeypatch.setenv("JIMU_ASSET_DB", str(database))
    library = AssetLibrary(database)
    library.import_json(json.dumps([asset.model_dump() for asset in scene.assets]))
    base = library.publish_json(scene.release.model_dump_json())
    evidence(scene, tmp_path, monkeypatch)

    def candidate(name, scenario_id="race"):
        reply = request(
            "scenes/candidate",
            {
                "scenario_id": scenario_id,
                "version": "1",
                "name": name,
                "base_ref": base.model_dump(),
                "categories": [
                    category.model_dump() for category in scene.release.categories
                ],
                "active_category_ids": scene.release.active_category_ids,
            },
        )
        assert reply.status_code == 200, reply.text
        return {"snapshot_json": reply.json()["snapshot_json"]}

    def storage():
        with connect(database) as db:
            return (
                db.execute("SELECT * FROM releases ORDER BY id,version").fetchall(),
                db.execute(
                    "SELECT * FROM asset_reference_index ORDER BY use_json"
                ).fetchall(),
            )

    document = app.openapi()
    wire = document["paths"]["/api/v1/scenes/publish"]["post"]["responses"]["409"]
    assert wire["content"]["application/json"]["schema"]["$ref"] == (
        "#/components/schemas/ScenePublishConflict"
    )
    schemas = document["components"]["schemas"]
    detail_schema = schemas["ScenePublishConflict"]["properties"]["detail"]
    variants = detail_schema["discriminator"]["mapping"]
    assert detail_schema["discriminator"]["propertyName"] == "kind"
    assert set(variants) == {"gate_rejected", "library_conflict", "snapshot_rejected"}
    for kind, model in variants.items():
        schema = schemas[model.rsplit("/", 1)[-1]]
        assert "kind" in schema["required"]
        assert schema["properties"]["kind"]["const"] == kind

    first, second = candidate("首份"), candidate("同版本撞车")
    assert first != second
    for ready in (first, second):
        assert request("scenes/gate", ready).json()["ready"]
    accepted = request("scenes/publish", first)
    assert accepted.status_code == 200
    before = storage()
    conflict = request("scenes/publish", second)
    assert conflict.status_code == 409
    assert ScenePublishConflict.model_validate(conflict.json()).detail.model_dump() == {
        "kind": "library_conflict",
        "code": "revision_conflict",
    }
    assert storage() == before
    assert request("scenes/publish", first).json() == accepted.json()
    assert (
        request("scenes/read", {"ref": accepted.json()["ref"]}).json()
        == accepted.json()
    )
    assert storage() == before

    pending = candidate("依赖状态变动", "stale_question")
    assert request("scenes/gate", pending).json()["ready"]
    question = scene.release.question_refs[0]
    library.deprecate("question", question)
    before = storage()
    rejected = request("scenes/publish", pending)
    assert rejected.status_code == 409
    detail = ScenePublishConflict.model_validate(rejected.json()).detail
    assert detail.kind == "snapshot_rejected"
    assert any(
        issue.code == "lifecycle_not_published" and issue.reference == question
        for issue in detail.issues
    )
    assert storage() == before

    monkeypatch.delenv("JIMU_OFFLINE_EVIDENCE")
    denied = request("scenes/publish", pending)
    assert denied.status_code == 409
    detail = ScenePublishConflict.model_validate(denied.json()).detail
    assert detail.kind == "gate_rejected" and not detail.gate.ready
    assert storage() == before


def test_wp_a1_truth_table_and_single_row(scene):
    body = dict(source(scene), rule_ref=rule_ref(scene))
    table = request("rules/trials", body).json()
    assert len(table) == 9
    args = {
        "person_mask_observation:face_assessable": "unknown",
        "person_mask_observation:mask_absent": "false",
    }
    (row,) = request("rules/trials", dict(body, inputs=args)).json()
    assert row in table
    assert row["result"]["judgment"]["status"] == "UNCERTAIN"
    assert row["result"]["trace"]["nodes"][-1]["truth"]["value"] == "unknown"
    assert request("rules/trials", dict(body, inputs={})).status_code == 422
    assert (
        request(
            "rules/trials", dict(body, rule_ref=dict(body["rule_ref"], version="old"))
        ).status_code
        == 422
    )


@pytest.mark.parametrize("case", ["03", "04"])
def test_wp_a1_frozen_fact_projections_on_mask_rule(scene, case):
    # Feed the frozen availability vectors into the two observation slots of
    # the actual release. Compare runtime fail-fast / final truth projections.
    facts = json.loads(case_bytes(case, "input", suite="wp_a1"))["facts"]
    expected = json.loads(case_bytes(case, "expected", suite="wp_a1"))
    target = {
        "rule_ref": rule_ref(scene),
        "target_instance_id": "obj",
        "target_kind": "OBJECT",
        "category_id": scene.release.active_category_ids[0],
        "applicable_subject_ref": scene.release.subject_refs[0].model_dump(),
    }
    question = scene.release.question_refs[0].model_dump()
    records = [
        {
            "fact_id": field,
            "execution_ref": "attempt",
            "status": fact["status"].upper(),
            "value": fact["value"],
            "fact_ref": {
                "source": "observation",
                "scope": "TARGET",
                "image_execution_id": "frame",
                "target_instance_id": "obj",
                "question_ref": question,
                "field_key": field,
            },
        }
        for field, fact in zip(("face_assessable", "mask_absent"), facts, strict=True)
    ]
    body = dict(
        source(scene),
        target=target,
        facts={
            "image_execution_id": "frame",
            "target_instance_id": "obj",
            "n04_final_attempt_id": "attempt",
            "n05_execution_id": None,
            "facts": records,
        },
    )
    reply = request("rules/evaluate", body)
    assert reply.status_code == 200, reply.text
    res = reply.json()
    assert res["judgment"]["status"] == expected["rule_judgment"]
    if case == "03":
        assert res["judgment"]["error_code"] == expected["error_code"]
        assert res["trace"]["nodes"] == []
    else:
        assert (
            res["trace"]["nodes"][-1]["truth"]["value"].upper()
            == expected["logical_result"]
        )


def test_compile_bind_and_unknown_routing(scene, tmp_path, monkeypatch):
    config = json.loads((INPUTS / "mask.engineering.json").read_bytes())
    build = dict(
        source(scene),
        **{
            k: config[k]
            for k in ("compiler_version", "engineering_manifest", "graph_settings")
        },
    )
    monkeypatch.delenv("JIMU_OFFLINE_EVIDENCE", raising=False)
    assert request("bundles/compile", build).status_code == 409
    evidence(scene, tmp_path, monkeypatch)
    response = request("bundles/compile", build)
    assert response.status_code == 200, response.text
    bundle = response.json()["bundle"]
    assert bundle["source_snapshot_ref"] == scene.release.asset_ref.model_dump()
    bind = dict(
        build,
        expected_bundle_digest=bundle["bundle_hash"],
        policy_lock=bundle["policy_lock"],
        unknown_policy="recapture",
    )
    monkeypatch.setenv("JIMU_POLICY_DB", str(tmp_path / "policy.db"))
    monkeypatch.setitem(app.dependency_overrides, installed_registry, wrong_renderer)
    assert (
        request("deployments/bind", bind).json()["code"] == "ENGINEERING_LOCK_MISMATCH"
    )
    monkeypatch.setitem(app.dependency_overrides, installed_registry, installed)
    receipt = request("deployments/bind", bind).json()
    assert receipt["deployment"]["bundle_digest"] == bundle["bundle_hash"]
    assert request("deployments/bind", bind).json() == receipt
    trial = request(
        "rules/trials", dict(source(scene), rule_ref=rule_ref(scene))
    ).json()
    for row in trial:
        judgment = row["result"]["judgment"]
        reply = request(
            "deployments/disposition",
            {
                "policy_digest": receipt["policy_digest"],
                "judgment": judgment,
            },
        )
        assert reply.status_code == 200, reply.text
        assert reply.json()["action"] == (
            "recapture" if judgment["status"] == "UNCERTAIN" else None
        )


def test_exact_revision_diff_and_switch_blockers(scene, tmp_path, monkeypatch):
    path = tmp_path / "assets.db"
    monkeypatch.setenv("JIMU_ASSET_DB", str(path))
    library = AssetLibrary(path)
    old = next(a for a in scene.assets if a.asset_type == "question")
    broken = revise(
        old,
        version="2",
        structured_prompt={"uncertainty": "line one\nline two"},
        output_fields=[f for f in old.output_fields if f.field_key != "mask_absent"],
    )
    library.import_json(broken.model_dump_json())
    library.import_json(json.dumps([a.model_dump() for a in scene.assets]))
    library.publish_json(scene.release.model_dump_json())
    pair = {
        "asset_type": "question",
        "before": old.asset_ref.model_dump(),
        "after": broken.asset_ref.model_dump(),
    }
    diff = request("assets/diff", pair).json()
    assert diff["switch_blocked"] and diff["downstream"]["releases"] == [
        scene.release.asset_ref.model_dump()
    ]
    assert diff["broken_paths"][0]["path"].startswith("ast_definition[")
    assert any("line two" in line for line in diff["prompt_diff"])
    check = dict(pair, candidate_snapshot_json=scene.model_dump_json())
    assert request("assets/check-switch", check).status_code == 409
    pair["after"]["content_hash"] = "sha256:" + "0" * 64
    assert request("assets/diff", pair).status_code == 422


def test_switch_requires_reissued_locks_and_valid_field_paths(
    scene, monkeypatch, tmp_path
):
    from tests.control_plane.test_asset_library import _mask_v2

    candidate = _mask_v2(scene)
    path = tmp_path / "versions.db"
    monkeypatch.setenv("JIMU_ASSET_DB", str(path))
    library = AssetLibrary(path)
    for snapshot in (scene, candidate):
        library.import_json(json.dumps([a.model_dump() for a in snapshot.assets]))
        library.publish_json(snapshot.release.model_dump_json())
    check = {
        "asset_type": "question",
        "before": scene.release.question_refs[0].model_dump(),
        "after": candidate.release.question_refs[0].model_dump(),
    }

    def switch(snapshot):
        return request(
            "assets/check-switch",
            dict(check, candidate_snapshot_json=snapshot.model_dump_json()),
        )

    assert switch(scene).status_code == 409
    assert switch(candidate).status_code == 200
    rule = next(a for a in candidate.assets if a.asset_type == "rule")
    ast = rule.ast_definition.model_dump()
    ast["root"]["left"]["right"]["declaration"]["fact_ref"]["field_key"] = "vanished"
    bad_rule = revise(rule, version="3", ast_definition=ast)
    bad_release = revise(
        candidate.release,
        version="3",
        categories=[
            {
                "category_id": rule.category_id,
                "rule_ref": bad_rule.asset_ref,
            }
        ],
    )
    broken = candidate.model_copy(
        update={
            "release": bad_release,
            "assets": [bad_rule if a == rule else a for a in candidate.assets],
        }
    )
    response = switch(broken)
    assert response.status_code == 409
    assert any(i["path"] == "$.root.left.right" for i in response.json()["detail"])


def test_editing_trials_and_immutable_save_use_exact_rule_and_producer_locks(
    scene, tmp_path, monkeypatch
):
    path = tmp_path / "drafts.sqlite"
    monkeypatch.setenv("JIMU_ASSET_DB", str(path))
    library = AssetLibrary(path)
    library.import_json(json.dumps([a.model_dump() for a in scene.assets]))
    source_rule = next(a for a in scene.assets if a.asset_type == "rule")
    question = next(a for a in scene.assets if a.asset_type == "question")
    broken = revise(
        question,
        version="2",
        lifecycle_status="draft",
        output_fields=[
            f for f in question.output_fields if f.field_key != "mask_absent"
        ],
    )
    library.import_json(broken.model_dump_json())
    draft = {
        "source_ref": source_rule.asset_ref.model_dump(),
        "rule": dict(source_rule.model_dump(), version="2", lifecycle_status="draft"),
    }
    check = request("rules/drafts/check", draft)
    assert check.status_code == 200, check.text
    ref = check.json()["rule_ref"]
    assert check.json()["errors"] == []

    response = request(
        "rules/trials",
        {
            "draft": draft,
            "inputs": {
                "person_mask_observation:face_assessable": "unknown",
                "person_mask_observation:mask_absent": "false",
            },
        },
    )
    assert response.status_code == 200, response.text
    (row,) = response.json()
    assert row["result"]["trace"]["evaluation"]["rule_ref"] == ref
    assert row["result"]["trace"]["nodes"][-1]["truth"]["value"] == "unknown"
    assert len(request("rules/trials", {"draft": draft}).json()) == 9

    def rebind(node):
        if isinstance(node, dict):
            for k, value in node.items():
                if k == "question_ref":
                    node[k] = broken.asset_ref.model_dump()
                else:
                    rebind(value)
        elif isinstance(node, list):
            for child in node:
                rebind(child)

    bad_draft = json.loads(json.dumps(draft))
    rebind(bad_draft["rule"])
    bad_check = request("rules/drafts/check", bad_draft)
    assert bad_check.status_code == 200, bad_check.text
    assert bad_check.json()["errors"][0]["source_ast_path"] == "$.root.left.right"
    assert (
        request(
            "rules/drafts/save", {"draft": bad_draft, "checked_ref": ref}
        ).status_code
        == 422
    )
    assert source_rule == library.get_asset("rule", source_rule.asset_ref)
    assert not any(
        a.asset_type == "rule" and a.version == "2"
        for a in library.capability_catalog()
    )

    save = request("rules/drafts/save", {"draft": draft, "checked_ref": ref})
    assert save.status_code == 200, save.text
    assert save.json()["content_hash"] == ref["content_hash"]
    assert save.json()["lifecycle_status"] == "draft"
    assert source_rule == library.get_asset("rule", source_rule.asset_ref)
