"""Cross-process public host tests. No GPU or network provider is invoked."""

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest

from jimu.contracts import (
    AdapterFailure,
    GroundingCandidates,
    GroundingReply,
    ImageQualityAssessment,
    QualityReply,
)
from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane import AssetLibrary
from jimu.runtime import delivery, judgment
from jimu.runtime.adapters import AdapterRegistry, InstalledSlot
from jimu_host.deployment_registry import DeploymentApproval, DeploymentRegistry
from jimu_host.execution_archive import PersistentExecutionArchive
from jimu_host.execution_cli import main
from tests.host.test_n02_selection import JointPropositions
from tests.host.test_n02_task import task_host

SAMPLE = Path("examples/m3_2_parking/images/parking.png")
MODULE = "tests.host.test_execution_tasks"


class Counted:
    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        method = getattr(self.inner, name)
        if name not in {"assess", "select", "ground", "observe", "invoke", "execute"}:
            return method

        async def call(request):
            stage = request.key.stage
            with Path(os.environ["JIMU_EXECUTION_TEST_COUNTS"]).open("a") as stream:
                stream.write(stage + "\n")
            if (
                os.environ.get("JIMU_EXECUTION_TEST_FAULT") == "external"
                and stage == "n02"
            ):
                os._exit(73)
            return await method(request)

        return call


@contextmanager
def installed(bundle, physical, _image):
    host, _, _ = task_host(physical.root, scorer=JointPropositions(0.8, 0.8))
    assert host.bundle == bundle
    fault = os.environ.get("JIMU_EXECUTION_TEST_FAULT")
    if fault == "before":
        os._exit(73)
    if fault == "quality-reject":
        host.override["n01"] = lambda req, _: QualityReply(
            key=req.key,
            quality=ImageQualityAssessment(
                status="rejected",
                reasons=["test"],
                width=1,
                height=1,
                usable_area_ratio=0.1,
                blur=0.0,
                occlusion_ratio=0.0,
            ),
        )
    if fault == "quality-error":
        host.override["n01"] = lambda req, _: AdapterFailure(
            key=req.key,
            failure="unavailable",
            retryable=False,
        )
    if fault == "clean":
        host.override["n03"] = lambda req, _: GroundingReply(
            key=req.key,
            grounding=GroundingCandidates(
                image_execution_id=req.key.image_execution_id, rows=[]
            ),
        )
    if fault == "ground-error":
        host.override["n03"] = lambda req, _: AdapterFailure(
            key=req.key,
            failure="unavailable",
            retryable=False,
        )
    registry = host.registry
    yield AdapterRegistry(
        registry.registry_id,
        registry.revision,
        [
            InstalledSlot(
                row.descriptor.model_copy(
                    update={"model_binding_ref": row.descriptor.adapter_ref}
                )
                if fault == "installation" and row.descriptor.stage == "n02"
                else row.descriptor,
                Counted(row.adapter)
                if row.descriptor.stage != "condition"
                else row.adapter,
                row.renderer,
            )
            for row in registry.slots.values()
        ],
    )


def _install_fault(fault):
    archive = PersistentExecutionArchive
    start_claim = archive.claim_execution
    start_seal = archive.save_recovery_point
    start_ast = archive.put_ast
    publish = archive.seal_delivery
    ast_eval = delivery.evaluate_target_ast
    n06_parse = judgment.validate_n06_output

    def record(event):
        output = Path(os.environ["JIMU_EXECUTION_TEST_COUNTS"] + ".internal")
        with output.open("a") as stream:
            stream.write(event + "\n")

    def evaluate(*args, **kwargs):
        record("ast_evaluate")
        return ast_eval(*args, **kwargs)

    def parse(*args, **kwargs):
        record("n06_parse")
        return n06_parse(*args, **kwargs)

    async def claim(self, execution_id, request_digest):
        result = await start_claim(self, execution_id, request_digest)
        if fault == "after-claim":
            os._exit(73)
        return result

    async def seal(self, value, checkpoint):
        if fault == "seal-rollback":
            # Exercise an uncommitted seal followed by an abrupt process exit.
            with self.transaction(write=True) as db:
                self._save_seal(db, value)
                os._exit(73)
        await start_seal(self, value, checkpoint)
        if fault == "seal":
            os._exit(73)

    async def ast(self, key, row):
        record("ast_put/" + key[1])
        if fault == "ast-write" and key[1] == "O1":
            raise OSError("controlled failure before AST write")
        receipt = await start_ast(self, key, row)
        if fault == "ast-receipt" and key[1] == "O1":
            raise OSError("controlled lost AST acknowledgement")
        return receipt

    async def published(self, marker, result):
        await publish(self, marker, result)
        if fault == "published":
            os._exit(73)

    delivery.evaluate_target_ast = evaluate
    judgment.validate_n06_output = parse
    archive.claim_execution = claim
    archive.save_recovery_point = seal
    archive.put_ast = ast
    archive.seal_delivery = published


