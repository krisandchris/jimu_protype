"""Isolated Stage1 scoring worker. Journal calls at the native system_one boundary."""

import hashlib
import json
import os
import runpy
import sys
from contextlib import redirect_stdout
from importlib import import_module
from pathlib import Path
from typing import Any


def main() -> None:
    log = Path(sys.argv.pop(1))
    root = Path(sys.argv[1])
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("MSO_FLA", "0")
    sys.path[:0] = [str(root), str(root / "OmniJev")]
    with redirect_stdout(sys.stderr):
        model_type = import_module("mso.infer").MSO1
    original = model_type.system_one

    def observed(model: Any, state: dict[str, Any], questions: dict[str, Any]) -> Any:
        with Path(state["images"][0]).open("rb") as image:
            identity = {
                "image_digest": "sha256:"
                + hashlib.file_digest(image, "sha256").hexdigest(),
                "question_ids": sorted(questions),
            }

        def record(phase: str) -> None:
            with log.open("a", encoding="utf-8") as f:
                print(
                    json.dumps(identity | {"phase": phase}, ensure_ascii=False),
                    file=f,
                    flush=True,
                )
                os.fsync(f.fileno())

        record("start")
        try:
            reply = original(model, state, questions)
        except Exception:
            record("failed")
            raise
        record("returned")
        return reply

    model_type.system_one = observed
    runpy.run_path(
        str(Path(__file__).with_name("stage1_worker.py")), run_name="__main__"
    )


if __name__ == "__main__":
    main()
