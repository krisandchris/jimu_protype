"""Exercise managed scene registration, publication and exact Bundle readback."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from sqlite3 import IntegrityError, connect

import pytest
from fastapi.testclient import TestClient

from jimu.api.app import create_app
from jimu.contracts import AssetVersionRef
from jimu.control_plane import AssetLibrary
from jimu.control_plane.assets import RuleDefinition
from jimu.control_plane.scene_management import SceneRegistration
from tests.api import test_evaluation_reports
from tests.api.test_evaluation_reports import create_report, metric, post, read
from tests.host.deployment_fixture import INPUTS

registered = test_evaluation_reports.registered


@pytest.mark.parametrize(
    "device_id", [" ", "one two", "one\ntwo", "one,two", "one、two", ["one", "two"]]
)
def test_invalid_scene_device_leaves_no_draft(tmp_path, monkeypatch, device_id):
    database = tmp_path / "assets.sqlite"
    AssetLibrary(database)
    monkeypatch.setenv("JIMU_ASSET_DB", str(database))
    with TestClient(create_app()) as client:
        endpoint = "/api/v1/scenes/drafts"
        response = client.post(
            endpoint, json={"scenario_id": "site", "device_id": device_id}
        )
        assert response.status_code == 422
        assert client.get(endpoint).json() == []


def test_concurrent_registration_and_restart(tmp_path, monkeypatch):
    database = tmp_path / "assets.sqlite"
    AssetLibrary(database)
    with closing(connect(database)) as db, db:
        db.execute("DROP TABLE scene_management")
    monkeypatch.setenv("JIMU_ASSET_DB", str(database))

    def create(device):
        with TestClient(create_app()) as client:
            return client.post(
                "/api/v1/scenes/drafts",
                json={"scenario_id": " site ", "device_id": device},
            )

    with ThreadPoolExecutor(max_workers=2) as threads:
        results = list(threads.map(create, [" manual-A ", " manual-B "]))
    assert sorted(row.status_code for row in results) == [201, 409]
    winner = next(row.json() for row in results if row.status_code == 201)
    assert winner["scenario_id"] == "site"
    assert winner["device_id"] in {"manual-A", "manual-B"}
    with TestClient(create_app()) as restarted:
        assert restarted.get("/api/v1/scenes/drafts").json() == [winner]
        assert restarted.get("/api/v1/scenes").json() == []


def test_exact_association_atomic_publish_and_different_bundle_locks(
    registered, tmp_path, monkeypatch
):
    scene, database, base, _, selection = registered
    with TestClient(create_app(), raise_server_exceptions=False) as client:
        assert (
            post(client, "scenes/read", {"ref": base.model_dump()})[
                "device_association"
            ]
            is None
        )
        registration = post(
            client,
            "scenes/drafts",
            {"scenario_id": " area ", "device_id": " manual-area "},
            201,
        )
        candidate = post(
            client,
            "scenes/candidate",
            {
                "scenario_id": registration["scenario_id"],
                "version": registration["version"],
                "name": registration["scenario_id"],
                "base_ref": base.model_dump(),
                "categories": [row.model_dump() for row in scene.release.categories],
                "active_category_ids": scene.release.active_category_ids,
            },
        )
        body = {"snapshot_json": candidate["snapshot_json"]}
        gate = post(client, "scenes/gate", body)
        assert gate["evaluation_issues"][0]["code"] == "report_required"
        post(client, "scenes/publish", body, 409)
        legacy_report = create_report(client, selection, [metric()])
        body["evaluation_reports"] = [
            {"rule_ref": selection["target_ref"], "report_ref": legacy_report["ref"]}
        ]
        for template, code in [
            (None, "scene_template_required"),
            (
                base.model_dump() | {"content_hash": "sha256:" + "0" * 64},
                "scene_template_not_found",
            ),
        ]:
            payload = body | {"template_ref": template}
            gate = post(client, "scenes/gate", payload)
            assert not gate["ready"]
            assert gate["structural"]["issues"][0]["detail"] == code
            post(client, "scenes/publish", payload, 409)
        assert read(client, legacy_report["ref"]).json() == legacy_report
        body["template_ref"] = base.model_dump()
        assert (
            post(client, "scenes/gate", body)["evaluation_issues"][0]["code"]
            == "report_replay_source_required"
        )
        post(client, "scenes/publish", body, 409)

        rule = next(
            asset for asset in scene.assets if isinstance(asset, RuleDefinition)
        )
        question = rule.question_dependencies[0].question_ref.model_dump()
        source = tmp_path / "mask-replay.json"
        source.write_text(
            json.dumps(
                [
                    {
                        "dataset_id": "mask-managed-test",
                        "version": "1",
                        "name": "mask replay",
                        "source": "controlled test observations",
                        "scope": "one person, one target",
                        "rule_ref": rule.asset_ref.model_dump(),
                        "subject_ref": rule.applicable_subject_refs[0].model_dump(),
                        "target_kind": "OBJECT",
                        "samples": [
                            {
                                "sample_id": "mask-positive",
                                "image_execution_id": "one-image",
                                "target_instance_id": "subject-1",
                                "expected": "true",
                                "observation_source": "controlled observed facts",
                                "label_source": "controlled true label",
                                "answers": [
                                    {
                                        "question_ref": question,
                                        "field_key": key,
                                        "value": True,
                                    }
                                    for key in ("face_assessable", "mask_absent")
                                ],
                            }
                        ],
                    }
                ]
            )
        )
        monkeypatch.setenv("JIMU_RULE_REPLAY_DATASETS", str(source))
        [option] = client.get("/api/v1/evaluations/rule-replays").json()
        report = post(
            client,
            "evaluations/rule-replays",
            {"selection": option["selection"], "metrics": [metric()]},
            201,
        )
        body["evaluation_reports"][0]["report_ref"] = report["ref"]
        assert post(client, "scenes/gate", body)["ready"]
        with closing(connect(database)) as db, db:
            (archive,) = db.execute(
                "SELECT snapshot FROM releases WHERE digest=?", (base.content_hash,)
            ).fetchone()
            db.execute(
                "UPDATE releases SET snapshot=? WHERE digest=?",
                (b"{}", base.content_hash),
            )
        denied = post(client, "scenes/gate", body)
        assert denied["structural"]["issues"][0]["detail"] == "scene_template_invalid"
        post(client, "scenes/publish", body, 409)
        with closing(connect(database)) as db, db:
            db.execute(
                "UPDATE releases SET snapshot=? WHERE digest=?",
                (archive, base.content_hash),
            )
            db.execute(
                "CREATE TRIGGER fault BEFORE UPDATE ON scene_management "
                "BEGIN SELECT RAISE(ABORT, 'controlled write failure'); END"
            )
        assert client.post("/api/v1/scenes/publish", json=body).status_code == 500
        with closing(connect(database)) as db, db:
            assert db.execute("SELECT id FROM releases").fetchall() == [
                (base.asset_id,)
            ]
            assert db.execute(
                "SELECT count(*) FROM release_evaluation_locks"
            ).fetchone() == (0,)
            assert db.execute(
                "SELECT release_digest FROM scene_management"
            ).fetchall() == [(None,)]
            db.execute("DROP TRIGGER fault")
        assert client.get("/api/v1/scenes/drafts").json() == [registration]
        published = post(client, "scenes/publish", body)
        ref = published["ref"]
        assert published["device_association"] == {
            "release_ref": ref,
            "device_id": "manual-area",
        }
        assert published["template_ref"] == base.model_dump()
        assert "device_id" not in published["snapshot"]["release"]
        assert client.get("/api/v1/scenes/drafts").json() == []
        assert post(client, "scenes/publish", body) == published

    library = AssetLibrary(database, initialize=False)
    distant = AssetVersionRef.model_validate(ref | {"version": "2"})
    assert library.scene_device(distant) is None
    assert (
        library.scene_device(
            distant.model_copy(
                update={"version": ref["version"], "content_hash": base.content_hash}
            )
        )
        is None
    )
    monkeypatch.delenv("JIMU_SCENE_ENGINEERING", raising=False)
    with TestClient(create_app()) as restarted:
        assert post(restarted, "scenes/read", {"ref": ref}) == published
        denied = post(restarted, "scenes/compile", {"ref": ref}, 503)
        assert denied["detail"] == "scene_engineering_unavailable"
        config = tmp_path / "engineering.json"
        config.write_text(
            json.dumps(
                {
                    key: value
                    for key, value in json.loads(
                        (INPUTS / "mask.engineering.json").read_text()
                    ).items()
                    if key
                    in {"compiler_version", "engineering_manifest", "graph_settings"}
                }
            )
        )
        monkeypatch.setenv("JIMU_SCENE_ENGINEERING", str(config))
        graph = post(restarted, "scenes/compile", {"ref": ref})["bundle"]
        wire = json.loads(config.read_text())
        config.write_text(
            json.dumps(
                wire
                | {
                    "compiler_version": "M2.2/1",
                    "graph_settings": None,
                }
            )
        )
        legacy = post(restarted, "scenes/compile", {"ref": ref})["bundle"]
        assert graph["bundle_hash"] != legacy["bundle_hash"]
        for bundle in (graph, legacy):
            preview = post(
                restarted,
                "scenes/compiled-preview",
                {"release_ref": ref, "bundle_digest": bundle["bundle_hash"]},
            )
            assert preview["release_ref"] == ref
            assert preview["bundle"] == bundle
            assert preview["observation"]["bundle_hash"] == bundle["bundle_hash"]
        post(
            restarted,
            "scenes/compiled-preview",
            {"release_ref": base.model_dump(), "bundle_digest": graph["bundle_hash"]},
            404,
        )


def test_failed_device_registration_rolls_back(tmp_path):
    database = tmp_path / "assets.sqlite"
    library = AssetLibrary(database)
    with closing(connect(database)) as db, db:
        db.execute(
            "CREATE TRIGGER fault AFTER INSERT ON scene_management "
            "BEGIN SELECT RAISE(ABORT, 'controlled registration failure'); END"
        )
    with pytest.raises(IntegrityError, match="controlled registration failure"):
        library.register_scene(
            SceneRegistration(scenario_id="draft", device_id="manual")
        )
    assert library.managed_scene_drafts() == []
