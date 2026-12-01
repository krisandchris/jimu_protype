"""Replay the independent review's actual host and release archives on copies."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

from jimu.contracts import AssetVersionRef
from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane.evaluation_reports import (
    MetricThreshold,
    ReleaseEvaluationLock,
    ReportSelection,
    RescoreSnapshot,
    rescore,
)
from jimu.control_plane.evaluation_store import save_report

original = Path(os.environ["JIMU_ADMISSION_REVIEW"])
state = Path(os.environ["JIMU_STAGE_C_STATE"])
out = Path(os.environ["JIMU_STAGE_C_OUTPUT"])
proofs = state / "independent-inputs"
proofs.mkdir()
paths = (
    "review-host.sqlite", "report-era.sqlite", "genuine-legacy.sqlite", "assets.sqlite",
    "deployment.sqlite", "policy.sqlite", "host-approval.json", "host-config.json",
    "unproven-ref.json", "selected-ref.json",
)
raw_hashes = {}
for filename in paths:
    raw_hashes[filename] = hashlib.sha256((original / filename).read_bytes()).hexdigest()
    shutil.copyfile(original / filename, proofs / filename)

host_cli = "jimu_host.deployment_cli"
control_cli = "jimu.control_plane.cli"
registry = ("--registry", "tests.host.deployment_fixture:installed")
timeline = []
opener = build_opener(ProxyHandler({}))


def inspect(path):
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        dump = "\n".join(db.iterdump())
        counts = {
            name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    return {
        "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "sql_sha256": hashlib.sha256(dump.encode()).hexdigest(), "counts": counts,
    }


def command(module, ledger, *args, status=0, code=None, unchanged=False):
    baseline = inspect(ledger) if unchanged else None
    words = [sys.executable, "-m", module, "--db", str(ledger), *map(str, args)]
    completed = subprocess.run(words, capture_output=True, check=False)
    result = json.loads(completed.stdout or completed.stderr)
    captured = {"command": words, "exit": completed.returncode, "response": result}
    if unchanged:
        captured.update(before=baseline, after=inspect(ledger))
    timeline.append(captured)
    assert completed.returncode == status, captured
    if code:
        assert result["code"] == code, captured
    if unchanged:
        assert captured["before"] == captured["after"], captured
    return result


def post(route, body, status=200, method="POST"):
    request = Request(
        "http://127.0.0.1:24061/api/v1/" + route, json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method=method,
    )
    try:
        response = opener.open(request, timeout=30)
    except HTTPError as exc:
        response = exc
    with response:
        result = json.loads(response.read())
    timeline.append({"route": route, "status": response.status, "request": body, "response": result})
    assert response.status == status, timeline[-1]
    return result


def json_file(name, payload):
    target = proofs / name
    target.write_bytes(canonical_bytes(payload))
    return target


def read_attempt(ledger, release):
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute(
            "SELECT a.body FROM binding_attempts a JOIN builds b ON b.digest=a.build_digest "
            "WHERE json_extract(b.body, '$.release_ref.asset_id')=? "
            "AND a.deployment_digest IS NOT NULL", (release,)
        ).fetchone()
    return json.loads(row[0])


def alter_lock(library, ref, function):
    with closing(sqlite3.connect(library)) as db, db:
        key = ref["content_hash"]
        original_row = db.execute(
            "SELECT body FROM release_evaluation_locks WHERE release_digest=?", (key,)
        ).fetchone()[0]
        changed = function(json.loads(original_row))
        db.execute(
            "UPDATE release_evaluation_locks SET body=? WHERE release_digest=?",
            (canonical_bytes(changed), key),
        )
    return original_row


try:
    old_host = proofs / "review-host.sqlite"
    era = proofs / "report-era.sqlite"
    existing = read_attempt(old_host, "review_legacy_comparison")
    old_build = existing["build_digest"]
    zero = proofs / "rejected-new.sqlite"
    config = proofs / "host-config.json"
    unproven_ref = proofs / "unproven-ref.json"
    command(host_cli, zero, "build", "--library", era, unproven_ref, config,
            status=1, code="release_evaluation_unproven", unchanged=True)
    command(host_cli, old_host, "build", "--library", era, unproven_ref, config,
            status=1, code="release_evaluation_unproven", unchanged=True)
    for flags, code in [((), "build_admission_unproven"),
                        (("--library", era), "release_evaluation_unproven")]:
        command(host_cli, old_host, "bind", old_build, proofs / "host-approval.json",
                *registry, *flags, status=1, code=code, unchanged=True)
    read = command(host_cli, old_host, "get-attempt", existing["attempt_digest"], unchanged=True)
    assert read["binding"] == existing

    selected = proofs / "selected-ref.json"
    selected_ref = json.loads(selected.read_bytes())
    ledger = proofs / "new-selected.sqlite"
    selected_build = command(host_cli, ledger, "build", "--library", era, selected, config)
    build = selected_build["build_digest"]
    pin = command(host_cli, ledger, "check-admission", build, unchanged=True)
    assert pin["release"]["lock"]["release_ref"] == selected_ref
    assert pin["release"]["lock"] == command(control_cli, era, "read-evaluation-lock", selected, unchanged=True)
    bundle = command(host_cli, ledger, "export-bundle", build, unchanged=True)
    approval = json_file("selected-approval.json", {
        "expected_bundle_digest": bundle["bundle_hash"], "policy_lock": bundle["policy_lock"],
    })
    successful = command(host_cli, ledger, "bind", build, approval, *registry)
    assert command(host_cli, ledger, "bind", build, approval, *registry, unchanged=True) == successful
    damaged_host = proofs / "damaged-build-admission.sqlite"
    shutil.copyfile(ledger, damaged_host)
    with closing(sqlite3.connect(damaged_host)) as db, db:
        db.execute(
            "UPDATE build_evaluation_admissions SET admission_digest=? WHERE build_digest=?",
            ("sha256:" + "0" * 64, build),
        )
    command(host_cli, damaged_host, "bind", build, approval, *registry,
            status=1, code="build_admission_corrupt", unchanged=True)
    assert command(host_cli, damaged_host, "get-attempt", successful["attempt_digest"],
                   unchanged=True)["binding"] == successful

    fork = proofs / "same-release-other-lock.sqlite"
    shutil.copyfile(era, fork)
    [lock_pin] = pin["release"]["lock"]["selections"]
    with closing(sqlite3.connect(fork)) as db:
        snapshot = RescoreSnapshot.model_validate_json(db.execute(
            "SELECT snapshot FROM evaluation_reports WHERE id=?",
            (lock_pin["report_ref"]["asset_id"],),
        ).fetchone()[0])
    new_report = save_report(fork, rescore(
        snapshot.report, [MetricThreshold(metric="precision", operator="gte", threshold=0, enabled=True)],
        snapshot.original_run, snapshot.evidence_source,
    ))
    new_lock = ReleaseEvaluationLock.freeze(
        AssetVersionRef.model_validate(selected_ref),
        [ReportSelection(rule_ref=snapshot.report.selection.target_ref, report_ref=new_report.ref)],
    )
    alter_lock(fork, selected_ref, lambda _: new_lock.model_dump())
    fork_record = command(host_cli, proofs / "fork-host.sqlite", "build", "--library", fork, selected, config)
    assert fork_record == selected_build
    command(host_cli, ledger, "bind", build, approval, *registry, "--library", fork,
            status=1, code="build_admission_conflict", unchanged=True)
    command(host_cli, ledger, "build", "--library", fork, selected, config,
            status=1, code="build_admission_conflict", unchanged=True)

    genuine = proofs / "genuine-legacy.sqlite"
    with closing(sqlite3.connect(genuine)) as db:
        asset_id, version, key = db.execute(
            "SELECT id, version, digest FROM releases WHERE id='synthetic_person_mask_visual'"
        ).fetchone()
    genuine_ref = json_file("genuine.json", {"asset_id": asset_id, "version": version, "content_hash": key})
    genuine_host = proofs / "new-genuine.sqlite"
    historical = command(host_cli, genuine_host, "build", "--library", genuine, genuine_ref, config)
    hkey = historical["build_digest"]
    history_proof = command(host_cli, genuine_host, "check-admission", hkey, unchanged=True)
    assert history_proof["release"]["boundary"] == "pre_report_schema"
    historical_bundle = command(host_cli, genuine_host, "export-bundle", hkey, unchanged=True)
    historical_approval = json_file("genuine-approval.json", {
        "expected_bundle_digest": historical_bundle["bundle_hash"],
        "policy_lock": historical_bundle["policy_lock"],
    })
    with closing(sqlite3.connect(genuine_host)) as db, db:
        db.execute("DROP TABLE build_evaluation_admissions")
    command(host_cli, genuine_host, "bind", hkey, historical_approval, *registry,
            status=1, code="build_admission_unproven", unchanged=True)
    legacy_binding = command(host_cli, genuine_host, "bind", hkey, historical_approval,
                             *registry, "--library", genuine)
    assert command(host_cli, genuine_host, "bind", hkey, historical_approval, *registry,
                   "--library", genuine, unchanged=True) == legacy_binding

    prior = proofs / "deployment.sqlite"
    historical_selected = read_attempt(prior, "review_explicit")
    hk = historical_selected["build_digest"]
    old_approval = json_file("reviewed-approval.json", historical_selected["approval"])
    verified = command(host_cli, prior, "bind", hk, old_approval, *registry,
                       "--library", proofs / "assets.sqlite", "--evaluation-store",
                       proofs / "policy.sqlite", unchanged=True)
    assert verified == historical_selected

    saved = json.loads((out / "before-restart.json").read_text())
    scene = saved["published"]
    request = {"snapshot_json": scene["snapshot_json"]}
    databases = [state / name for name in ("assets.sqlite", "deployment.sqlite", "policy.sqlite")]
    codes = "release_evaluation_lock_corrupt"
    before = alter_lock(databases[0], scene["ref"], lambda row: row | {"selection_digest": "sha256:" + "0" * 64})
    observed = [inspect(db) for db in databases]
    try:
        for route in ("scenes/gate", "releases/gate"):
            assert post(route, request)["evaluation_issues"][0]["code"] == codes
        assert post("scenes/publish", request, 409)["detail"]["gate"]["evaluation_issues"][0]["code"] == codes
        assert post("scenes/compile", {"ref": scene["ref"]}, 409)["detail"]["evaluation_issues"][0]["code"] == codes
        assert post("scenes/read", {"ref": scene["ref"]}, 409)["detail"]["code"] == codes
        assert post("operations/bind", saved["bind"], 409)["detail"]["code"] == codes
        recorded = saved["installed"]["trace"]["binding"]
        assert post("operations/policy", {
            "attempt_digest": recorded["attempt_digest"],
            "deployment_digest": recorded["outcome"]["deployment_digest"],
            "unknown_policy": "recapture",
        }, 409, method="PUT")["detail"]["code"] == codes
        assert post("releases/gate", {"snapshot_json": 7}, 422)["detail"][0]["loc"] == ["body", "snapshot_json"]
        ref = json_file("damaged-ref.json", scene["ref"])
        wire = json_file("damaged-release.json", scene["snapshot"]["release"])
        command(control_cli, databases[0], "read-evaluation-lock", ref, status=1, code=codes, unchanged=True)
        command(control_cli, databases[0], "publish", wire, status=1, code=codes, unchanged=True)
        command(host_cli, databases[1], "build", "--library", databases[0], ref, config,
                status=1, code=codes, unchanged=True)
        runtime_build = saved["installed"]["trace"]["build"]["build_digest"]
        command(host_cli, databases[1], "bind", runtime_build, approval, *registry,
                status=1, code=codes, unchanged=True)
        after = [inspect(db) for db in databases]
        timeline.append({"scenario": "damaged release lock", "before": observed, "after": after})
        assert observed == after
        subprocess.run(["node", str(Path(__file__).with_name("corrupt_gate.mjs"))], check=True)
    finally:
        with closing(sqlite3.connect(databases[0])) as db, db:
            db.execute(
                "UPDATE release_evaluation_locks SET body=? WHERE release_digest=?",
                (before, scene["ref"]["content_hash"]),
            )
finally:
    unchanged = {
        filename: hashlib.sha256((original / filename).read_bytes()).hexdigest()
        for filename in paths
    }
    (out / "admission-http-cli-sqlite.json").write_text(
        json.dumps({"review_input_sha256": raw_hashes, "review_input_after": unchanged,
                    "timeline": timeline}, ensure_ascii=False, indent=2) + "\n"
    )
    assert unchanged == raw_hashes
