"""Exact Stage C report storage, legacy scoring and publication projection."""

import json
import subprocess
import sys
from contextlib import closing
from sqlite3 import connect

import pytest
from fastapi.testclient import TestClient

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from jimu.api.app import create_app
from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane import AssetLibrary
from tests.api.test_workbench import evidence
from tests.host.deployment_fixture import INPUTS, installed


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
        result = client.get("/api/v1/evaluation-datasets").json()["datasets"]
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
        for missing_kind, source_key, available_kind in (
            ("rule", "JIMU_OFFLINE_EVIDENCE", "question"),
            ("question", "JIMU_BLOCK_EVIDENCE", "rule"),
        ):
            with monkeypatch.context() as isolated:
                isolated.setenv(source_key, str(tmp_path / "detached.json"))
                directory = client.get("/api/v1/evaluation-datasets").json()
                status = {
                    entry["kind"]: entry["status"] for entry in directory["sources"]
                }
                assert status == {
                    "catalog": "available",
                    missing_kind: "unavailable",
                    available_kind: "available",
                }
                assert {
                    usage["selection"]["kind"]
                    for item in directory["datasets"]
                    for usage in item["usages"]
                } == {available_kind}
                assert (
                    client.get(
                        "/api/v1/evaluation-inputs", params={"kind": missing_kind}
                    ).status_code
                    == 503
                )
                assert client.get(
                    "/api/v1/evaluation-inputs", params={"kind": available_kind}
                ).json()
                assert (
                    client.get(
                        "/api/v1/evaluations", params={"kind": available_kind}
                    ).status_code
                    == 200
                )
                assert read(client, zero["ref"]).json() == zero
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
    scene, database, base, _, selection = registered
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
        older = create_report(
            client,
            selection,
            [
                metric(threshold=0.5),
                metric("recall", 1),
                metric("unknown_rate", 1.0, operator="lte"),
            ],
        )
        original = older["snapshot"]
        assert [type(row["threshold"]) for row in original["metrics"]] == [
            float,
            int,
            float,
        ]
        assert type(original["report"]["precision"]) is float
        assert type(original["report"]["minimum_precision"]) is int
        assert type(original["original_run"]["minimum_precision"]) is int
        with closing(connect(database)) as db:
            (stored,) = db.execute(
                "SELECT snapshot FROM evaluation_reports WHERE id=?",
                (older["ref"]["asset_id"],),
            ).fetchone()
        assert canonical_bytes(original) == stored
        assert canonical_bytes(read(client, older["ref"]).json()) == canonical_bytes(
            older
        )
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
        install = {
            "release_ref": published["ref"],
            "bundle_digest": bundle["bundle_hash"],
            "approval": {
                "expected_bundle_digest": bundle["bundle_hash"],
                "policy_lock": bundle["policy_lock"],
            },
            "unknown_policy": "manual_review",
        }
        receipt = post(restarted, "operations/bind", install)
        assert receipt["launch_evaluation"]["evaluation_reports"] == [pin]
        paths = [tmp_path / "ledger.db", tmp_path / "policy.db"]
        before = [database_state(path) for path in paths]
        original = engineering.read_text()
        modified = json.loads(original)
        modified["graph_settings"]["execution_config"]["timeout_ms"] += 1
        engineering.write_text(json.dumps(modified))
        mismatch = post(restarted, "operations/bind", install, 409)
        assert mismatch["detail"] == "engineering_changed_recompile_selected_release"
        assert [database_state(path) for path in paths] == before
        engineering.write_text(original)
        assert post(restarted, "operations/bind", install) == receipt
        assert [database_state(path) for path in paths] == before
    with TestClient(create_app()) as restarted:
        [attempt] = restarted.get("/api/v1/operations").json()["attempts"]
        assert attempt["launch_evaluation"] == receipt["launch_evaluation"]
        trace = receipt["trace"]
        build = trace["build"]["build_digest"]
        approval_file = tmp_path / "approved.json"
        approval_file.write_bytes(canonical_bytes(install["approval"]))
        bind_args = (
            build,
            approval_file,
            "--registry",
            "tests.host.deployment_fixture:installed",
        )
        proof = host(paths[0], "check-admission", build)
        assert proof.returncode == 0, proof.stderr
        assert (
            json.loads(proof.stdout)["release"]["lock"] == published["evaluation_lock"]
        )
        assert json.loads(host(paths[0], "bind", *bind_args).stdout) == trace["binding"]

        old = tmp_path / "old-host.sqlite"
        old.write_bytes(paths[0].read_bytes())
        with closing(connect(old)) as db, db:
            db.execute("DROP TABLE build_evaluation_admissions")
        before_old = database_state(old)
        readable = host(old, "get-attempt", trace["binding"]["attempt_digest"])
        assert json.loads(readable.stdout) == trace
        unproven = host(old, "bind", *bind_args, "--library", database)
        assert unproven.returncode == 1
        assert json.loads(unproven.stderr)["code"] == "build_admission_unproven"
        replay = host(
            old,
            "bind",
            *bind_args,
            "--library",
            database,
            "--evaluation-store",
            paths[1],
        )
        assert replay.returncode == 0, replay.stderr
        assert json.loads(replay.stdout) == trace["binding"]
        assert database_state(old) == before_old

        report_ref = older["ref"]
        report_id = report_ref["asset_id"]
        changed = older["snapshot"] | {"evidence_source": "different-source.json"}
        code = "evaluation_report_corrupt"
        for body in (
            b"not JSON",
            b'{"report_id":"incomplete"}',
            canonical_bytes(changed),
        ):
            with closing(connect(database)) as db, db:
                db.execute(
                    "UPDATE evaluation_reports SET snapshot=? WHERE id=?",
                    (body, report_id),
                )
            frozen = [database_state(path) for path in [database, *paths]]
            listing = restarted.get(
                "/api/v1/evaluation-reports", params={"kind": "rule"}
            )
            assert listing.status_code == 200
            assert {
                "ref": report_ref,
                "status": "corrupt",
                "code": code,
            } in listing.json()
            assert (
                newer in listing.json()
                and read(restarted, newer["ref"]).json() == newer
            )
            bad = read(restarted, report_ref)
            assert bad.status_code == 409
            assert bad.json()["detail"] == {"code": code, "report_ref": report_ref}
            wrong = read(restarted, report_ref | {"version": "unknown"})
            assert wrong.status_code == 409
            assert wrong.json()["detail"] == "evaluation_report_identity_mismatch"
            assert (
                read(restarted, report_ref | {"asset_id": "unregistered"}).status_code
                == 404
            )
            for route in ("scenes/gate", "releases/gate"):
                gate = post(restarted, route, source)
                assert not gate["ready"]
                assert gate["evaluation_issues"] == [
                    {
                        "code": code,
                        "rule_ref": pin["rule_ref"],
                        "report_ref": report_ref,
                    }
                ]
            denied = post(restarted, "scenes/publish", source, 409)["detail"]
            assert denied["gate"]["evaluation_issues"][0]["code"] == code
            assert (
                post(restarted, "scenes/compile", {"ref": published["ref"]}, 409)[
                    "detail"
                ]["evaluation_issues"][0]["code"]
                == code
            )
            rejected = post(restarted, "operations/bind", install, 409)["detail"]
            assert rejected["evaluation_issues"][0]["report_ref"] == report_ref
            assert not rejected["ready"]
            assert [database_state(path) for path in [database, *paths]] == frozen
        with closing(connect(database)) as db, db:
            db.execute(
                "UPDATE evaluation_reports SET snapshot=? WHERE id=?",
                (canonical_bytes(older["snapshot"]), report_id),
            )
        assert read(restarted, report_ref).json() == older
        assert (
            post(restarted, "scenes/read", {"ref": published["ref"]})["evaluation_lock"]
            == published["evaluation_lock"]
        )
        assert post(restarted, "operations/bind", install) == receipt
        assert [database_state(path) for path in paths] == before

        corrupted = published["evaluation_lock"] | {
            "selection_digest": "sha256:" + "0" * 64
        }
        with closing(connect(database)) as db, db:
            db.execute(
                "UPDATE release_evaluation_locks SET body=? WHERE release_digest=?",
                (canonical_bytes(corrupted), published["ref"]["content_hash"]),
            )
        pristine = [database_state(path) for path in paths]
        for route in ("scenes/gate", "releases/gate"):
            gate = post(restarted, route, source)
            assert (
                gate["evaluation_issues"][0]["code"]
                == "release_evaluation_lock_corrupt"
            )
        for route in ("scenes/read", "scenes/compile"):
            issue = post(restarted, route, {"ref": published["ref"]}, 409)["detail"]
            if route == "scenes/read":
                assert issue["code"] == "release_evaluation_lock_corrupt"
            else:
                assert (
                    issue["evaluation_issues"][0]["code"]
                    == "release_evaluation_lock_corrupt"
                )
        rejected = post(restarted, "operations/bind", install, 409)["detail"]
        assert rejected["code"] == "release_evaluation_lock_corrupt"
        assert rejected["release_ref"] == published["ref"]
        recovery = restarted.put(
            "/api/v1/operations/policy",
            json={
                "attempt_digest": trace["binding"]["attempt_digest"],
                "deployment_digest": trace["binding"]["outcome"]["deployment_digest"],
                "unknown_policy": "recapture",
            },
        )
        assert recovery.status_code == 409
        assert recovery.json()["detail"]["code"] == "release_evaluation_lock_corrupt"
        reference = tmp_path / "signed-ref.json"
        reference.write_bytes(canonical_bytes(published["ref"]))
        error = cli(database, "read-evaluation-lock", reference)
        assert error.returncode == 1
        assert json.loads(error.stderr)["code"] == "release_evaluation_lock_corrupt"
        error = host(paths[0], "bind", *bind_args)
        assert error.returncode == 1
        assert json.loads(error.stderr)["code"] == "release_evaluation_lock_corrupt"
        assert [database_state(path) for path in paths] == pristine


