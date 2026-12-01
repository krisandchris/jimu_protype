"""Capture real workbench HTTP, CLI and SQLite checks for the Stage C repair."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

state = Path(os.environ["JIMU_STAGE_C_STATE"])
out = Path(os.environ["JIMU_STAGE_C_OUTPUT"])
assets = state / "assets.sqlite"
legacy_db = state / "pre-report.sqlite"

if sys.argv[1:] == ["prepare-old"]:
    with closing(sqlite3.connect(assets)) as source, closing(
        sqlite3.connect(legacy_db)
    ) as destination:
        source.backup(destination)
        with destination:
            for table in (
                "release_legacy_admissions",
                "release_evaluation_locks",
                "evaluation_reports",
            ):
                destination.execute("DROP TABLE " + table)
    raise SystemExit(0)

locks = json.loads((state / "locks.json").read_text())
seed = json.loads((out / "before-restart.json").read_text())
local = build_opener(ProxyHandler({}))
timeline = []


def record(method, endpoint, body=None, expected=200, port=24061):
    request = Request(
        f"http://127.0.0.1:{port}/api/v1/{endpoint}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        response = local.open(request, timeout=25)
    except HTTPError as exc:
        response = exc
    with response:
        payload = json.loads(response.read())
        timeline.append({
            "method": method, "path": endpoint, "port": port, "status": response.status,
            "request": body, "response": payload,
        })
        assert response.status == expected, (endpoint, response.status, payload)
    return payload


def post(endpoint, body, expected=200, port=24061):
    return record("POST", endpoint, body, expected, port)


def call_cli(database, name, *arguments, expected=0):
    command = [sys.executable, "-m", "jimu.control_plane.cli", "--db", str(database),
               name, *map(str, arguments)]
    run = subprocess.run(command, capture_output=True, check=False, env={
        **os.environ, "JIMU_OFFLINE_EVIDENCE": str(state / "rule-labels.json"),
    })
    body = json.loads(run.stdout or run.stderr)
    timeline.append({"cli": command, "status": run.returncode, "response": body})
    assert run.returncode == expected, body
    return body


def inspect(database):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        tables = [row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        )]
        sql = "\n".join(db.iterdump()) + "\n"
        counts = {
            table: db.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            for table in tables
        }
        return {
            "counts": counts, "sql_sha256": hashlib.sha256(sql.encode()).hexdigest(),
            "file_sha256": hashlib.sha256(database.read_bytes()).hexdigest(),
        }


def write(name, payload):
    path = out / f"{name}.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


try:
    baseline = inspect(legacy_db)
    assert record("GET", "evaluation-reports?kind=rule", port=24066) == []
    record("GET", "evaluation-datasets", port=24066)
    read = post("scenes/read", {"ref": locks["mask_release"]}, port=24066)
    after_read = inspect(legacy_db)
    assert read["evaluation_lock"] is None and after_read == baseline
    assert post(
        "evaluation-reports",
        {"selection": locks["mask"], "metrics": [
            {"metric": "precision", "operator": "gte", "threshold": 1, "enabled": True}
        ]}, 503, 24066,
    )["detail"] == "asset_library_initialization_required"
    assert inspect(legacy_db) == baseline
    call_cli(legacy_db, "initialize")
    after_init = inspect(legacy_db)
    assert after_init["counts"]["release_legacy_admissions"] == baseline["counts"]["releases"]
    call_cli(legacy_db, "initialize")
    assert inspect(legacy_db) == after_init
    assert post("releases/gate", {"snapshot_json": read["snapshot_json"]}, port=24066)["ready"]
    assert inspect(legacy_db) == after_init
    write("migration-sqlite", {"before_lookup": baseline, "after_lookup": after_read,
                              "after_initialize_and_read": after_init})

    [pin] = seed["published"]["evaluation_lock"]["selections"]
    original_config = (state / "engineering.json").read_text()
    engineering = json.loads(original_config)
    assert post("releases/gate", {"snapshot_json": read["snapshot_json"]})["ready"]
    draft = post("scenes/candidate", {
        "scenario_id": "stage_c_repair_exact_cli", "version": "1",
        "name": "阶段 C 返修精确关联",
        "base_ref": locks["mask_release"], "categories": locks["mask_categories"],
        "active_category_ids": locks["mask_active"],
    })
    source = {"snapshot_json": draft["snapshot_json"]}
    chosen = source | {"evaluation_reports": [pin]}
    build_args = source | engineering
    begin = inspect(assets)
    for route in ("scenes/gate", "releases/gate"):
        gate = post(route, source)
        assert [issue["code"] for issue in gate["evaluation_issues"]] == ["report_required"]
        assert post(route, chosen)["evaluation_reports"] == [pin]
    assert post("bundles/compile", build_args, 409)["detail"]["evaluation_issues"]
    bundle = post("bundles/compile", build_args | chosen)["bundle"]
    bind = build_args | {"expected_bundle_digest": bundle["bundle_hash"],
                         "policy_lock": bundle["policy_lock"], "unknown_policy": "manual_review"}
    assert post("deployments/bind", bind, 409)["detail"]["evaluation_issues"][0]["code"] == "report_required"
    assert post("deployments/bind", bind | chosen, 409)["detail"]["evaluation_issues"][0]["code"] == "release_evaluation_not_published"
    declaration = out / "exact-cli-release.json"
    pins = out / "exact-cli-selection.json"
    declaration.write_text(json.dumps(draft["snapshot"]["release"]))
    pins.write_text(json.dumps([pin]))
    assert call_cli(assets, "publish", declaration, expected=1)["code"] == "report_required"
    after_denials = inspect(assets)
    assert after_denials == begin
    ref = call_cli(assets, "publish", declaration, "--evaluation-reports", pins)
    ref_path = out / "exact-cli-ref.json"
    ref_path.write_text(json.dumps(ref))
    locked = call_cli(assets, "read-evaluation-lock", ref_path)
    assert locked["selections"] == [pin]
    assert post("scenes/read", {"ref": ref})["evaluation_lock"] == locked
    assert post("releases/gate", source)["evaluation_reports"] == [pin]
    assert post("bundles/compile", build_args)["bundle"] == bundle
    receipt = post("deployments/bind", bind)
    assert receipt["evaluation_reports"] == [pin]
    assert post("deployments/bind", bind) == receipt
    write("admission-sqlite", {"before_denials": begin, "after_denials": after_denials,
                              "after_exact_cli_publish": inspect(assets)})

    scenes = record("GET", "scenes")
    parking = next(category for row in scenes for category in row["release"]["categories"]
                   if category["rule_ref"] == locks["parking"]["target_ref"])
    mixed = post("scenes/candidate", {
        "scenario_id": "stage_c_repair_mixed", "version": "1", "name": "混合规则核证",
        "base_ref": locks["mask_release"], "categories": [*locks["mask_categories"], parking],
        "active_category_ids": locks["mask_active"],
    })
    mixed_source = {"snapshot_json": mixed["snapshot_json"], "evaluation_reports": [pin]}
    for route in ("releases/gate", "scenes/gate"):
        assert [(row["code"], row["rule_ref"]) for row in post(route, mixed_source)["evaluation_issues"]] == [
            ("report_required", parking["rule_ref"])
        ]
    rule_labels = state / "rule-labels.json"
    current_labels = rule_labels.read_text()
    updated = json.loads(current_labels)
    parking_run = next(run for run in updated["runs"] if run["rule_ref"] == parking["rule_ref"])
    parking_run["dataset_ref"] = parking_run["dataset_ref"] | {
        "version": "repair-passing", "content_hash": "sha256:" + "d" * 64,
    }
    parking_run["samples"] = [
        {"sample_id": "passing-positive", "expected": "true", "observed": "true"},
        {"sample_id": "passing-negative", "expected": "false", "observed": "false"},
    ]
    try:
        rule_labels.write_text(json.dumps(updated))
        parking_report = post("evaluation-reports", {
            "selection": locks["parking"] | {"dataset_ref": parking_run["dataset_ref"]},
            "metrics": [{"metric": "precision", "operator": "gte", "threshold": 1, "enabled": True}],
        }, 201)
    finally:
        rule_labels.write_text(current_labels)
    mixed_request = mixed_source | {"evaluation_reports": [
        pin, {"rule_ref": parking["rule_ref"], "report_ref": parking_report["ref"]},
    ]}
    assert post("releases/gate", mixed_request)["ready"]
    mixed_release = post("scenes/publish", mixed_request)
    assert {row["report_ref"]["asset_id"] for row in mixed_release["evaluation_lock"]["selections"]} == {
        pin["report_ref"]["asset_id"], parking_report["ref"]["asset_id"],
    }
    parking_engineering = json.loads(
        Path("tests/host/deployment_inputs/parking.engineering.json").read_text()
    )
    graph = engineering["graph_settings"]
    mixed_engineering = engineering | {"graph_settings": graph | {
        "grounding_profiles": [
            *graph["grounding_profiles"],
            *parking_engineering["graph_settings"]["grounding_profiles"],
        ],
    }}
    mixed_build = post(
        "bundles/compile", {"snapshot_json": mixed["snapshot_json"]} | mixed_engineering
    )
    assert mixed_build["bundle"], mixed_build["errors"]

    def install_state():
        return {name: inspect(state / name) for name in ("policy.sqlite", "deployment.sqlite")}

    before = install_state()
    engineering["graph_settings"]["execution_config"]["timeout_ms"] += 1
    try:
        (state / "engineering.json").write_text(json.dumps(engineering))
        rejection = post("operations/bind", seed["bind"], 409)
        assert rejection["detail"] == "engineering_changed_recompile_selected_release"
        assert install_state() == before
    finally:
        (state / "engineering.json").write_text(original_config)
    after = install_state()
    assert post("operations/bind", seed["bind"]) == seed["installed"]
    assert install_state() == after
    incorrect = seed["bind"] | {
        "approval": seed["bind"]["approval"] | {"expected_bundle_digest": "sha256:" + "0" * 64}
    }
    failure = post("operations/bind", incorrect)
    assert failure["policy"] is None
    assert failure["trace"]["binding"]["outcome"]["code"]
    failed_state = install_state()
    assert failed_state["deployment.sqlite"]["counts"]["binding_attempts"] == (
        after["deployment.sqlite"]["counts"]["binding_attempts"] + 1
    )
    assert post("operations/bind", incorrect) == failure
    assert install_state() == failed_state
    write("install-sqlite", {
        "before_engineering_rejection": before, "after_engineering_rejection": after,
        "after_auditable_failure_and_replay": failed_state,
    })
finally:
    write("repair-http", timeline)
