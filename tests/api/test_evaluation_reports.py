"""Exact Stage C report storage, legacy scoring and publication projection."""

import json
from sqlite3 import connect

import pytest
from fastapi.testclient import TestClient

from examples.m3_2_mask.scene import mask_release
from jimu.api.app import create_app
from jimu.control_plane import AssetLibrary
from tests.api.test_workbench import evidence
from tests.host.deployment_fixture import INPUTS


@pytest.fixture
def registered(tmp_path, monkeypatch):
    scene = mask_release()[0]
    database = tmp_path / "assets.sqlite"
    monkeypatch.setenv("JIMU_ASSET_DB", str(database))
    library = AssetLibrary(database)
    library.import_json(json.dumps([asset.model_dump() for asset in scene.assets]))
    base = library.publish_json(scene.release.model_dump_json())
    labels = evidence(scene, tmp_path, monkeypatch)
    run = labels["runs"][0]
    selection = {
        "kind": "rule",
        "target_ref": run["rule_ref"],
        "dataset_ref": run["dataset_ref"],
    }
    return scene, database, base, labels, selection


def create_report(client, selection, metrics, status=201):
    response = client.post(
        "/api/v1/evaluation-reports", json={"selection": selection, "metrics": metrics}
    )
    assert response.status_code == status, response.text
    return response.json()


def metric(name="precision", threshold=1, enabled=True, operator="gte"):
    return {
        "metric": name,
        "operator": operator,
        "threshold": threshold,
        "enabled": enabled,
    }


def post(client, path, body, status=200):
    response = client.post("/api/v1/" + path, json=body)
    assert response.status_code == status, response.text
    return response.json()


def read(client, ref):
    return client.get(
        "/api/v1/evaluation-reports/" + ref["asset_id"],
        params={key: ref[key] for key in ("version", "content_hash")},
    )


def test_metrics_and_exact_evidence_provenance(registered, tmp_path, monkeypatch):
    scene, database, _, labels, selection = registered
    source = tmp_path / "evaluation.json"
    [run] = labels["runs"]
    run["samples"] = [
        {"sample_id": "false-negative", "expected": "true", "observed": "false"},
        {"sample_id": "false-positive", "expected": "false", "observed": "true"},
        {"sample_id": "unlabelled", "expected": "unknown", "observed": "true"},
    ]
    source.write_text(json.dumps(labels))
    data = tmp_path / "datasets.json"
    descriptions = [
        {
            "ref": selection["dataset_ref"] | {"version": version},
            "name": "Mask sample set",
            "source": "review export",
            "scope": "mask",
        }
        for version in (selection["dataset_ref"]["version"], "catalog-only")
    ]
    data.write_text(json.dumps(descriptions))
    monkeypatch.setenv("JIMU_EVALUATION_DATASETS", str(data))

    with TestClient(create_app()) as client:
        result = client.get("/api/v1/evaluation-datasets").json()
        used = next(item for item in result if item["usages"])
        assert used["catalog_source"] == "datasets.json"
        assert used["dataset"]["source"] == "review export"
        assert used["usages"][0]["evidence_source"] == "evaluation.json"
        assert used["usages"][0]["sample_count"] == 3
        assert next(item for item in result if item != used)["usages"] == []
        for metrics in (
            [],
            [metric(enabled=False)],
            [metric(), metric(enabled=False)],
            [metric("iou")],
            [metric(threshold="0")],
        ):
            rejection = create_report(client, selection, metrics, 422)["detail"]
            assert rejection[0]["loc"][:2] == ["body", "metrics"]
        with connect(database) as db:
            assert db.execute("SELECT count(*) FROM evaluation_reports").fetchone() == (
                0,
            )
        create_report(
            client,
            selection | {"dataset_ref": descriptions[1]["ref"]},
            [metric()],
            404,
        )
        create_report(
            client,
            selection
            | {"target_ref": selection["target_ref"] | {"content_hash": "bad"}},
            [metric()],
            404,
        )
        zero = create_report(client, selection, [metric(threshold=0, operator="lte")])
        assert zero["snapshot"]["metrics"] == [
            metric(threshold=0, operator="lte")
            | {"measured": 0, "conclusion": "passed"}
        ]
        assert zero["snapshot"]["report"]["status"] == "failed"
        assert zero["snapshot"]["gate_status"] == "passed"
        assert (
            sum(cell["count"] for cell in zero["snapshot"]["report"]["confusion"]) == 3
        )
        assert read(client, zero["ref"] | {"version": "future"}).status_code == 409
        unknown = run["samples"][0] | {"observed": "unknown"}
        run["samples"] = [unknown]
        source.write_text(json.dumps(labels))
        second = create_report(
            client,
            selection,
            [metric(threshold=0), metric("recall", enabled=False, threshold=0.4)],
        )
        [precision, recall] = second["snapshot"]["metrics"]
        assert (
            precision["measured"] is None and precision["conclusion"] == "uncomputable"
        )
        assert recall["measured"] == 0 and recall["conclusion"] == "disabled"
        assert second["snapshot"]["gate_status"] == "failed"
        assert second["ref"] != zero["ref"]

        assets = [asset for asset in scene.assets if asset.asset_type == "question"]
        boolean = next(
            (asset.asset_ref, field.field_key)
            for asset in assets
            for field in asset.output_fields
            if field.data_type.kind == "boolean"
        )
        qref, field = boolean
        block = {
            "question_ref": qref.model_dump(),
            "field_key": field,
            "dataset_ref": selection["dataset_ref"],
            "minimum_precision": 0,
            "minimum_recall": 0,
            "samples": run["samples"],
        }
        blocks = tmp_path / "blocks.json"
        monkeypatch.setenv("JIMU_BLOCK_EVIDENCE", str(blocks))
        blocks.write_text(json.dumps([block]))
        question = selection | {
            "kind": "question",
            "target_ref": block["question_ref"],
            "field_key": field,
        }
        assert (
            create_report(client, question, [metric("recall", 0)])["snapshot"][
                "gate_status"
            ]
            == "passed"
        )
        create_report(client, question | {"field_key": "unknown"}, [metric()], 404)
        for invalid_blocks in ([block, block], [block | {"field_key": "unknown"}]):
            blocks.write_text(json.dumps(invalid_blocks))
            assert (
                client.get(
                    "/api/v1/evaluation-inputs", params={"kind": "question"}
                ).status_code
                == 503
            )

    source.unlink()
    with TestClient(create_app()) as restarted:
        assert read(restarted, zero["ref"]).json() == zero
        assert read(restarted, second["ref"]).json() == second


