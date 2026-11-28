"""Exercise the public build, bind and query commands in independent processes."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release_v2
from jimu.contracts import CompiledBundle
from jimu.control_plane import (
    DeclarativeSnapshot,
    ScenarioReleaseSpec,
    seal_declaration,
)
from jimu_host.deployment_registry import (
    BindRecord,
    BuildConfiguration,
    BuildRecord,
    DeploymentApproval,
    DeploymentTrace,
)
from tests.host.deployment_fixture import INPUTS

CLI = "jimu_host.deployment_cli"
LIB = "jimu.control_plane.cli"
FACTORY = "tests.host.deployment_fixture"


class Session:
    def __init__(self, root):
        self.root = root
        self.library = root / "library.sqlite"
        self.registry = root / "registry.sqlite"
        self.log = root / "dispatch.log"
        self.log.touch()

    def json(self, name, data):
        path = self.root / (name + ".json")
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def run(self, name, *args, code=0, module=CLI, db=None, hash_seed="1"):
        command = [
            sys.executable,
            "-m",
            module,
            "--db",
            str(db or (self.registry if module == CLI else self.library)),
            *map(str, args),
        ]
        env = {
            "JIMU_TEST_DISPATCH_LOG": str(self.log),
            "PYTHONHASHSEED": hash_seed,
        }
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            timeout=30,
            env=os.environ | env,
        )
        self.json(
            name + ".command", {"argv": command, "env": env, "exit": result.returncode}
        )
        (self.root / (name + ".stdout")).write_bytes(result.stdout)
        (self.root / (name + ".stderr")).write_bytes(result.stderr)
        assert result.returncode == code, (result.stdout, result.stderr)
        return result.stderr if code else result.stdout

    def issue(self, scene, snapshot):
        assets = self.json(
            scene + ".assets", [a.model_dump(mode="json") for a in snapshot.assets]
        )
        release = self.json(
            scene + ".release", snapshot.release.model_dump(mode="json")
        )
        self.run(scene + ".import", "import", assets, module=LIB)
        ref = self.run(scene + ".publish", "publish", release, module=LIB)
        return self.json(scene + ".ref", json.loads(ref))

    def build(self, name, ref, config, **kwargs):
        return self.run(name, "build", "--library", self.library, ref, config, **kwargs)

    def bind(self, name, build, approval, factory="installed", **kwargs):
        return self.run(
            name,
            "bind",
            build.build_digest,
            approval,
            "--registry",
            f"{FACTORY}:{factory}",
            **kwargs,
        )


@pytest.mark.parametrize("scene", ["mask", "parking"])
def test_exact_build_and_bind_across_processes(tmp_path, scene):
    s = Session(tmp_path)
    snapshot = mask_release()[0] if scene == "mask" else parking_release_v2()
    ref = s.issue(scene, snapshot)
    config = INPUTS / f"{scene}.engineering.json"
    issued = s.build("initial", ref, config)
    build = BuildRecord.model_validate_json(issued)
    assert build.release_ref == snapshot.release.asset_ref
    assert build.configuration == BuildConfiguration.model_validate_json(
        config.read_bytes()
    )
    assert build.configuration.compiler_version == "M3.1/2"
    assert s.build("replay", ref, config) == issued
    fresh = tmp_path / "independent.sqlite"
    assert s.build("independent", ref, config, db=fresh, hash_seed="2026") == issued
    raw = s.run("original.bundle", "export-bundle", build.build_digest)
    assert (
        s.run("independent.bundle", "export-bundle", build.build_digest, db=fresh)
        == raw
    )
    bundle = CompiledBundle.model_validate_json(raw)
    assert bundle.bundle_digest == build.bundle_digest
    assert "sha256:" + hashlib.sha256(raw).hexdigest() == build.bundle_bytes_digest
    assert bundle.source_snapshot_ref == build.release_ref
    assert bundle.n05_plan.steps == []

    # Change one execution input and first show that reusing the revision fails.
    varied = json.loads(config.read_bytes())
    varied["graph_settings"]["execution_config"]["timeout_ms"] += 1
    collision = s.json("conflicting.engineering", varied)
    assert json.loads(s.build("conflict", ref, collision, code=1))["code"] == (
        "configuration_conflict"
    )
    varied["version"] = "2"
    updated = s.json("updated.engineering", varied)
    changed = BuildRecord.model_validate_json(s.build("changed", ref, updated))
    assert changed.release_ref == build.release_ref
    assert changed.configuration.ref != build.configuration.ref
    assert changed.build_digest != build.build_digest
    assert changed.bundle_digest != build.bundle_digest
    assert s.run("historical.bundle", "export-bundle", build.build_digest) == raw

    # Each approval is independent of the bind call and includes both exact locks.
    original_deployment = None
    for label, revision in (("original", build), ("updated", changed)):
        wire = s.run(label + ".approved.bundle", "export-bundle", revision.build_digest)
        candidate = CompiledBundle.model_validate_json(wire)
        approval = DeploymentApproval(
            expected_bundle_digest=candidate.bundle_digest,
            policy_lock=candidate.policy_lock,
        )
        approval_file = s.json(label + ".approval", approval.model_dump(mode="json"))
        receipt = s.bind(label + ".bind", revision, approval_file)
        attempt = BindRecord.model_validate_json(receipt)
        assert attempt.deployment_digest is not None
        assert s.bind(label + ".rebind", revision, approval_file) == receipt
        [trace] = [
            DeploymentTrace.model_validate(item)
            for item in json.loads(
                s.run(label + ".trace", "get-deployment", attempt.deployment_digest)
            )
        ]
        assert trace == DeploymentTrace(binding=attempt, build=revision)
        source_ref = s.json(
            label + ".trace.release", trace.build.release_ref.model_dump()
        )
        published = s.run(label + ".published", "export", source_ref, module=LIB)
        assert (
            json.loads(published)["release"]["content_hash"]
            == build.release_ref.content_hash
        )
        if label == "original":
            original_deployment = attempt.deployment_digest
            failed = s.bind(
                "wrong-renderer", revision, approval_file, "wrong_renderer", code=1
            )
            failure = BindRecord.model_validate_json(failed)
            assert failure.deployment_digest is None
            assert failure.outcome.code == "ENGINEERING_LOCK_MISMATCH"
            assert failure.outcome.issues == ["n04/n04/renderer"]
            trace = DeploymentTrace.model_validate_json(
                s.run("failure.trace", "get-attempt", failure.attempt_digest)
            )
            assert trace.binding == failure
            assert trace.build == build
            bad_approval = approval.model_dump(mode="json")
            bad_approval["expected_bundle_digest"] = "sha256:" + "0" * 64
            bad_file = s.json("wrong-bundle.approval", bad_approval)
            wrong_bundle = BindRecord.model_validate_json(
                s.bind("wrong-bundle", revision, bad_file, code=1)
            )
            assert wrong_bundle.outcome.code == "BUNDLE_DIGEST_MISMATCH"
            wrong_policy = approval.model_dump(mode="json")
            wrong_policy["policy_lock"]["ranking_policy_ref"]["version"] += "-other"
            bad_policy = s.json("wrong-policy.approval", wrong_policy)
            wrong_policy_receipt = BindRecord.model_validate_json(
                s.bind("wrong-policy", revision, bad_policy, code=1)
            )
            assert wrong_policy_receipt.outcome.code == "PROVENANCE_MISMATCH"
        else:
            assert original_deployment != attempt.deployment_digest
    assert (
        s.run("historical.trace", "get-deployment", original_deployment)
        == (tmp_path / "original.trace.stdout").read_bytes()
    )
    assert not s.log.read_bytes()
    next_release = seal_declaration(
        ScenarioReleaseSpec,
        snapshot.release.model_dump(exclude={"content_hash"}) | {"version": "next"},
    )
    next_ref = s.issue(
        "next-release",
        DeclarativeSnapshot(release=next_release, assets=snapshot.assets),
    )
    next_build = BuildRecord.model_validate_json(
        s.build("next-release-build", next_ref, config)
    )
    assert next_build.configuration_ref == build.configuration_ref
    assert next_build.release_ref == next_release.asset_ref
    assert next_build.bundle_digest != build.bundle_digest
    next_bundle = CompiledBundle.model_validate_json(
        s.run("next-release.bundle", "export-bundle", next_build.build_digest)
    )
    next_approval = s.json(
        "next-release.approval",
        {
            "expected_bundle_digest": next_bundle.bundle_digest,
            "policy_lock": next_bundle.policy_lock.model_dump(),
        },
    )
    next_receipt = BindRecord.model_validate_json(
        s.bind("next-release.bind", next_build, next_approval)
    )
    [next_trace] = json.loads(
        s.run("next-release.trace", "get-deployment", next_receipt.deployment_digest)
    )
    assert (
        DeploymentTrace.model_validate(next_trace).build.release_ref
        == next_release.asset_ref
    )
    assert s.build("original-after-next-release", ref, config) == issued
    assert (
        s.run("original-after-next-release.bundle", "export-bundle", build.build_digest)
        == raw
    )
    assert not s.log.read_bytes()
    s.json("dispatch-count", {"unexpected_dispatches": 0})


def test_blocked_compile_rollback_and_concurrent_replay(tmp_path):
    s = Session(tmp_path)
    ref = s.issue("mask", mask_release()[0])
    config = INPUTS / "mask.engineering.json"
    # The compiler, rather than the outer host, diagnoses a missing required slot.
    invalid = json.loads(config.read_bytes())
    invalid["version"] = "blocked"
    invalid["graph_settings"]["bindings"] = [
        b for b in invalid["graph_settings"]["bindings"] if b["stage"] != "n01"
    ]
    bad = s.json("invalid.engineering", invalid)
    blocked = s.build("blocked", ref, bad, code=1)
    record = BuildRecord.model_validate_json(blocked)
    assert record.bundle_digest is None
    assert record.errors[0].code == "invalid_graph_engineering"
    assert s.run("blocked.read", "get-build", record.build_digest) == blocked
    assert (
        json.loads(
            s.run("blocked.export", "export-bundle", record.build_digest, code=1)
        )["code"]
        == "build_blocked"
    )

    with sqlite3.connect(s.registry) as db:
        db.execute("""
            CREATE TRIGGER block_build BEFORE INSERT ON builds
            BEGIN SELECT RAISE(ABORT, 'injected build write failure'); END
        """)
    assert (
        json.loads(s.build("aborted", ref, config, code=1))["code"] == "storage_error"
    )
    with sqlite3.connect(s.registry) as db:
        assert db.execute("SELECT version FROM engineering_revisions").fetchall() == [
            ("blocked",)
        ]
        assert db.execute("SELECT count(*) FROM builds").fetchone() == (1,)
        db.execute("DROP TRIGGER block_build")
    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(s.build, "retry", ref, config)
        two = pool.submit(s.build, "concurrent", ref, config)
        assert one.result() == two.result()
    build = BuildRecord.model_validate_json(one.result())
    bundle = CompiledBundle.model_validate_json(
        s.run("retry.bundle", "export-bundle", build.build_digest)
    )
    approval = s.json(
        "approval",
        {
            "expected_bundle_digest": bundle.bundle_digest,
            "policy_lock": bundle.policy_lock.model_dump(),
        },
    )
    with sqlite3.connect(s.registry) as db:
        db.execute("""
            CREATE TRIGGER block_bind BEFORE INSERT ON binding_attempts
            BEGIN SELECT RAISE(ABORT, 'injected binding write failure'); END
        """)
    assert json.loads(s.bind("aborted.bind", build, approval, code=1))["code"] == (
        "storage_error"
    )
    with sqlite3.connect(s.registry) as db:
        assert db.execute("SELECT count(*) FROM binding_attempts").fetchone() == (0,)
        db.execute("DROP TRIGGER block_bind")
    assert (
        BindRecord.model_validate_json(
            s.bind("retry.bind", build, approval)
        ).deployment_digest
        is not None
    )
    wrong_ref = json.loads(ref.read_bytes())
    wrong_ref["content_hash"] = "sha256:" + "0" * 64
    wrong = s.json("wrong.release", wrong_ref)
    assert json.loads(s.build("wrong.release", wrong, config, code=1))["code"] == (
        "reference_hash_mismatch"
    )
    assert not s.log.read_bytes()


def test_legacy_bundle_remains_queryable_and_runtime_rejects_binding(tmp_path):
    s = Session(tmp_path)
    ref = s.issue("mask", mask_release()[0])
    config = json.loads((INPUTS / "mask.engineering.json").read_bytes())
    config.update(version="legacy", compiler_version="M2.2/1", graph_settings=None)
    legacy_config = s.json("legacy.engineering", config)
    result = s.build("legacy", ref, legacy_config)
    record = BuildRecord.model_validate_json(result)
    raw = s.run("legacy.bundle", "export-bundle", record.build_digest)
    bundle = CompiledBundle.model_validate_json(raw)
    assert bundle.compiler_version == "M2.2/1"
    assert bundle.source_snapshot_ref == record.release_ref
    approval = s.json(
        "approval",
        {
            "expected_bundle_digest": bundle.bundle_digest,
            "policy_lock": bundle.policy_lock.model_dump(),
        },
    )
    attempt = BindRecord.model_validate_json(
        s.bind("legacy.bind", record, approval, code=1)
    )
    assert attempt.outcome.code == "UNSUPPORTED_BUNDLE_VERSION"
    assert s.run("legacy.read", "get-build", record.build_digest) == result
    assert not s.log.read_bytes()