@pytest.fixture
def registered(tmp_path):
    sources = []
    host, _, _ = task_host(
        tmp_path / "configure",
        scorer=JointPropositions(0.8, 0.8),
        build_sources=sources,
    )
    release, config = sources
    library = AssetLibrary(tmp_path / "library.sqlite")
    library.import_json(canonical_bytes(release.assets))
    release_ref = library.publish_json(canonical_bytes(release.release))
    ledger = DeploymentRegistry(tmp_path / "ledger.sqlite")
    builds = []
    for suffix in ("primary", "equivalent"):
        variant = config.model_copy(update={"version": suffix})
        build = ledger.build(library, release_ref, variant)
        record = ledger.bind(
            build.build_digest,
            DeploymentApproval(
                expected_bundle_digest=host.bundle.bundle_digest,
                policy_lock=host.bundle.policy_lock,
            ),
            host.registry,
        )
        assert record.outcome == host.bound
        builds.append(build.build_digest)
    return Harness(tmp_path, host.bound.deployment_digest, builds)


class Harness:
    def __init__(self, root, deployment, builds):
        self.root = root
        self.deployment = deployment
        self.builds = builds
        self.log = root / "calls"
        self.log.touch()
        self._index = 0

    def start(self, command, execution, *options, fault=""):
        argv = [
            sys.executable,
            "-m",
            MODULE,
            "--archive",
            str(self.root / "archive"),
            command,
            "--execution-id",
            execution,
        ]
        if command == "run":
            argv.extend(
                [
                    "--deployment",
                    self.deployment,
                    "--ledger",
                    str(self.root / "ledger.sqlite"),
                    "--installer",
                    MODULE + ":installed",
                    "--image",
                    str(SAMPLE),
                    "--image-ref",
                    "approved/parking",
                ]
            )
        argv.extend(options)
        self._index += 1
        prefix = self.root / f"command-{self._index:02}"
        prefix.with_suffix(".json").write_bytes(
            canonical_bytes({"argv": argv, "fault": fault})
        )
        return subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=os.environ
            | {
                "JIMU_EXECUTION_TEST_COUNTS": str(self.log),
                "JIMU_EXECUTION_TEST_FAULT": fault,
            },
        ), prefix

    def finish(self, handle, exit_code=0):
        process, prefix = handle
        out, err = process.communicate(timeout=45)
        prefix.with_suffix(".stdout").write_bytes(out)
        prefix.with_suffix(".stderr").write_bytes(err)
        assert process.returncode == exit_code, (out, err)
        return out if not exit_code else err

    def cli(self, *args, exit_code=0, **kw):
        return self.finish(self.start(*args, **kw), exit_code)

    def calls(self):
        return self.log.read_text().splitlines()

    def internal_calls(self):
        return self.log.with_suffix(".internal").read_text().splitlines()

    def view(self, execution):
        return json.loads(self.cli("show", execution))


def test_concurrent_replay_modes_and_wire_scope(registered):
    h = registered
    a = h.start("run", "same")
    b = h.start("run", "same", "--n02-mode", "subject")
    assert h.finish(a) == h.finish(b)
    assert h.calls() == ["n01", "n02", "n03", "n04", "n06"]
    view = h.view("same")
    assert view["state"] == "completed"
    assert len(view["admission"]["sources"]) == 2
    assert view["result"]["archive"]["n01_context"]["n02_mode"] == "subject"
    assert view["result"]["archive"]["n05"]["entries"] == []
    assert (
        json.loads(
            h.cli(
                "run",
                "same",
                "--n02-mode",
                "rule_probability",
                exit_code=1,
            )
        )["code"]
        == "EXECUTION_ID_CONFLICT"
    )
    assert (
        json.loads(
            h.cli(
                "run",
                "same",
                "--image",
                "examples/m3_2_parking/images/empty-sidewalk.png",
                exit_code=1,
            )
        )["code"]
        == "EXECUTION_ID_CONFLICT"
    )
    assert len(h.calls()) == 5
    h.cli("run", "joint", "--n02-mode", "rule_probability", "--build", h.builds[1])
    enhanced = h.view("joint")
    assert len(enhanced["admission"]["sources"]) == 1
    assert enhanced["admission"]["sources"][0]["build"]["build_digest"] == h.builds[1]
    assert enhanced["result"]["archive"]["matched"]["mode"] == "rule_probability"
    assert h.calls() == ["n01", "n02", "n03", "n04", "n06"] * 2
    assert len(view["ast"]) == len(view["result"]["archive"]["receipts"]) == 2
    ref = view["physical"][0]["response_digest"]
    assert h.cli("wire", "same", ref)
    assert (
        json.loads(h.cli("wire", "joint", ref, exit_code=1))["code"]
        == "WIRE_NOT_REFERENCED"
    )
    scope = PersistentExecutionArchive(h.root / "archive", "same")
    stray = scope.put_wire(b"not referenced")
    assert (
        json.loads(h.cli("wire", "same", stray, exit_code=1))["code"]
        == "WIRE_NOT_REFERENCED"
    )
    assert (
        json.loads(
            h.cli(
                "run",
                "wrong-build",
                "--build",
                "sha256:" + "0" * 64,
                exit_code=1,
            )
        )["code"]
        == "BUILD_NOT_IN_DEPLOYMENT"
    )


