"""Exercise the overview against published, bound and configured exact revisions."""

import json
from contextlib import closing
from sqlite3 import connect

from fastapi.testclient import TestClient

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from jimu.api.app import app
from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane import AssetLibrary, seal_declaration
from jimu.control_plane.assets import RuleDefinition
from jimu.control_plane.snapshot import ScenarioReleaseSpec
from tests.api.test_workbench import evidence
from tests.host.deployment_fixture import INPUTS


def seed_overview(tmp_path, monkeypatch):
    mask = mask_release()[0]
    parking = parking_release()
    for key, value in {
        "JIMU_ASSET_DB": tmp_path / "assets.sqlite",
        "JIMU_DEPLOYMENT_DB": tmp_path / "ledger.sqlite",
        "JIMU_POLICY_DB": tmp_path / "policy.sqlite",
        "JIMU_OPERATIONS_DB": tmp_path / "points.sqlite",
        "JIMU_TEST_DISPATCH_LOG": tmp_path / "dispatch.log",
        "JIMU_REGISTRY_FACTORY": "tests.host.deployment_fixture:installed",
        "JIMU_SCENE_ENGINEERING": tmp_path / "engineering.json",
    }.items():
        monkeypatch.setenv(key, str(value))
    for key in ("JIMU_EXECUTION_INDEX", "JIMU_EXECUTION_ARCHIVE"):
        monkeypatch.delenv(key, raising=False)
    engineering = json.loads((INPUTS / "mask.engineering.json").read_text())
    (tmp_path / "engineering.json").write_text(
        json.dumps(
            {
                key: engineering[key]
                for key in (
                    "compiler_version",
                    "engineering_manifest",
                    "graph_settings",
                )
            }
        )
    )

    library = AssetLibrary(tmp_path / "assets.sqlite")
    for scene in (mask, parking):
        library.import_json(canonical_bytes(scene.assets))
    library.publish_json(canonical_bytes(parking.release))
    mask_rule = next(a for a in mask.assets if isinstance(a, RuleDefinition))
    runs = evidence(mask, tmp_path, monkeypatch)["runs"]
    for version in ("2", "10"):
        rule = seal_declaration(
            RuleDefinition,
            {
                **mask_rule.model_dump(exclude={"content_hash"}),
                "version": version,
            },
        )
        library.import_json(canonical_bytes([rule]))
        if version == "2":
            second = rule
            runs.append({**runs[0], "rule_ref": second.asset_ref.model_dump()})
    for rule in parking.release.categories:
        runs.append(
            {
                **runs[0],
                "rule_ref": rule.rule_ref.model_dump(),
                "samples": runs[0]["samples"]
                if rule.category_id == "outside_marked_bay"
                else [
                    {**sample, "observed": "unknown"} for sample in runs[0]["samples"]
                ],
            }
        )
    report = tmp_path / "evaluation.json"
    report.write_text(json.dumps({"runs": runs}))

    client = TestClient(app)
    operations = "/api/v1/operations"

    def bind(rule, release_version, name, scopes):
        release = seal_declaration(
            ScenarioReleaseSpec,
            {
                **mask.release.model_dump(exclude={"content_hash"}),
                "version": release_version,
                "metadata": {"name": name},
                "categories": [
                    {"category_id": rule.category_id, "rule_ref": rule.asset_ref}
                ],
            },
        )
        ref = library.publish_json(canonical_bytes(release))
        compiled = client.post("/api/v1/scenes/compile", json={"ref": ref.model_dump()})
        assert compiled.status_code == 200, compiled.text
        bundle = compiled.json()["bundle"]
        result = client.post(
            operations + "/bind",
            json={
                "release_ref": ref.model_dump(),
                "bundle_digest": bundle["bundle_hash"],
                "approval": {
                    "expected_bundle_digest": bundle["bundle_hash"],
                    "policy_lock": bundle["policy_lock"],
                },
                "unknown_policy": "manual_review",
            },
        )
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["policy_status"] == "registered"
        for project, point in scopes:
            saved = client.put(
                operations + "/point",
                json={
                    "expected_revision": 0,
                    "settings": {
                        "deployment_digest": body["policy"]["deployment"][
                            "deployment_digest"
                        ],
                        "policy_digest": body["policy"]["policy_digest"],
                        "project": project,
                        "point": point,
                        "schedule": "UTC 全天",
                        "alert_level": "low",
                        "desired_unknown_policy": "manual_review",
                    },
                },
            )
            assert saved.status_code == 200, saved.text
        return ref, body

    original, _ = bind(mask_rule, "1", "人员口罩巡检", [("园区东区", "入口-n02-task")])
    selected, _ = bind(
        second,
        "2-n02-task",
        "人员口罩巡检-n02-task",
        [
            ("园区东区", "入口-n02-task"),
            ("园区西区", "门厅"),
        ],
    )
    _, orphan = bind(second, "3", "历史档案残缺", [("未核验项目", "缺绑定点位")])
    with closing(connect(tmp_path / "ledger.sqlite")) as db, db:
        # Exercise an incomplete readback without manufacturing a bound receipt.
        db.execute(
            "DELETE FROM binding_attempts WHERE digest=?",
            (orphan["trace"]["binding"]["attempt_digest"],),
        )
    # The current inputs can change after a successful bind.
    runs[1]["samples"] = [
        {**sample, "observed": "unknown"} for sample in runs[1]["samples"]
    ]
    report.write_text(json.dumps({"runs": runs}))
    return client, original, selected


