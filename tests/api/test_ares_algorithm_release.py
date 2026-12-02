"""Exercise the first ARES rule, exact promotions, replay and scene admission."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from sqlite3 import connect

from fastapi.testclient import TestClient

from examples.ares_v4_2_20.initialize import CATALOG, Catalog, apply_plan, plan
from jimu.api.app import create_app
from jimu.control_plane import AssetLibrary
from tests.api import test_evaluation_reports
from tests.api.test_evaluation_reports import create_report, metric, post, read

registered = test_evaluation_reports.registered


def test_ares_rule_release_replay_and_registered_scene(registered, monkeypatch):
    _, database, template, _, legacy_selection = registered
    library = AssetLibrary(database, initialize=False)
    subjects, questions = plan(Catalog.model_validate_json(CATALOG.read_bytes()), [])
    apply_plan(library, [*subjects.values(), *questions.values()], "ares-rule-test")
    folder = CATALOG.parent
    replay_path = folder / "garbage-overflow.replay.json"
    [dataset] = json.loads(replay_path.read_text())
    rule = json.loads((folder / "garbage-overflow.rule.json").read_text())
    monkeypatch.setenv("JIMU_RULE_REPLAY_DATASETS", str(replay_path))

    with TestClient(create_app(), raise_server_exceptions=False) as client:
        draft = {"source_ref": None, "rule": rule}
        check = post(client, "rules/drafts/check", draft)
        assert not check["errors"]
        assert check["rule_ref"] == dataset["rule_ref"]
        for sample in dataset["samples"]:
            trial = post(
                client,
                "rules/observation-trials",
                {
                    "draft": draft,
                    "sample": {
                        key: sample[key]
                        for key in (
                            "image_execution_id",
                            "target_instance_id",
                            "answers",
                        )
                    },
                },
            )
            assert trial["trace"]["nodes"][-1]["truth"]["value"] == sample["expected"]
        post(
            client,
            "rules/drafts/save",
            {"draft": draft, "checked_ref": check["rule_ref"]},
        )
        assert client.get("/api/v1/evaluations/rule-replays").json() == []
        identity = {"ref": check["rule_ref"]}
        proposed = post(client, "rules/release-plan", identity)
        assert len(proposed) == 4
        locks = [{key: item[key] for key in ("kind", "ref")} for item in proposed]
        post(
            client, "rules/release", identity | {"confirmed_promotions": locks[1:]}, 409
        )

        with closing(connect(database)) as db, db:
            db.execute(
                "CREATE TRIGGER stop_rule BEFORE UPDATE ON assets "
                "WHEN new.kind='rule' BEGIN SELECT RAISE(ABORT, 'test'); END"
            )
        sign = identity | {"confirmed_promotions": locks}
        assert client.post("/api/v1/rules/release", json=sign).status_code == 500
        assert post(client, "rules/release-plan", identity) == proposed
        with closing(connect(database)) as db, db:
            db.execute("DROP TRIGGER stop_rule")

        def sign_exact(_: int):
            with TestClient(create_app()) as worker:
                return post(worker, "rules/release", sign)

        with ThreadPoolExecutor(max_workers=2) as threads:
            signed, replayed = threads.map(sign_exact, range(2))
        assert signed == replayed
        assert signed["lifecycle_status"] == "published"
        assert signed["content_hash"] == rule["content_hash"]

        [option] = client.get("/api/v1/evaluations/rule-replays").json()
        replay = {"selection": option["selection"], "metrics": [metric()]}
        post(client, "evaluations/rule-replays", replay | {"metrics": []}, 422)
        report = post(client, "evaluations/rule-replays", replay, 201)
        assert post(client, "evaluations/rule-replays", replay, 201) == report
        assert report["snapshot"]["metrics"][0]["measured"] == 1
        assert report["snapshot"]["report"]["unknown_rate"] == 3 / 8
        assert report["snapshot"]["gate_status"] == "passed"
        assert post(client, "evaluations/rule-replay-source", report["ref"]) == dataset

        category = rule["category_id"]
        key = "ares-isolated"
        candidate_request = {
            "scenario_id": key,
            "version": "1",
            "name": "隔离垃圾满溢",
            "base_ref": template.model_dump(),
            "categories": [{"category_id": category, "rule_ref": check["rule_ref"]}],
            "active_category_ids": [category],
        }
        candidate = post(client, "scenes/candidate", candidate_request)
        good = {
            "snapshot_json": candidate["snapshot_json"],
            "template_ref": candidate["template_ref"],
            "evaluation_reports": [
                {"rule_ref": check["rule_ref"], "report_ref": report["ref"]},
            ],
        }
        assert "scene_device_registration_required" in str(
            post(client, "scenes/gate", good)
        )
        post(
            client,
            "scenes/drafts",
            {"scenario_id": key, "device_id": "isolated-device"},
            201,
        )
        post(client, "scenes/publish", good | {"evaluation_reports": []}, 409)
        legacy_report = create_report(client, legacy_selection, [metric()])
        wrong = [{"rule_ref": check["rule_ref"], "report_ref": legacy_report["ref"]}]
        denied = post(client, "scenes/gate", good | {"evaluation_reports": wrong})
        assert denied["evaluation_issues"][0]["code"] == "report_identity_mismatch"
        assert post(client, "scenes/gate", good)["ready"]
        scene = post(client, "scenes/publish", good)
        assert scene["device_association"]["device_id"] == "isolated-device"
        assert scene["evaluation_lock"]["selections"] == good["evaluation_reports"]
        assert scene["template_ref"] == template.model_dump()

    monkeypatch.delenv("JIMU_RULE_REPLAY_DATASETS")
    with TestClient(create_app()) as restarted:
        assert read(restarted, report["ref"]).json() == report
        assert (
            post(restarted, "evaluations/rule-replay-source", report["ref"]) == dataset
        )
        assert post(restarted, "scenes/read", {"ref": scene["ref"]}) == scene
        assert post(restarted, "scenes/publish", good) == scene
