"""Exercise the stdio process boundary on CPU. Device errors below are reply text."""

import json
import sys

import pytest

from jimu_host.native import (
    NativeExecutionError,
    NativeProcess,
    NativeWorkerUnavailable,
    native_result,
)
from jimu_host.physical import byte_digest

WORKER = """
import json, os, sys
from pathlib import Path

directory = Path(sys.argv[1])
print(json.dumps({"installation": (directory / "revision").read_text()}), flush=True)
for line in sys.stdin:
    packet = json.loads(line)
    identity = packet["dispatch"]
    with (directory / "calls").open("a") as log:
        print(identity[0], os.getpid(), file=log)
    body = packet["input"]
    if body.get("exit"):
        sys.exit(1)
    reply = {"error": body["error"]} if "error" in body else {"result": {"ok": True}}
    print(json.dumps({"dispatch": identity, **reply}), flush=True)
"""


def worker(path):
    (path / "revision").write_text("locked")
    return NativeProcess(
        [sys.executable, "-I", "-c", WORKER, str(path)], restart_after_failure=True
    )


@pytest.mark.parametrize(
    "detail, kind",
    [
        (
            "AcceleratorError: CUDA error: an illegal memory access was encountered",
            "fatal_cuda_context",
        ),
        (
            "OutOfMemoryError: CUDA out of memory. Tried to allocate 188.00 MiB.",
            "resource_exhausted",
        ),
        ("ValueError: different diagnostic", "native_error"),
        (None, None),
    ],
)
def test_failed_native_dispatch_is_retired_once_and_next_image_recovers(
    tmp_path, detail, kind
):
    with worker(tmp_path) as client:
        original = client.process
        if detail is None:
            with pytest.raises(RuntimeError, match="before its physical reply"):
                client.infer("failed-image", b'{"exit":true}')
        else:
            wire = json.dumps({"error": detail}).encode()
            raw = client.infer("failed-image", wire)
            assert json.loads(raw) == {
                "dispatch": ["failed-image", byte_digest(wire)],
                "error": detail,
            }
            with pytest.raises(NativeExecutionError) as error:
                native_result(raw, "failed-image", byte_digest(wire))
            assert str(error.value) == detail and error.value.kind == kind
        assert original.poll() is not None
        for key in ("next-image", "another-image"):
            assert native_result(client.infer(key, b"{}"), key, byte_digest(b"{}")) == {
                "ok": True
            }
        replacement = client.process
        assert replacement.pid != original.pid and replacement.poll() is None
    assert replacement.poll() is not None
    with pytest.raises(RuntimeError, match="closed"):
        client.infer("after-close", b"{}")
    assert (tmp_path / "calls").read_text().splitlines() == [
        f"failed-image {original.pid}",
        f"next-image {replacement.pid}",
        f"another-image {replacement.pid}",
    ]


def test_changed_native_installation_blocks_next_dispatch_after_restart(tmp_path):
    with worker(tmp_path) as client:
        first = client.process
        client.infer("first-image", b'{"error":"worker failed"}')
        (tmp_path / "revision").write_text("different")
        with pytest.raises(NativeWorkerUnavailable, match="installation differs"):
            client.infer("next-image", b"{}")
        assert client.process.poll() is not None
        assert client.ready == {"installation": "locked"}
        assert (tmp_path / "calls").read_text().splitlines() == [
            f"first-image {first.pid}"
        ]