def database_state(path):
    if not path.is_file():
        return None
    with closing(connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return list(db.iterdump())


def cli(database, command, *arguments):
    return dispatch_cli("jimu.control_plane.cli", database, command, *arguments)


def host(database, command, *arguments):
    return dispatch_cli("jimu_host.deployment_cli", database, command, *arguments)


def dispatch_cli(module, database, command, *arguments):
    return subprocess.run(
        [
            sys.executable,
            "-m",
            module,
            "--db",
            str(database),
            command,
            *map(str, arguments),
        ],
        check=False,
        capture_output=True,
    )


def test_legacy_workbench_and_cli_share_exact_admission(
    registered, tmp_path, monkeypatch
):
    scene, database, base, labels, selection = registered
    library = AssetLibrary(database, initialize=False)
    monkeypatch.setenv("JIMU_POLICY_DB", str(tmp_path / "legacy-policy.sqlite"))
    parking = parking_release()
    library.import_json(canonical_bytes(parking.assets))
    parking_ref = parking.release.categories[0].rule_ref.model_dump()
    parking_run = labels["runs"][0] | {
        "rule_ref": parking_ref,
        "dataset_ref": selection["dataset_ref"] | {"asset_id": "parking-data"},
    }
    labels["runs"].append(parking_run)
    (tmp_path / "evaluation.json").write_text(json.dumps(labels))
    engineering = {
        key: value
        for key, value in json.loads(
            (INPUTS / "mask.engineering.json").read_text()
        ).items()
        if key in {"compiler_version", "engineering_manifest", "graph_settings"}
    }
    with TestClient(create_app(installed())) as client:
        approach = {
            "version": "1",
            "name": "exact reports",
            "base_ref": base.model_dump(),
            "active_category_ids": scene.release.active_category_ids,
            "categories": [item.model_dump() for item in scene.release.categories],
        }
        first = create_report(client, selection, [metric(threshold=0.5)])
        second = create_report(client, selection, [metric(threshold=0.9)])
        pin = {"rule_ref": selection["target_ref"], "report_ref": first["ref"]}
        backup = pin | {"report_ref": second["ref"]}
        candidate = post(
            client, "scenes/candidate", approach | {"scenario_id": "shared"}
        )
        source = {"snapshot_json": candidate["snapshot_json"]}
        build = source | engineering
        release_json = tmp_path / "release.json"
        release_json.write_text(json.dumps(candidate["snapshot"]["release"]))
        selection_json = tmp_path / "selection.json"
        selection_json.write_text(json.dumps([pin]))
        before = database_state(database)
        for route in ("scenes/gate", "releases/gate"):
            gate = post(client, route, source)
            assert [row["code"] for row in gate["evaluation_issues"]] == [
                "report_required"
            ]
            assert post(client, route, source | {"evaluation_reports": [pin]})["ready"]
        assert post(client, "bundles/compile", build, 409)["detail"][
            "evaluation_issues"
        ]
        bundle = post(client, "bundles/compile", build | {"evaluation_reports": [pin]})[
            "bundle"
        ]
        assert bundle is not None
        bind = build | {
            "expected_bundle_digest": bundle["bundle_hash"],
            "policy_lock": bundle["policy_lock"],
            "unknown_policy": "manual_review",
        }
        assert (
            post(client, "deployments/bind", bind, 409)["detail"]["evaluation_issues"][
                0
            ]["code"]
            == "report_required"
        )
        assert (
            post(client, "deployments/bind", bind | {"evaluation_reports": [pin]}, 409)[
                "detail"
            ]["evaluation_issues"][0]["code"]
            == "release_evaluation_not_published"
        )
        no_report = cli(database, "publish", release_json)
        assert no_report.returncode == 1
        assert json.loads(no_report.stderr)["code"] == "report_required"
        assert database_state(database) == before

        mixed = post(
            client,
            "scenes/candidate",
            approach
            | {
                "scenario_id": "mixed",
                "categories": [
                    *approach["categories"],
                    parking.release.categories[0].model_dump(),
                ],
            },
        )
        mixed_source = {
            "snapshot_json": mixed["snapshot_json"],
            "evaluation_reports": [pin],
        }
        for route in ("scenes/gate", "releases/gate"):
            gate = post(client, route, mixed_source)
            assert [
                (row["code"], row["rule_ref"]) for row in gate["evaluation_issues"]
            ] == [("report_required", parking_ref)]
        extra = create_report(
            client,
            {
                "kind": "rule",
                "target_ref": parking_ref,
                "dataset_ref": parking_run["dataset_ref"],
            },
            [metric()],
        )
        assert post(
            client,
            "releases/gate",
            mixed_source
            | {
                "evaluation_reports": [
                    pin,
                    {"rule_ref": parking_ref, "report_ref": extra["ref"]},
                ],
            },
        )["ready"]

        accepted = cli(
            database, "publish", release_json, "--evaluation-reports", selection_json
        )
        assert accepted.returncode == 0, accepted.stderr
        published_ref = json.loads(accepted.stdout)
        ref_path = tmp_path / "ref.json"
        ref_path.write_bytes(accepted.stdout)
        readback = cli(database, "read-evaluation-lock", ref_path)
        lock = json.loads(readback.stdout)
        assert lock["selections"] == [pin]
        assert (
            post(client, "scenes/read", {"ref": published_ref})["evaluation_lock"]
            == lock
        )
        assert post(client, "releases/gate", source)["evaluation_reports"] == [pin]
        assert post(client, "bundles/compile", build)["bundle"] == bundle
        receipt = post(client, "deployments/bind", bind)
        assert receipt["evaluation_reports"] == [pin]
        assert post(client, "deployments/bind", bind) == receipt
        assert (
            post(client, "releases/gate", source | {"evaluation_reports": [backup]})[
                "evaluation_issues"
            ][0]["code"]
            == "release_evaluation_conflict"
        )
        assert post(
            client, "releases/gate", {"snapshot_json": scene.model_dump_json()}
        )["ready"]
        damaged = candidate["snapshot"]
        damaged["assets"] = [
            asset for asset in damaged["assets"] if asset["asset_type"] != "question"
        ]
        assert post(
            client,
            "bundles/compile",
            build | {"snapshot_json": json.dumps(damaged)},
            409,
        )["detail"]["structural"]["issues"]
        with closing(connect(database)) as db, db:
            db.execute(
                "DELETE FROM release_evaluation_locks WHERE release_digest=?",
                (published_ref["content_hash"],),
            )
        assert (
            post(client, "scenes/gate", source)["evaluation_issues"][0]["code"]
            == "release_evaluation_unproven"
        )
        assert post(client, "bundles/compile", build, 409)["detail"][
            "evaluation_issues"
        ]


def test_pre_report_schema_gets_are_readonly_until_explicit_initialization(
    registered, tmp_path
):
    scene, database, base, _, selection = registered
    with closing(connect(database)) as db, db:
        for table in (
            "release_legacy_admissions",
            "release_evaluation_locks",
            "evaluation_reports",
        ):
            db.execute("DROP TABLE " + table)
    before = database_state(database)
    raw = database.read_bytes()
    with TestClient(create_app()) as client:
        assert (
            client.get("/api/v1/evaluation-reports", params={"kind": "rule"}).json()
            == []
        )
        assert client.get("/api/v1/evaluation-datasets").status_code == 200
        assert (
            post(client, "scenes/read", {"ref": base.model_dump()})["evaluation_lock"]
            is None
        )
        assert (
            create_report(client, selection, [metric()], 503)["detail"]
            == "asset_library_initialization_required"
        )
    assert database_state(database) == before and database.read_bytes() == raw
    assert cli(database, "initialize").returncode == 0
    with closing(connect(database)) as db:
        assert db.execute("SELECT * FROM release_legacy_admissions").fetchall() == [
            (base.content_hash, "pre_report_schema")
        ]
    initialized = database_state(database)
    assert cli(database, "initialize").returncode == 0
    assert database_state(database) == initialized
    with TestClient(create_app()) as restarted:
        report = create_report(restarted, selection, [metric()])
        assert read(restarted, report["ref"]).json() == report
        assert post(
            restarted, "releases/gate", {"snapshot_json": scene.model_dump_json()}
        )["ready"]