def test_overview_projects_online_scope_and_prioritizes_live_versions(
    tmp_path, monkeypatch
):
    client, original, selected = seed_overview(tmp_path, monkeypatch)
    response = client.get("/api/v1/inspection/overview")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["algorithm_count"] == 3
    assert body["coverage"] == {"projects": 2, "points": 2}
    assert body["online_algorithms"] == 1
    assert body["launch_passed_algorithms"] == 0
    assert body["unresolved_points"] == 1
    rows = {row["selected"]["rule_ref"]["asset_id"]: row for row in body["rows"]}
    mask = rows["person_visible_no_mask"]
    assert mask["coverage"] == body["coverage"]
    current = mask["selected"]
    assert current["rule_ref"]["version"] == "2"
    assert current["status"] == "online"
    assert current["current_gate"]["status"] == "failed"
    assert len(current["scopes"]) == 1
    [scope] = current["scopes"]
    assert scope["release"]["ref"] == selected.model_dump()
    assert scope["launch_metrics"] is None
    assert {(p["project"], p["point"]) for p in scope["points"]} == {
        ("园区东区", "入口-n02-task"),
        ("园区西区", "门厅"),
    }
    latest, first = mask["history"]
    assert (
        latest["rule_ref"]["version"] == "10"
        and latest["status"] == "pending_evaluation"
    )
    assert latest["current_gate"]["status"] == "missing"
    assert first["status"] == "online"
    assert first["scopes"][0]["release"]["ref"] == original.model_dump()
    assert (
        first["current_gate"]["status"] == "passed"
        and first["scopes"][0]["launch_metrics"] is None
    )
    assert (
        rows["parking_outside_marked_bay"]["selected"]["status"] == "pending_deployment"
    )
    blocked = rows["parking_wheel_on_tactile_paving"]["selected"]
    assert blocked["status"] == "pending_evaluation"
    assert (
        blocked["current_gate"]["precision"] is None
        and blocked["current_gate"]["recall"] == 0
    )
    assert not (tmp_path / "dispatch.log").exists()

    monkeypatch.delenv("JIMU_DEPLOYMENT_DB")
    unconfigured = client.get("/api/v1/inspection/overview").json()
    assert (
        unconfigured["coverage"] is None and unconfigured["online_algorithms"] is None
    )
    assert unconfigured["unresolved_points"] == 3


def test_create_independent_draft_uses_validation_and_rejects_conflicts(
    tmp_path, monkeypatch
):
    assets = tmp_path / "assets.sqlite"
    monkeypatch.setenv("JIMU_ASSET_DB", str(assets))
    scene = mask_release()[0]
    library = AssetLibrary(assets)
    library.import_json(canonical_bytes(scene.assets))
    source = next(a for a in scene.assets if isinstance(a, RuleDefinition))
    client = TestClient(app)
    base = "/api/v1/rules/drafts"
    rule = source.model_dump() | {
        "rule_id": "entrance_mask_check",
        "category_id": "entrance_mask_check",
        "name": "入口口罩检查",
        "version": "1",
        "lifecycle_status": "draft",
    }
    draft = {"source_ref": None, "rule": rule}
    checked = client.post(base + "/check", json=draft)
    assert checked.status_code == 200 and checked.json()["errors"] == [], checked.text
    body = {"draft": draft, "checked_ref": checked.json()["rule_ref"]}
    created = client.post(base + "/save", json=body)
    assert created.status_code == 200, created.text
    stored = RuleDefinition.model_validate(created.json())
    assert stored.asset_ref.model_dump() == checked.json()["rule_ref"]
    assert stored.rule_id == stored.category_id == "entrance_mask_check"
    assert library.get_asset("rule", source.asset_ref) == source

    def read_tables():
        with closing(connect(assets)) as db:
            return tuple(
                db.execute(query).fetchall()
                for query in (
                    "SELECT * FROM assets ORDER BY kind,id,version",
                    "SELECT * FROM asset_reference_index ORDER BY use_json",
                )
            )

    valid = read_tables()
    rejected = client.post(base + "/save", json=body)
    assert rejected.status_code == 422
    assert rejected.json()["detail"][0]["type"] == "rule_id_exists"
    wrong_category = rule | {
        "rule_id": "different_rule",
        "category_id": source.category_id,
    }
    rejected = client.post(
        base + "/save", json=body | {"draft": draft | {"rule": wrong_category}}
    )
    assert rejected.status_code == 422
    assert rejected.json()["detail"][0]["type"] == "invalid_new_rule_category"
    rejected = client.post(
        base + "/save",
        json=body | {"draft": draft | {"source_ref": source.asset_ref.model_dump()}},
    )
    assert rejected.status_code == 422 and "same rule and category" in rejected.text
    assert read_tables() == valid
