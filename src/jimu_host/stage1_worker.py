"""Long-lived local Stage1 worker. Run with its own Python/Torch environment."""

import base64
import hashlib
import json
import os
import sys
import tempfile
from contextlib import redirect_stdout
from importlib import import_module
from pathlib import Path
from typing import Any


def main() -> None:
    stage, role = Path(sys.argv[1]), sys.argv[2]
    checkpoint, base, calibration = map(Path, sys.argv[3:6])
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    os.environ.setdefault("MSO_FLA", "0")
    sys.path[:0] = [str(stage), str(stage / "OmniJev")]
    with redirect_stdout(sys.stderr):
        model: Any
        if role == "n02":
            model = import_module("router").Router(checkpoint, base, calibration)
            cal = getattr(model, "calibration")
            ready = {
                "model_id": model.model.model_id,
                "checkpoint_version": checkpoint.parent.name + "/" + checkpoint.name,
                "policy_hash": cal["policy_hash"],
                "policy_version": import_module("router.policy").VERSION,
                "calibration_digest": "sha256:"
                + hashlib.sha256(calibration.read_bytes()).hexdigest(),
                "margin": cal["margin"],
                "gates": {
                    key.removeprefix("presence."): val
                    for key, val in cal["gates"].items()
                    if key.startswith("presence.")
                },
            }
        elif role == "n06":
            model = import_module("mso.infer").MSO1(str(checkpoint), str(base))
            files = {}
            for name, root in (("base", base), ("adapter", checkpoint)):
                for path in sorted(root.iterdir()):
                    if path.suffix in {
                        ".safetensors",
                        ".pt",
                        ".json",
                        ".jinja",
                        ".txt",
                    }:
                        with path.open("rb") as f:
                            files[name + "/" + path.name] = hashlib.file_digest(
                                f, "sha256"
                            ).hexdigest()
            ready = {
                "role": "n06",
                "native_api": "MSO1.system_one",
                "files": files,
                "torch": str(import_module("torch").__version__),
                "transformers": str(import_module("transformers").__version__),
            }
        else:
            raise ValueError("unsupported Stage1 worker role")
    print(json.dumps(ready, separators=(",", ":")), flush=True)
    for line in sys.stdin:
        msg = json.loads(line)
        try:
            image = base64.b64decode(msg["input"]["image_base64"], validate=True)
            if hashlib.sha256(image).hexdigest() != msg["input"][
                "image_digest"
            ].removeprefix("sha256:"):
                raise ValueError("image content mismatch")
            with (
                tempfile.NamedTemporaryFile(suffix=".png") as file,
                redirect_stdout(sys.stderr),
            ):
                file.write(image)
                file.flush()
                if role == "n02":
                    result = model.route(file.name, fixed=False)
                else:
                    torch = import_module("torch")
                    with torch.inference_mode():
                        result = model.system_one(
                            {"images": [file.name]}, msg["input"]["questions"]
                        )
                    # Return idle allocator blocks before N03 runs on the next image.
                    if torch.cuda.is_initialized():
                        torch.cuda.empty_cache()
            reply = {"dispatch": msg["dispatch"], "result": result}
        except Exception as exc:
            reply = {
                "dispatch": msg["dispatch"],
                "error": type(exc).__name__ + ": " + str(exc),
            }
        print(
            json.dumps(
                reply, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
