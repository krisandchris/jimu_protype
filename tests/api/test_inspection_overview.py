"""Exercise the overview against published, bound and configured exact revisions."""

import json
from contextlib import closing
from sqlite3 import connect

from fastapi.testclient import TestClient

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from jimu.api.app import app, create_app
from jimu.api.launch_evaluations import LaunchGateSnapshot
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.control_plane import AssetLibrary, seal_declaration
from jimu.control_plane.assets import RuleDefinition
from jimu.control_plane.snapshot import ScenarioReleaseSpec
from jimu.runtime.adapters import AdapterRegistry
from jimu_host.deployment_registry import (
    BuildConfiguration,
    DeploymentApproval,
    DeploymentRegistry,
)
from tests.api.test_workbench import evidence
from tests.host.deployment_fixture import INPUTS, installed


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
        # Pre-workbench deployments only have their original public host records.
        ledger = DeploymentRegistry(tmp_path / "ledger.sqlite")
        build = ledger.build(
            library,
            ref,
            BuildConfiguration.model_validate_json(
                (INPUTS / "mask.engineering.json").read_bytes()
            ),
        )
        bound = ledger.bind(
            build.build_digest,
            DeploymentApproval.model_validate_json(
                json.dumps(
                    {
                        "expected_bundle_digest": bundle["bundle_hash"],
                        "policy_lock": bundle["policy_lock"],
                    }
                )
            ),
            installed(),
        )
        result = client.put(
            operations + "/policy",
            json={
                "attempt_digest": bound.attempt_digest,
                "deployment_digest": bound.deployment_digest,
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
    assert scope["launch_status"] == "missing"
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


def alternate_installation():
    registry = installed()
    return AdapterRegistry(
        registry.registry_id, "alternate-launch", registry.slots.values()
    )


def test_launch_metrics_are_immutable_per_deployment(tmp_path, monkeypatch):
    client, _, legacy_release = seed_overview(tmp_path, monkeypatch)
    report_file = tmp_path / "evaluation.json"
    runs = json.loads(report_file.read_text())["runs"]
    run = runs[1]
    run["samples"] = [
        {"sample_id": "positive", "expected": "true", "observed": "true"},
        {"sample_id": "negative", "expected": "false", "observed": "false"},
        {"sample_id": "unknown", "expected": "false", "observed": "unknown"},
    ]

    def write_evidence():
        report_file.write_text(json.dumps({"runs": runs}))

    write_evidence()

    def post(path, payload):
        response = client.post("/api/v1/" + path, json=payload)
        assert response.status_code == 200, response.text
        return response.json()

    def get():
        response = client.get("/api/v1/inspection/overview")
        assert response.status_code == 200, response.text
        return response.json()

    def selected(overview):
        return next(
            r["selected"]
            for r in overview["rows"]
            if r["selected"]["rule_ref"] == run["rule_ref"]
        )

    selection = {
        "kind": "rule",
        "target_ref": run["rule_ref"],
        "dataset_ref": run["dataset_ref"],
    }
    report = post("evaluations", selection)["report"]
    assert report["status"] == "passed"
    assert (report["precision"], report["recall"], report["unknown_rate"]) == (
        1,
        1,
        1 / 3,
    )
    legacy = post("scenes/read", {"ref": legacy_release.model_dump()})
    [category] = legacy["snapshot"]["release"]["categories"]
    candidate = post(
        "scenes/candidate",
        {
            "scenario_id": "live_mask",
            "version": "1",
            "name": "上线评测新场景",
            "base_ref": legacy_release.model_dump(),
            "categories": [category],
            "active_category_ids": [category["category_id"]],
        },
    )
    source = {"snapshot_json": candidate["snapshot_json"]}
    assert (
        post("scenes/gate", source)["offline"][0]["evidence_digest"]
        == report["evidence_digest"]
    )
    ref = post("scenes/publish", source)["ref"]
    bundle = post("scenes/compile", {"ref": ref})["bundle"]
    body = {
        "release_ref": ref,
        "bundle_digest": bundle["bundle_hash"],
        "approval": {
            "expected_bundle_digest": bundle["bundle_hash"],
            "policy_lock": bundle["policy_lock"],
        },
        "unknown_policy": "manual_review",
    }
    first = post("operations/bind", body)
    first_dep = first["trace"]["binding"]["outcome"]["deployment_digest"]

    def save_point(install):
        policy = install["policy"]
        response = client.put(
            "/api/v1/operations/point",
            json={
                "expected_revision": 0,
                "settings": {
                    "deployment_digest": policy["deployment"]["deployment_digest"],
                    "policy_digest": policy["policy_digest"],
                    "project": "园区东区",
                    "point": "入口-n02-task",
                    "schedule": "UTC 全天",
                    "alert_level": "low",
                    "desired_unknown_policy": "manual_review",
                },
            },
        )
        assert response.status_code == 200, response.text

    with monkeypatch.context() as isolated:
        isolated.setenv("JIMU_OPERATIONS_DB", str(tmp_path / "new-only.sqlite"))
        save_point(first)
        single = get()
        assert single["launch_passed_algorithms"] == single["online_algorithms"] == 1
        assert single["coverage"] == {"projects": 1, "points": 1}
    save_point(first)
    mixed = get()
    assert mixed["online_algorithms"] == 1 and mixed["launch_passed_algorithms"] == 0
    assert mixed["coverage"] == {"projects": 2, "points": 2}
    [scope, old] = selected(mixed)["scopes"]
    assert old["launch_status"] == "missing" and old["launch_metrics"] is None
    assert (
        scope["launch_status"] == "recorded" and scope["deployment_digest"] == first_dep
    )
    metrics = scope["launch_metrics"]
    assert metrics == {
        "rule_ref": run["rule_ref"],
        "dataset_ref": run["dataset_ref"],
        **{
            field: report[field]
            for field in (
                "status",
                "evidence_digest",
                "precision",
                "recall",
                "unknown_rate",
            )
        },
    }
    snapshot = first["launch_evaluation"]
    snapshot_digest = digest(LaunchGateSnapshot.model_validate(snapshot))
    assert first["trace"]["build"]["configuration"]["version"] == snapshot_digest[7:]

    # Rebinding the same installation after another passing run preserves its
    # first successful receipt. A different installation gets its own report.
    run["samples"].append(
        {"sample_id": "new", "expected": "false", "observed": "false"}
    )
    write_evidence()
    rebound = post("operations/bind", body)
    assert rebound["trace"]["binding"]["outcome"]["deployment_digest"] == first_dep
    assert rebound["launch_evaluation"] != snapshot
    assert selected(get())["scopes"][0] == scope
    monkeypatch.setenv("JIMU_REGISTRY_FACTORY", __name__ + ":alternate_installation")
    second = post("operations/bind", body)
    second_dep = second["trace"]["binding"]["outcome"]["deployment_digest"]
    assert second_dep != first_dep
    save_point(second)

    run["samples"] = [{**sample, "observed": "unknown"} for sample in run["samples"]]
    other = runs[0]
    other["samples"].append(
        {"sample_id": "extra", "expected": "false", "observed": "false"}
    )
    write_evidence()
    assert post("evaluations", selection)["report"]["status"] == "failed"
    assert (
        post(
            "evaluations",
            {
                "kind": "rule",
                "target_ref": other["rule_ref"],
                "dataset_ref": other["dataset_ref"],
            },
        )["report"]["status"]
        == "passed"
    )
    with TestClient(create_app()) as restarted:
        final = restarted.get("/api/v1/inspection/overview").json()
    scopes = {s["deployment_digest"]: s for s in selected(final)["scopes"]}
    assert scopes[first_dep] == scope
    assert scopes[second_dep]["launch_metrics"]["unknown_rate"] == 1 / 4
    assert (
        scopes[second_dep]["launch_metrics"]["evidence_digest"]
        != metrics["evidence_digest"]
    )
    assert selected(final)["current_gate"]["status"] == "failed"
    assert (
        final["coverage"] == mixed["coverage"]
        and final["launch_passed_algorithms"] == 0
    )
