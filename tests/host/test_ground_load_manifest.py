"""Exercise the real load verifier and stdio lifecycle with tiny CPU fixtures."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from examples.m3_2_parking import ground_worker
from jimu_host.grounding_adapter import (
    GROUND_LOAD_MANIFEST_DIGEST,
    _attested_process,
    open_ground_worker,
)
from jimu_host.native import NativeWorkerUnavailable, native_result
from jimu_host.physical import byte_digest

WORKER = Path(ground_worker.__file__)
CPU = """
import json, sys, importlib.util
from pathlib import Path
worker, root, manifest = map(Path,sys.argv[1:4])
pin = sys.argv[4]
spec = importlib.util.spec_from_file_location("ground_worker",worker)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
try:
    module.verify_load_inputs(root/"source",root/"base",root/"checkpoint",manifest,pin)
except Exception as exc:
    print(json.dumps({"unavailable":str(exc)}),flush=True)
    sys.exit()
print(json.dumps({"load_manifest_digest":pin}),flush=True)
for line in sys.stdin:
    packet=json.loads(line)
    with (root/"calls").open("a") as f:
        print(packet["dispatch"][0],file=f)
    body = ({"error":"retire"} if packet["input"].get("retire") else
            {"result":{"accepted":True}})
    print(json.dumps({"dispatch":packet["dispatch"],**body}),flush=True)
"""


@pytest.fixture
def deployment(tmp_path):
    files = (
        "preprocessor_config.json",
        "chat_template.jinja",
        "processing.py",
        "config.json",
        "tokenizer.json",
        "model.safetensors",
    )
    layers = {}
    for role in ("base", "checkpoint"):
        root = tmp_path / role
        root.mkdir()
        layers[role] = {}
        for name in files:
            data = (role + "/" + name).encode()
            (root / name).write_bytes(data)
            layers[role][name] = byte_digest(data)
    source = tmp_path / "source"
    (source / "infer").mkdir(parents=True)
    (source / "infer/loader.py").write_text("# fixture loader\n")

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", str(source), *args], text=True
        ).strip()

    git("init", "--quiet")
    git("add", "infer/loader.py")
    git(
        "-c",
        "user.name=fixture",
        "-c",
        "user.email=f@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "fixture",
    )
    manifest = tmp_path / "approved.json"
    manifest.write_text(
        json.dumps(
            dict(
                schema_version="groundanything-load/1",
                source_revision=git("rev-parse", "HEAD"),
                source={
                    "infer/loader.py": byte_digest(
                        (source / "infer/loader.py").read_bytes()
                    )
                },
                worker_sha256=byte_digest(WORKER.read_bytes()),
                **layers,
            )
        )
    )
    expected = byte_digest(manifest.read_bytes())

    def start():
        return _attested_process(
            [sys.executable, "-I", "-c", CPU, str(WORKER), str(tmp_path)],
            WORKER,
            manifest,
            expected,
        )

    return start


@pytest.mark.parametrize(
    "name",
    [
        "base/preprocessor_config.json",
        "base/chat_template.jinja",
        "base/config.json",
        "base/processing.py",
        "base/model.safetensors",
        "checkpoint/tokenizer.json",
        "checkpoint/model.safetensors",
        "source/infer/loader.py",
        "approved.json",
        "base/processor_config.json",
    ],
)
def test_mismatched_initial_load_is_unavailable_without_inference(
    tmp_path, deployment, name
):
    path = tmp_path / name
    path.write_bytes(b"changed input")
    with pytest.raises(NativeWorkerUnavailable) as exc:
        deployment()
    assert exc.value.failure == "unavailable"
    assert not (tmp_path / "calls").exists()


def test_restarts_reverify_effective_template_then_recover_without_replaying(
    tmp_path, deployment
):
    with deployment() as client:
        assert client.ready["load_manifest_digest"] == byte_digest(
            (tmp_path / "approved.json").read_bytes()
        )
        assert native_result(
            client.infer("normal", b"{}"), "normal", byte_digest(b"{}")
        ) == {"accepted": True}
        assert (
            json.loads(client.infer("retire", b'{"retire":true}'))["error"] == "retire"
        )
        template = tmp_path / "base/chat_template.jinja"
        approved = template.read_bytes()
        template.write_bytes(b"new template, identical checkpoint")
        with pytest.raises(NativeWorkerUnavailable, match="chat_template") as exc:
            client.infer("mismatch", b"{}")
        assert exc.value.failure == "unavailable"
        assert (tmp_path / "calls").read_text().splitlines() == ["normal", "retire"]
        template.write_bytes(approved)
        assert native_result(
            client.infer("healthy", b"{}"), "healthy", byte_digest(b"{}")
        ) == {"accepted": True}
    assert (tmp_path / "calls").read_text().splitlines() == [
        "normal",
        "retire",
        "healthy",
    ]


def test_installer_checks_independent_production_pin_and_launcher_before_start(
    tmp_path,
):
    installed = WORKER.parent / "reference/n03_load_manifest.json"
    assert byte_digest(installed.read_bytes()) == GROUND_LOAD_MANIFEST_DIGEST
    spec = json.loads(installed.read_bytes())
    assert byte_digest(WORKER.read_bytes()) == spec["worker_sha256"]
    for tree in ("base", "checkpoint"):
        assert {
            "chat_template.jinja",
            "preprocessor_config.json",
            "processing_groundinganything.py",
            "tokenizer.json",
            "model.safetensors",
            "config.json",
        } <= spec[tree].keys()
    assert spec["base"]["config.json"] != spec["checkpoint"]["config.json"]
    assert spec["base"]["model.safetensors"] != spec["checkpoint"]["model.safetensors"]
    worker = tmp_path / "ground_worker.py"
    worker.write_text("raise AssertionError('unapproved worker was started')")
    manifest = tmp_path / "reference/n03_load_manifest.json"
    manifest.parent.mkdir()
    manifest.write_bytes(installed.read_bytes())
    for reseal in (False, True):
        if reseal:
            manifest.write_text(
                json.dumps(spec | {"worker_sha256": byte_digest(worker.read_bytes())})
            )
        with pytest.raises(
            NativeWorkerUnavailable, match="manifest digest|worker implementation"
        ):
            open_ground_worker(
                Path(sys.executable), worker, tmp_path, tmp_path, tmp_path
            )
