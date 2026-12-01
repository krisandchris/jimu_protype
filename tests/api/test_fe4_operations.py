"""Real host registration and policy-store failure across the workbench routes."""

import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from os import W_OK, access
from os.path import relpath
from sqlite3 import connect

from fastapi.testclient import TestClient

from examples.m3_2_mask.scene import mask_release
from jimu.api.app import app
from jimu.api.operations import _preflight_policy_store
from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane import AssetLibrary
from jimu.runtime.disposition import DeploymentPolicies
from tests.api.test_workbench import evidence
from tests.host.deployment_fixture import INPUTS


def test_policy_preflight_partial_binding_and_idempotent_recovery(
    tmp_path, monkeypatch
):
    scene = mask_release()[0]
    assets = tmp_path / "assets.sqlite"
    ledger = tmp_path / "ledger.sqlite"
    policy = tmp_path / "policy.sqlite"
    points = tmp_path / "points.sqlite"
    dispatch = tmp_path / "dispatch.log"
    for key, value in {
        "JIMU_ASSET_DB": assets,
        "JIMU_DEPLOYMENT_DB": ledger,
        "JIMU_POLICY_DB": policy,
        "JIMU_OPERATIONS_DB": points,
        "JIMU_TEST_DISPATCH_LOG": dispatch,
        "JIMU_REGISTRY_FACTORY": "tests.host.deployment_fixture:installed",
    }.items():
        monkeypatch.setenv(key, str(value))
    monkeypatch.setenv("JIMU_POLICY_DB", relpath(policy))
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
    monkeypatch.setenv("JIMU_SCENE_ENGINEERING", str(engineering))
    evidence(scene, tmp_path, monkeypatch)
    library = AssetLibrary(assets)
    library.import_json(canonical_bytes(scene.assets))
    ref = library.publish_json(canonical_bytes(scene.release))
    client = TestClient(app)
    base = "/api/v1/operations"

    def compile_for(source_ref):
        result = client.post(
            "/api/v1/scenes/compile", json={"ref": source_ref.model_dump()}
        )
        assert result.status_code == 200, result.text
        bundle = result.json()["bundle"]
        return {
            "release_ref": source_ref.model_dump(),
            "bundle_digest": bundle["bundle_hash"],
            "approval": {
                "expected_bundle_digest": bundle["bundle_hash"],
                "policy_lock": bundle["policy_lock"],
            },
            "unknown_policy": "manual_review",
        }

    body = compile_for(ref)
    policy.mkdir()
    preflight = client.post(base + "/bind", json=body)
    assert preflight.status_code == 503
    assert preflight.json() == {"detail": "policy_store_preflight_failed"}
    assert not ledger.exists() and not client.get(base).json()["attempts"]
    policy.rmdir()

    response = client.post(base + "/bind", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["launch_status"] == "recorded"
    active = response.json()["policy"]
    first_point = {
        "expected_revision": 0,
        "settings": {
            "deployment_digest": active["deployment"]["deployment_digest"],
            "policy_digest": active["policy_digest"],
            "project": "工程项目",
            "point": "原点位",
            "schedule": "UTC 全天",
            "alert_level": "low",
            "desired_unknown_policy": "silent_log",
        },
    }
    assert client.put(
        base + "/point", json=first_point | {"expected_revision": 1}
    ).json() == {"detail": "point_settings_revision_conflict"}
    assert not points.exists()
    assert client.get(base).json()["points"] == []
    with ThreadPoolExecutor(2) as callers:
        results = list(
            callers.map(
                lambda _: client.put(base + "/point", json=first_point), range(2)
            )
        )
    assert sorted(response.status_code for response in results) == [200, 409]
    saved = next(response for response in results if response.status_code == 200)
    assert client.get(base).json()["points"] == [saved.json()]
    assert saved.status_code == 200, saved.text

    other = library.publish_json(
        canonical_bytes(
            scene.release.model_dump(exclude={"content_hash"}) | {"version": "2"}
        )
    )
    other_body = compile_for(other) | {"unknown_policy": "recapture"}
    snapshot = {file: file.read_bytes() for file in (assets, ledger, policy, points)}
    monkeypatch.setenv("JIMU_REGISTRY_FACTORY", "missing_registry_factory:installed")
    unavailable = client.post(base + "/bind", json=other_body)
    assert unavailable.status_code == 503
    assert unavailable.json()["detail"].startswith("registry_installation_failed:")
    assert {file: file.read_bytes() for file in snapshot} == snapshot
    monkeypatch.setenv(
        "JIMU_REGISTRY_FACTORY", "tests.host.deployment_fixture:installed"
    )
    with closing(connect(ledger)) as db, db:
        db.execute(
            "CREATE TRIGGER reject_attempt BEFORE INSERT ON binding_attempts "
            "BEGIN SELECT RAISE(ABORT, 'controlled ledger write failure'); END"
        )
    snapshot[ledger] = ledger.read_bytes()
    assert client.post(base + "/bind", json=other_body).status_code == 503
    assert {file: file.read_bytes() for file in snapshot} == snapshot
    with closing(connect(ledger)) as db, db:
        db.execute("DROP TRIGGER reject_attempt")
        db.execute(
            "CREATE TRIGGER ignore_attempt BEFORE INSERT ON binding_attempts "
            "BEGIN SELECT RAISE(IGNORE); END"
        )
    snapshot[ledger] = ledger.read_bytes()
    assert client.post(base + "/bind", json=other_body).status_code == 503
    assert {file: file.read_bytes() for file in snapshot} == snapshot
    with closing(connect(ledger)) as db, db:
        db.execute("DROP TRIGGER ignore_attempt")
    with closing(connect(ledger)) as db, db:
        db.execute(
            "CREATE TRIGGER reject_launch BEFORE INSERT "
            "ON workbench_launch_evaluations "
            "BEGIN SELECT RAISE(ABORT, 'controlled evaluation write failure'); END"
        )
    original_ledger = ledger.read_bytes()
    rejected = client.post(base + "/bind", json=other_body)
    assert rejected.status_code == 503, rejected.text
    assert rejected.json()["detail"] == "launch_evaluation_store_write_failed"
    assert ledger.read_bytes() == original_ledger
    with closing(connect(ledger)) as db, db:
        db.execute("DROP TRIGGER reject_launch")
    with closing(connect(policy)) as db, db:
        db.execute("PRAGMA user_version = 17")
    original = {file: file.read_bytes() for file in (ledger, policy, points)}
    _preflight_policy_store(DeploymentPolicies(policy))
    assert {file: file.read_bytes() for file in original} == original
    policy.chmod(0o444)
    try:
        # Privileged test runners can bypass file mode bits. The browser
        # regression also requires an ordinary service UID explicitly.
        if not access(policy, W_OK):
            rejected = client.post(base + "/bind", json=other_body)
            assert rejected.status_code == 503
            assert rejected.json() == {"detail": "policy_store_preflight_failed"}
            assert {file: file.read_bytes() for file in original} == original
    finally:
        policy.chmod(0o600)
    with closing(connect(policy)) as db, db:
        db.execute(
            "CREATE TRIGGER reject_policy BEFORE INSERT ON dispositions "
            "BEGIN SELECT RAISE(ABORT, 'controlled write failure'); END"
        )
    response = client.post(base + "/bind", json=other_body)
    assert response.status_code == 200, response.text
    partial = response.json()
    bound = partial["trace"]["binding"]
    assert (
        partial["policy_status"] == "registration_failed" and partial["policy"] is None
    )
    assert partial["requested_unknown_policy"] == "recapture"
    assert partial["launch_status"] == "recorded"
    assert partial["launch_evaluation"]["reports"][0]["status"] == "passed"
    digest = bound["outcome"]["deployment_digest"]
    state = client.get(base).json()
    assert state["points"] == [saved.json()]
    assert any(
        row["trace"] == partial["trace"] and row["policy_status"] == "not_registered"
        for row in state["attempts"]
    )

    with closing(connect(ledger)) as db:
        attempts = db.execute(
            "SELECT * FROM binding_attempts ORDER BY digest"
        ).fetchall()
    with closing(connect(policy)) as db, db:
        db.execute("DROP TRIGGER reject_policy")
    monkeypatch.setenv("JIMU_REGISTRY_FACTORY", "missing_for_recovery:factory")
    monkeypatch.setenv(
        "JIMU_OFFLINE_EVIDENCE", str(tmp_path / "missing-after-bind.json")
    )
    recovery = {
        "attempt_digest": bound["attempt_digest"],
        "deployment_digest": digest,
        "unknown_policy": "recapture",
    }
    mismatch = client.put(
        base + "/policy",
        json=recovery
        | {"deployment_digest": active["deployment"]["deployment_digest"]},
    )
    assert (
        mismatch.status_code == 409
        and mismatch.json()["detail"] == "policy_deployment_identity_mismatch"
    )
    restored = client.put(base + "/policy", json=recovery)
    assert restored.status_code == 200, restored.text
    assert restored.json()["policy_status"] == "registered"
    assert restored.json()["trace"] == partial["trace"]
    assert restored.json()["launch_evaluation"] == partial["launch_evaluation"]
    assert client.put(base + "/policy", json=recovery).json() == restored.json()
    with closing(connect(ledger)) as db:
        assert (
            db.execute("SELECT * FROM binding_attempts ORDER BY digest").fetchall()
            == attempts
        )
    with closing(connect(policy)) as db:
        assert db.execute("SELECT count(*) FROM dispositions").fetchone() == (2,)
    assert client.get(base).json()["points"] == [saved.json()]
    assert not dispatch.exists()
