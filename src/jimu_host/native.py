"""Typed host-side interface to a local ML worker in its own Python environment."""

import subprocess
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, Literal, Protocol, Self

from jimu.contracts.canonical import canonical_bytes

from .physical import byte_digest, read_object


class NativeExecutionError(RuntimeError):
    """The worker returned an error for the verified dispatch."""

    @property
    def kind(self) -> str:
        # The original physical protocol carries "ExceptionType: message".
        name, _, message = str(self).partition(": ")
        if name == "OutOfMemoryError" and message.startswith("CUDA out of memory"):
            return "resource_exhausted"
        if name in {"AcceleratorError", "RuntimeError"} and message.startswith(
            "CUDA error: an illegal memory access was encountered"
        ):
            return "fatal_cuda_context"
        return "native_error"


class NativeWorkerUnavailable(RuntimeError):
    """No healthy process with the bound installation can take the dispatch."""

    failure = "unavailable"


def native_result(raw: bytes, dispatch: str, request_digest: str) -> dict[str, Any]:
    packet = read_object(raw)
    if packet.get("dispatch") != [dispatch, request_digest]:
        raise ValueError("native response belongs to a different dispatch")
    if set(packet) == {"dispatch", "error"} and isinstance(packet["error"], str):
        raise NativeExecutionError(packet["error"])
    if set(packet) != {"dispatch", "result"} or not isinstance(packet["result"], dict):
        raise ValueError("invalid native result envelope")
    return packet["result"]


class NativeClient(Protocol):
    origin: Literal["live", "offline_sample"]
    ready: dict[str, object]

    def infer(self, key: str, raw: bytes) -> bytes: ...


class NativeProcess:
    origin: Literal["live", "offline_sample"] = "live"

    def __init__(
        self,
        cmd: Sequence[str],
        *,
        restart_after_failure: bool = False,
        before_start: Callable[[], None] | None = None,
    ) -> None:
        self._cmd = tuple(cmd)
        self._before_start = before_start
        self._restart_after_failure = restart_after_failure
        self._closed = False
        self._lock = threading.Lock()
        self.ready = self._start()
        self._installation = canonical_bytes(self.ready)

    def _start(self) -> dict[str, object]:
        if self._before_start is not None:
            self._before_start()
        self.process = subprocess.Popen(
            self._cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        try:
            assert self.process.stdout
            ready = read_object(self.process.stdout.readline())
            if set(ready) == {"unavailable"}:
                raise NativeWorkerUnavailable(str(ready["unavailable"]))
            return ready
        except BaseException:
            self._stop_worker()
            raise

    def infer(self, key: str, raw: bytes) -> bytes:
        identity = [key, byte_digest(raw)]
        with self._lock:
            if self._closed:
                raise NativeWorkerUnavailable("native worker is closed")
            try:
                if self._restart_after_failure and self.process.poll() is not None:
                    self._stop_worker()
                    try:
                        ready = self._start()
                    except (OSError, ValueError, RuntimeError) as exc:
                        raise NativeWorkerUnavailable(
                            f"native worker restart failed: {exc}"
                        ) from exc
                    if canonical_bytes(ready) != self._installation:
                        raise NativeWorkerUnavailable(
                            "restarted native worker installation differs"
                        )
                assert self.process.stdin and self.process.stdout
                self.process.stdin.write(
                    canonical_bytes({"dispatch": identity, "input": read_object(raw)})
                    + b"\n"
                )
                self.process.stdin.flush()
                data = self.process.stdout.readline()
                if not data:
                    raise RuntimeError("native worker exited before its physical reply")
                reply = read_object(data)
                if reply.get("dispatch") != identity:
                    raise ValueError("native dispatch mismatch")
            except (OSError, ValueError, RuntimeError):
                if self._restart_after_failure:
                    self._stop_worker()
                raise
            if self._restart_after_failure and "error" in reply:
                # Keep the raw failure for this dispatch. The next call gets a new PID.
                self._stop_worker()
            return data

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._stop_worker()

    def _stop_worker(self) -> None:
        if self.process.stdin:
            try:
                self.process.stdin.close()
            except BrokenPipeError:
                pass  # The child already closed its end of the pipe.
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
        super().__init__(cmd, restart_after_failure=role == "n06")
