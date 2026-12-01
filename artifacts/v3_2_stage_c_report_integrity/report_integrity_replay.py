"""Replay the independent selected-report fault on isolated copies only."""
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

import httpx

from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane.evaluation_reports import RescoreSnapshot

source = Path(os.environ["JIMU_REPORT_REVIEW"]).resolve()
state = Path(os.environ["JIMU_STAGE_C_STATE"]).resolve() / "report-replay"
output = Path(os.environ["JIMU_STAGE_C_OUTPUT"])
inputs = (
    "assets.sqlite", "deployment.sqlite", "policy.sqlite", "selected-new.sqlite",
    "selected-ref.json", "selected-approval.json", "host-config.json",
    "engineering.json", "datasets.json", "question-labels.json", "rule-labels-removed.json",
)
control = "jimu.control_plane.cli"
host = "jimu_host.deployment_cli"
registry = "tests.host.deployment_fixture:installed"
code = "evaluation_report_corrupt"
timeline = []


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def original():
    paths = [source / name for name in inputs]
    paths.extend(p for p in (source / "assets.sqlite.bundles").rglob("*") if p.is_file())
    return {str(p.relative_to(source)): sha(p) for p in sorted(paths)}


def prepare():
    assert source != state and source not in state.parents
    state.mkdir()
    checksums = original()
    for name in inputs:
        shutil.copy2(source / name, state / name)
    shutil.copytree(source / "assets.sqlite.bundles", state / "assets.sqlite.bundles")
    assert all(sha(state / name) == digest for name, digest in checksums.items())
    write("original-sources.json", checksums)


def write(name, value):
    (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read_db(path, query, params=()):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(query, params).fetchall()


def ledger():
    result = {}
    for path in sorted(state.glob("*.sqlite")):
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            schema = db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
            counts = {name: db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0] for name, in schema}
            dump = hashlib.sha256("\n".join(db.iterdump()).encode()).hexdigest()
        result[path.name] = {"file_sha256": sha(path), "dump_sha256": dump, "rows": counts}
    bundle_dir = state / "assets.sqlite.bundles"
    result[bundle_dir.name] = {str(p.relative_to(bundle_dir)): sha(p)
                               for p in sorted(bundle_dir.rglob("*")) if p.is_file()}
    return result


def checked(label, request, action, expected, stable=True):
    before = ledger()
    status, result = action()
    after = ledger()
    timeline.append(dict(label=label, request=request, status=status, response=result,
                         before=before, after=after))
    assert status == expected, (label, status, result)
    assert (before == after) == stable, label
    return result


def request(client, label, route, body=None, *, status=200, method="POST", stable=True):
    def action():
        response = client.request(method, route, json=body)
        return response.status_code, response.json()

    return checked(label, dict(method=method, route=route, body=body), action, status, stable)


def cli(label, module, db, *args, status=0):
    command = [sys.executable, "-m", module, "--db", str(db), *map(str, args)]

    def action():
        response = subprocess.run(command, capture_output=True)
        return response.returncode, json.loads(response.stdout or response.stderr)

    return checked(label, command, action, status)


def exact(ref):
    return "evaluation-reports/" + ref["asset_id"] + "?" + urlencode({
        "version": ref["version"], "content_hash": ref["content_hash"],
    })


def assert_diagnostic(result, ref, key, rule_ref=None):
    detail = result.get("detail")
    top = detail if isinstance(detail, dict) else result
    if key:
        [issue] = top[key]
        assert issue["rule_ref"] == rule_ref, issue
    else:
        issue = top
    assert issue["code"] == code and issue["report_ref"] == ref, issue
    if "code" in result:
        assert result["code"] == code, result
    assert "validation error" not in json.dumps(result).lower(), result


