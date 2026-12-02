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
    _, database, template, labels, legacy_selection = registered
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

        # The analysis endpoint can keep evaluating a supplied pair, but this
        # arbitrary data digest and its labels have no persisted execution source.
        claimed_dataset = legacy_selection["dataset_ref"] | {
            "content_hash": "sha256:" + "1" * 64
        }
        claimed_selection = legacy_selection | {
            "target_ref": check["rule_ref"],
            "dataset_ref": claimed_dataset,
        }
        labels["runs"].append(
            labels["runs"][0]
            | {
                "rule_ref": check["rule_ref"],
                "dataset_ref": claimed_dataset,
            }
        )
        path = database.parent / "self-reported.json"
        path.write_text(json.dumps(labels))
        monkeypatch.setenv("JIMU_OFFLINE_EVIDENCE", str(path))
        claimed = create_report(client, claimed_selection, [metric()])
        assert read(client, claimed["ref"]).json() == claimed
        post(client, "evaluations/rule-replay-source", claimed["ref"], 404)
        unbacked = good | {
            "evaluation_reports": [
                {"rule_ref": check["rule_ref"], "report_ref": claimed["ref"]},
            ]
        }
        assert (
            post(client, "scenes/gate", unbacked)["evaluation_issues"][0]["code"]
            == "report_replay_source_required"
        )
        post(client, "scenes/publish", unbacked, 409)

        with closing(connect(database)) as db, db:
            (original,) = db.execute(
                "SELECT body FROM evaluation_replay_sources WHERE report_id=?",
                (report["ref"]["asset_id"],),
            ).fetchone()
            db.execute(
                "UPDATE evaluation_replay_sources SET body=? WHERE report_id=?",
                (b"{}", report["ref"]["asset_id"]),
            )
        assert (
            post(client, "scenes/gate", good)["evaluation_issues"][0]["code"]
            == "report_replay_source_invalid"
        )
        post(client, "evaluations/rule-replay-source", report["ref"], 409)
        post(client, "scenes/publish", good, 409)
        with closing(connect(database)) as db, db:
            assert db.execute("SELECT id FROM releases").fetchall() == [
                (template.asset_id,)
            ]
            assert db.execute(
                "SELECT release_digest FROM scene_management"
            ).fetchall() == [(None,)]
            assert db.execute(
                "SELECT count(*) FROM release_evaluation_locks"
            ).fetchone() == (0,)
            db.execute(
                "UPDATE evaluation_replay_sources SET body=? WHERE report_id=?",
                (original, report["ref"]["asset_id"]),
            )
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


def test_replay_admission_requires_every_exact_subject_and_target_pair(
    registered, monkeypatch
):
    _, database, template, _, _ = registered
    library = AssetLibrary(database, initialize=False)
    subjects, questions = plan(Catalog.model_validate_json(CATALOG.read_bytes()), [])
    apply_plan(library, [*subjects.values(), *questions.values()], "scope-guard-test")
    rule = json.loads((CATALOG.parent / "garbage-overflow.rule.json").read_text())
    [dataset] = json.loads(
        (CATALOG.parent / "garbage-overflow.replay.json").read_text()
    )
    first = dataset["subject_ref"]
    second = subjects["manhole"].asset.asset_ref.model_dump()
    kinds = ("OBJECT", "OBJECT_GROUP")
    rule.update(
        rule_id="scope-guard",
        category_id="scope-guard",
        applicable_subject_refs=[first, second],
        target_kinds=list(kinds),
    )
    for dependency in rule["question_dependencies"]:
        dependency["target_scope"] = "BOTH"
    source = database.parent / "scope-datasets.json"
    monkeypatch.setenv("JIMU_RULE_REPLAY_DATASETS", str(source))

    with TestClient(create_app()) as client:
        draft = {"source_ref": None, "rule": rule}
        check = post(client, "rules/drafts/check", draft)
        assert not check["errors"]
        ref = check["rule_ref"]
        post(client, "rules/drafts/save", {"draft": draft, "checked_ref": ref})
        proposed = post(client, "rules/release-plan", {"ref": ref})
        post(
            client,
            "rules/release",
            {
                "ref": ref,
                "confirmed_promotions": [
                    {key: step[key] for key in ("kind", "ref")} for step in proposed
                ],
            },
        )
        _, positive, negative, *_ = dataset["samples"]

        def sample_for(subject, kind, sample, index):
            return sample | {
                "subject_ref": subject,
                "target_kind": kind,
                "sample_id": f"target-{index}",
                "target_instance_id": f"target-{index}",
            }

        definition = {
            key: value
            for key, value in dataset.items()
            if key not in ("rule_ref", "subject_ref", "target_kind", "samples")
        }
        definition["rule_ref"] = ref
        single_source = dataset | {
            "dataset_id": "single",
            "rule_ref": ref,
            "samples": [positive, negative],
        }
        diagonal = [(first, kinds[0]), (second, kinds[1])]
        full = [(subject, kind) for subject in (first, second) for kind in kinds]
        controlled = [single_source]
        for dataset_id, pairs in (("diagonal", diagonal), ("full", full)):
            controlled.append(
                definition
                | {
                    "dataset_id": dataset_id,
                    "samples": [
                        sample_for(subject, kind, s, 2 * index + offset)
                        for index, (subject, kind) in enumerate(pairs)
                        for offset, s in enumerate((positive, negative))
                    ],
                }
            )
        source.write_text(json.dumps(controlled))
        report_options = client.get("/api/v1/evaluations/rule-replays").json()
        reports = {
            option["dataset"]["ref"]["asset_id"]: post(
                client,
                "evaluations/rule-replays",
                {
                    "selection": option["selection"],
                    "metrics": [metric()],
                },
                201,
            )
            for option in report_options
        }
        assert {row["snapshot"]["gate_status"] for row in reports.values()} == {
            "passed"
        }
        scene = "scope-guard"
        post(
            client,
            "scenes/drafts",
            {"scenario_id": scene, "device_id": "scope-device"},
            201,
        )
        candidate = post(
            client,
            "scenes/candidate",
            {
                "scenario_id": scene,
                "version": "1",
                "name": scene,
                "base_ref": template.model_dump(),
                "categories": [{"category_id": rule["category_id"], "rule_ref": ref}],
                "active_category_ids": [rule["category_id"]],
            },
        )

        def request(report_id):
            return {
                "template_ref": candidate["template_ref"],
                "snapshot_json": candidate["snapshot_json"],
                "evaluation_reports": [
                    {"rule_ref": ref, "report_ref": reports[report_id]["ref"]}
                ],
            }

        for report_id in ("single", "diagonal"):
            body = request(report_id)
            denied = post(client, "scenes/gate", body)
            assert denied["evaluation_issues"][0]["code"] == "report_scope_incomplete"
            assert post(client, "scenes/publish", body, 409)["detail"]["gate"] == denied
        with closing(connect(database)) as db:
            assert db.execute("SELECT id FROM releases").fetchall() == [
                (template.asset_id,)
            ]
            assert db.execute(
                "SELECT release_digest FROM scene_management"
            ).fetchall() == [(None,)]
            assert db.execute(
                "SELECT count(*) FROM release_evaluation_locks"
            ).fetchone() == (0,)

        body = request("full")
        assert post(client, "scenes/gate", body)["ready"]
        published = post(client, "scenes/publish", body)
        assert published["evaluation_lock"]["selections"] == body["evaluation_reports"]
        assert post(client, "scenes/publish", body) == published
