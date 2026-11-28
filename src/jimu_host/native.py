"""Typed host-side interface to a local ML worker in its own Python environment."""

import subprocess
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal, Protocol, Self

from jimu.contracts.canonical import canonical_bytes

from .physical import byte_digest, read_object


def native_result(raw: bytes, dispatch: str, request_digest: str) -> dict[str, Any]:
    packet = read_object(raw)
    if packet.get("dispatch") != [dispatch, request_digest]:
        raise ValueError("native response belongs to a different dispatch")
    if set(packet) == {"dispatch", "error"} and isinstance(packet["error"], str):
        raise RuntimeError(packet["error"])
    if set(packet) != {"dispatch", "result"} or not isinstance(packet["result"], dict):
        raise ValueError("invalid native result envelope")
    return packet["result"]


class NativeClient(Protocol):
    origin: Literal["live", "offline_sample"]
    ready: dict[str, object]

    def infer(self, key: str, raw: bytes) -> bytes: ...


class NativeProcess:
    origin: Literal["live", "offline_sample"] = "live"

    def __init__(self, cmd: Sequence[str]) -> None:
        self.process = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        self._lock = threading.Lock()
        try:
            assert self.process.stdout
            self.ready: dict[str, object] = read_object(self.process.stdout.readline())
        except BaseException:
            self.close()
            raise

    def infer(self, key: str, raw: bytes) -> bytes:
        identity = [key, byte_digest(raw)]
        with self._lock:
            assert self.process.stdin and self.process.stdout
            self.process.stdin.write(
                canonical_bytes({"dispatch": identity, "input": read_object(raw)})
                + b"\n"
            )
            self.process.stdin.flush()
            data = self.process.stdout.readline()
        if not data:
            raise RuntimeError(
                "Stage1 worker exited before returning its physical reply"
            )
        reply = read_object(data)
        if reply.get("dispatch") != identity:
            raise ValueError("Stage1 dispatch mismatch")
        return data

    def close(self) -> None:
        if self.process.stdin:
            self.process.stdin.close()
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            try:
                self.process.wait(10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        finally:
            if self.process.stdout:
                self.process.stdout.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class Stage1Process(NativeProcess):
    def __init__(
        self,
        python: Path,
        root: Path,
        role: Literal["n02", "n06"],
        checkpoint: Path,
        base: Path,
        calibration: Path,
    ) -> None:
        cmd: Sequence[str] = [
            str(python),
            "-I",
            str(Path(__file__).with_name("stage1_worker.py")),
            str(root.resolve()),
            role,
            str(checkpoint.resolve()),
            str(base.resolve()),
            str(calibration.resolve()),
        ]
        super().__init__(cmd)