@pytest.mark.parametrize("fault", ["seal", "ast-write", "ast-receipt", "published"])
def test_exact_recovery_in_a_new_process(registered, fault):
    h = registered
    interrupted = h.cli(
        "run",
        "recover",
        "--n02-mode",
        "rule_probability",
        fault=fault,
        exit_code=73 if fault in ("seal", "published") else 0,
    )
    if fault.startswith("ast"):
        assert json.loads(interrupted)["code"] == "ARCHIVE_WRITE_FAILED"
    before = h.view("recover")
    assert before["state"] == (
        "completed" if fault == "published" else "delivery_pending"
    )
    assert len(before["ast"]) == (1 if fault.startswith("ast") else 2)
    original_calls = h.calls()
    assert original_calls == ["n01", "n02", "n03", "n04", "n06"]
    original_internal = h.internal_calls()
    assert original_internal.count("ast_evaluate") == 2
    assert original_internal.count("n06_parse") == 1
    final = h.cli("run", "recover", "--n02-mode", "rule_probability")
    assert final == h.cli(
        "run", "recover", "--n02-mode", "rule_probability", fault="before"
    )
    assert h.calls() == original_calls
    assert h.internal_calls() == original_internal + (
        ["ast_put/O1"] if fault == "ast-write" else []
    )
    after = h.view("recover")
    assert after["state"] == "completed" and len(after["ast"]) == 2
    assert before["seal"] == after["seal"]


@pytest.mark.parametrize("fault", ["external", "seal-rollback"])
def test_unproven_external_work_is_never_reissued(registered, fault):
    h = registered
    h.cli("run", "lost", fault=fault, exit_code=73)
    view = h.view("lost")
    assert view["seal"] is None and view["recovery_ref"] is None
    assert view["state"] == "external_completion_unproven"
    prior = h.calls()
    assert len(prior) == (2 if fault == "external" else 5)
    assert (
        json.loads(
            h.cli(
                "run",
                "lost",
                exit_code=1,
            )
        )["code"]
        == "EXTERNAL_COMPLETION_UNPROVEN"
    )
    assert h.calls() == prior


def test_safe_takeover_and_quality_terminal_states(registered):
    h = registered
    h.cli("run", "takeover", fault="after-claim", exit_code=73)
    assert h.view("takeover")["state"] == "awaiting_dispatch"
    assert h.calls() == []
    rejected = h.cli("run", "takeover", fault="quality-reject")
    assert json.loads(rejected)["status"] == "rejected"
    assert h.cli("run", "takeover", fault="before") == rejected
    failed = h.cli("run", "quality-failure", fault="quality-error")
    assert json.loads(failed)["kind"] == "n01_technical_failure"
    assert h.cli("run", "quality-failure", fault="before") == failed
    assert h.calls() == ["n01", "n01"]
    refused = json.loads(h.cli("run", "installation", fault="installation"))
    assert refused["code"] == "ENGINEERING_LOCK_MISMATCH"
    assert h.calls() == ["n01", "n01"]


def test_empty_grounding_and_grounding_failure_remain_distinct(registered):
    h = registered
    clean = json.loads(h.cli("run", "empty", fault="clean"))
    failed = json.loads(h.cli("run", "ground-failure", fault="ground-error"))
    assert clean["execution_outcome"] == "clean_frame"
    assert clean["target_count"] == clean["rule_evaluation_count"] == 0
    assert failed["failure_code"] == "n03_failed"
    assert h.calls() == ["n01", "n02", "n03"] * 2


def test_broken_publication_is_refused(registered):
    h = registered
    h.cli("run", "corrupt")
    store = PersistentExecutionArchive(h.root / "archive", "corrupt")
    view = h.view("corrupt")
    wire = view["seal"]["n06_raw_response_ref"]
    if wire is not None:
        (store.physical.root / "blobs" / wire[7:]).write_bytes(b"tampered")
    else:
        with store.transaction(write=True) as db:
            db.execute("DELETE FROM records WHERE kind='published_body'")
    h.cli("show", "corrupt", exit_code=1)
    assert h.calls() == ["n01", "n02", "n03", "n04", "n06"]


if __name__ == "__main__":
    _install_fault(os.environ.get("JIMU_EXECUTION_TEST_FAULT"))
    raise SystemExit(main())