def test_release_and_install_keep_selected_report(registered, tmp_path, monkeypatch):
    scene, _, base, _, selection = registered
    engineering = tmp_path / "engineering.json"
    engineering.write_text(
        json.dumps(
            {
                key: value
                for key, value in json.loads(
                    (INPUTS / "mask.engineering.json").read_text()
                ).items()
                if key in {"compiler_version", "engineering_manifest", "graph_settings"}
            }
        )
    )
    for key, value in {
        "JIMU_SCENE_ENGINEERING": engineering,
        "JIMU_DEPLOYMENT_DB": tmp_path / "ledger.db",
        "JIMU_POLICY_DB": tmp_path / "policy.db",
        "JIMU_REGISTRY_FACTORY": "tests.host.deployment_fixture:installed",
    }.items():
        monkeypatch.setenv(key, str(value))

    with TestClient(create_app()) as client:
        older = create_report(client, selection, [metric(threshold=0.5)])
        newer = create_report(client, selection, [metric("recall", 0.9)])
        blocked = create_report(
            client, selection, [metric(threshold=0, operator="lte")]
        )
        candidate = post(
            client,
            "scenes/candidate",
            {
                "scenario_id": "stage_c",
                "version": "1",
                "name": "阶段 C",
                "base_ref": base.model_dump(),
                "categories": [item.model_dump() for item in scene.release.categories],
                "active_category_ids": scene.release.active_category_ids,
            },
        )
        source = {"snapshot_json": candidate["snapshot_json"]}
        rule_ref = selection["target_ref"]
        pin = {"rule_ref": rule_ref, "report_ref": older["ref"]}
        next_pin = pin | {"report_ref": newer["ref"]}
        for choice, code in (
            ({}, "report_required"),
            ({"evaluation_reports": []}, "report_required"),
            ({"evaluation_reports": [pin, next_pin]}, "duplicate_rule_selection"),
            (
                {
                    "evaluation_reports": [
                        pin
                        | {
                            "report_ref": older["ref"]
                            | {"content_hash": "sha256:invalid"}
                        }
                    ]
                },
                "report_identity_mismatch",
            ),
            (
                {"evaluation_reports": [pin | {"report_ref": blocked["ref"]}]},
                "report_gate_failed",
            ),
        ):
            request = source | choice
            gate = post(client, "scenes/gate", request)
            assert not gate["ready"]
            assert gate["evaluation_issues"][0]["code"] == code
            assert gate["evaluation_issues"][0]["rule_ref"] == rule_ref
            failed = post(client, "scenes/publish", request, 409)
            assert failed["detail"]["kind"] == "gate_rejected"

        published = post(
            client, "scenes/publish", source | {"evaluation_reports": [pin]}
        )
        assert published["evaluation_lock"]["selections"] == [pin]
        rejected = post(
            client, "scenes/publish", source | {"evaluation_reports": [next_pin]}, 409
        )
        assert rejected["detail"]["code"] == "release_evaluation_conflict"
        rejected = post(
            client,
            "scenes/publish",
            {
                "snapshot_json": scene.model_dump_json(),
                "evaluation_reports": [pin],
            },
            409,
        )
        assert rejected["detail"]["code"] == "release_evaluation_conflict"
        assert (
            post(client, "scenes/read", {"ref": base.model_dump()})["evaluation_lock"]
            is None
        )

    (tmp_path / "evaluation.json").write_text("inaccessible current source")
    with TestClient(create_app()) as restarted:
        reread = post(restarted, "scenes/read", {"ref": published["ref"]})
        assert reread["evaluation_lock"] == published["evaluation_lock"]
        assert read(restarted, older["ref"]).json() == older
        assert read(restarted, newer["ref"]).json() == newer
        bundle = post(restarted, "scenes/compile", {"ref": published["ref"]})["bundle"]
        receipt = post(
            restarted,
            "operations/bind",
            {
                "release_ref": published["ref"],
                "bundle_digest": bundle["bundle_hash"],
                "approval": {
                    "expected_bundle_digest": bundle["bundle_hash"],
                    "policy_lock": bundle["policy_lock"],
                },
                "unknown_policy": "manual_review",
            },
        )
        assert receipt["launch_evaluation"]["evaluation_reports"] == [pin]
    with TestClient(create_app()) as restarted:
        [attempt] = restarted.get("/api/v1/operations").json()["attempts"]
        assert attempt["launch_evaluation"] == receipt["launch_evaluation"]