def replay(client):
    asset = state / "assets.sqlite"
    deployment = state / "deployment.sqlite"
    host_db = state / "selected-new.sqlite"
    selected = state / "selected-ref.json"
    approval = state / "selected-approval.json"
    config = state / "host-config.json"
    ref = json.loads(selected.read_bytes())
    scene = request(client, "read signed scene", "scenes/read", {"ref": ref})
    lock = cli("read exact signed lock", control, asset, "read-evaluation-lock", selected)
    [pin] = lock["selections"]
    report = pin["report_ref"]
    declaration = state / "known-release.json"
    declaration.write_bytes(canonical_bytes(scene["snapshot"]["release"]))
    [(build,)] = read_db(host_db, "SELECT digest FROM builds")
    [(raw_host_receipt,)] = read_db(host_db, "SELECT body FROM binding_attempts WHERE deployment_digest IS NOT NULL")
    host_receipt = json.loads(raw_host_receipt)
    [(raw_workbench_receipt,)] = read_db(
        deployment, "SELECT a.body FROM binding_attempts a JOIN builds b ON b.digest=a.build_digest "
        "WHERE json_extract(b.body, '$.release_ref.asset_id')=? AND a.deployment_digest IS NOT NULL",
        (ref["asset_id"],),
    )
    workbench_receipt = json.loads(raw_workbench_receipt)
    approval_body = workbench_receipt["approval"]
    bind = dict(release_ref=ref, bundle_digest=approval_body["expected_bundle_digest"],
                approval=approval_body, unknown_policy="manual_review")
    policy = dict(attempt_digest=workbench_receipt["attempt_digest"],
                  deployment_digest=workbench_receipt["outcome"]["deployment_digest"],
                  unknown_policy="manual_review")
    command_flags = ("--registry", registry, "--library", asset)
    request_body = {"snapshot_json": scene["snapshot_json"]}
    engineering = {key: val for key, val in json.loads(config.read_bytes()).items()
                   if key not in {"configuration_id", "version"}}
    valid = request(client, "selected report baseline", exact(report), method="GET")
    result = request(client, "reports baseline", "evaluation-reports?kind=rule", method="GET")
    healthy = next(row["ref"] for row in result if row["ref"] != report)
    healthy_baseline = request(client, "healthy exact report baseline", exact(healthy), method="GET")
    bound = request(client, "establish picked host proof on copied workbench ledger", "operations/bind", bind, stable=False)
    assert bound["trace"]["binding"] == workbench_receipt
    assert request(client, "existing HTTP bind baseline", "operations/bind", bind) == bound
    [(valid_snapshot,)] = read_db(asset, "SELECT snapshot FROM evaluation_reports WHERE id=?", (report["asset_id"],))
    [(lock_bytes,)] = read_db(asset, "SELECT body FROM release_evaluation_locks WHERE release_digest=?", (ref["content_hash"],))
    write("selected-report-refs.json", dict(healthy=healthy, report=report, rule=pin["rule_ref"], scene=scene,
                                            host_build=build, workbench_bind=bound))
    faults = [
        ("non_json", b"not valid JSON"),
        ("invalid_schema", b'{"report_id":"broken"}'),
        ("digest_mismatch", canonical_bytes(json.loads(valid_snapshot) | {"evidence_source": "tampered-source.json"})),
    ]

    def replace(body):
        with closing(sqlite3.connect(asset)) as db, db:
            db.execute("UPDATE evaluation_reports SET snapshot=? WHERE id=?", (body, report["asset_id"]))

    valid_ref = RescoreSnapshot.model_validate_json(valid_snapshot).ref
    assert valid_ref.model_dump(mode="json") == report
    parsed_mismatch = RescoreSnapshot.model_validate_json(faults[-1][1])
    assert canonical_bytes(parsed_mismatch) == faults[-1][1]
    assert parsed_mismatch.ref.content_hash != report["content_hash"]

    try:
        for fault, body in faults:
            timeline.append({"injected_fault": fault, "body": body.decode(), "before_fault": ledger()})
            replace(body)
            assert read_db(asset, "SELECT body FROM release_evaluation_locks WHERE release_digest=?", (ref["content_hash"],)) == [(lock_bytes,)]
            reports = request(client, "mixed list", "evaluation-reports?kind=rule", method="GET")
            assert reports == [dict(ref=report, status="corrupt", code=code) if row["ref"] == report else row for row in result]
            assert_diagnostic(request(client, "exact bad report", exact(report), method="GET", status=409), report, None)
            assert request(client, "exact healthy report", exact(healthy), method="GET") == healthy_baseline
            assert request(client, "missing report", exact(report | {"asset_id": "absent"}), method="GET", status=404)["detail"]
            assert request(client, "wrong caller version", exact(report | {"version": "999"}), method="GET", status=409)["detail"] == "evaluation_report_identity_mismatch"
            assert request(client, "invalid request field", "scenes/gate", {"snapshot_json": 7}, status=422)["detail"][0]["loc"] == ["body", "snapshot_json"]
            for route in ("scenes/gate", "releases/gate"):
                gate = request(client, route, route, request_body)
                assert_diagnostic(gate, report, "evaluation_issues", pin["rule_ref"])
                assert not gate["ready"]
            publication = request(client, "scenes/publish", "scenes/publish", request_body, status=409)
            assert_diagnostic(publication["detail"]["gate"], report, "evaluation_issues", pin["rule_ref"])
            for route, payload in (
                ("scenes/compile", {"ref": ref}),
                ("bundles/compile", request_body | engineering), ("operations/bind", bind),
                ("deployments/bind", request_body | engineering | approval_body | {"unknown_policy": "manual_review"}),
            ):
                assert_diagnostic(request(client, route, route, payload, status=409), report, "evaluation_issues", pin["rule_ref"])
            assert_diagnostic(request(client, "policy registration", "operations/policy", policy, status=409, method="PUT"), report, None)
            for module, db, args in (
                (control, asset, ("publish", declaration)),
                (host, host_db, ("check-admission", build, "--library", asset)),
                (host, host_db, ("build", "--library", asset, selected, config)),
                (host, host_db, ("bind", build, approval, *command_flags)),
            ):
                assert_diagnostic(cli(f"{module} {args[0]}", module, db, *args, status=1), report, "issues", pin["rule_ref"])
            assert cli("read intact lock while selected body is corrupt", control, asset, "read-evaluation-lock", selected) == lock
            assert cli("read existing host attempt", host, host_db, "get-attempt", host_receipt["attempt_digest"])["binding"] == host_receipt
            assert request(client, "read intact signed scene", "scenes/read", {"ref": ref}) == scene
            if fault == "invalid_schema":
                subprocess.run(["node", str(Path(__file__).with_name("report_integrity_views.mjs"))], check=True)
    finally:
        replace(valid_snapshot)
    assert request(client, "restored exact report", exact(report), method="GET") == valid
    assert request(client, "restored idempotent HTTP bind", "operations/bind", bind) == bound
    assert cli("restored idempotent host bind", host, host_db, "bind", build, approval, *command_flags) == host_receipt
    proof = cli("restored host check", host, host_db, "check-admission", build, "--library", asset)
    assert proof["release"]["lock"] == lock
    assert cli("restored identical signed lock", control, asset, "read-evaluation-lock", selected) == lock


if sys.argv[1:] == ["prepare"]:
    prepare()
else:
    before = json.loads((output / "original-sources.json").read_bytes())
    try:
        with httpx.Client(base_url="http://127.0.0.1:24067/api/v1/", timeout=30, trust_env=False) as client:
            replay(client)
    finally:
        after = original()
        write("report-integrity-http-cli-sqlite.json", dict(source_before=before, source_after=after, timeline=timeline))
        assert before == after
