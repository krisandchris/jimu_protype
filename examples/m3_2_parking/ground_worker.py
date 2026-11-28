"""Run in the pinned upstream native Python environment, outside the platform.

Arguments are source checkout, prepared base view and DLM checkpoint.
Stdin and stdout carry one JSON record per line. Model diagnostics go to stderr.
"""

import base64
import hashlib
import json
import os
import sys
from contextlib import redirect_stdout
from pathlib import Path
from subprocess import CalledProcessError, check_output, run
from tempfile import TemporaryDirectory


def load_engine(source, base, weights):
    os.environ.update(
        BASE_MODEL=str(base),
        DLM_CHECKPOINT=str(weights),
        DLM_QWEN3_ATTN_IMPLEMENTATION="sdpa",
        DLM_INFERENCE_MODE="speculative",
        DLM_INFERENCE_BLOCK_SIZE="32",
        DLM_MAX_NEW_TOKENS_CAP="8192",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        TORCHINDUCTOR_COMPILE_THREADS="1",
    )
    sys.path[:0] = [str(source / "vendor/transformers/src"), str(source)]
    import torch
    from infer.dlm import qwen3_openai_server as q
    from transformers import AutoConfig, AutoModelForCausalLM
    from transformers.dynamic_module_utils import get_class_from_dynamic_module

    torch.set_num_threads(4)
    # The empty DLM-named subclass hides the publisher's explicit parent constructor
    # in Transformers 5.7. Restore its config (same architecture, weights and vocab).
    cfg = AutoConfig.from_pretrained(base, trust_remote_code=True)
    if getattr(cfg, "auto_map", None) is None:
        type(cfg).__init__ = type(cfg).__base__.__init__
    cfg = AutoConfig.from_pretrained(base, trust_remote_code=True)
    assert cfg.auto_map == json.loads((base / "config.json").read_bytes())["auto_map"]
    native = get_class_from_dynamic_module(
        cfg.auto_map["AutoModelForCausalLM"], base, local_files_only=True
    )
    if native.config_class is not type(cfg):
        raise ValueError("unrecognized native config")
    AutoModelForCausalLM.register(type(cfg), native, exist_ok=True)
    q.load_qwen3_model()
    s = q.server
    s.backend._prepare_inputs = q.prepare_qwen3_request
    s._ENGINE = s.DLMInferenceEngine(s.backend._MODEL)
    return s


def file_digest(path):
    with path.open("rb") as handle:
        return "sha256:" + hashlib.file_digest(handle, "sha256").hexdigest()


def verify_model_root(root, files):
    # The native loaders discover optional files/subdirectories before applying
    # defaults. An extra processor config or template can change inference.
    inert = {
        ".git",
        ".gitattributes",
        ".cache",
        "assets",
        "LICENSE",
        "LICENSE-Apache-2.0",
        "LICENSE-Kimi-K3",
        "README.md",
        "checksums.sha256",
        "requirements.txt",
    }
    extras = sorted(
        item.name
        for item in root.iterdir()
        if item.name not in files and item.name not in inert
    )
    if extras:
        raise ValueError(f"unregistered model input in {root.name}: {extras}")
    for name, expected in sorted(files.items()):
        if file_digest(root / name) != expected:
            raise ValueError(f"load input digest mismatch: {root.name}/{name}")


def verify_load_inputs(source, base, weights, manifest_path, expected_digest):
    raw = manifest_path.read_bytes()
    if "sha256:" + hashlib.sha256(raw).hexdigest() != expected_digest:
        raise ValueError("ground load manifest digest mismatch")
    spec = json.loads(raw)
    if spec["schema_version"] != "groundanything-load/1":
        raise ValueError("unexpected ground load manifest version")
    revision = check_output(
        ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != spec["source_revision"]:
        raise ValueError("ground engine checkout mismatch")
    sections = ["infer", "models", "grounding_anything", "third_party"]
    run(
        ["git", "-C", str(source), "diff", "--quiet", "HEAD", "--", *sections],
        check=True,
    )
    extras = check_output(
        [
            "git",
            "-C",
            str(source),
            "ls-files",
            "--others",
            "--exclude-standard",
            "--",
            *sections,
        ],
        text=True,
    )
    if extras:
        raise ValueError("unexpected files in the locked ground engine")
    for name, expected in spec["source"].items():
        if file_digest(source / name) != expected:
            raise ValueError(f"ground engine source mismatch: {name}")
    if file_digest(Path(__file__)) != spec["worker_sha256"]:
        raise ValueError("ground worker implementation differs")
    for root, role in ((base, "base"), (weights, "checkpoint")):
        verify_model_root(root, spec[role])
    return spec


def main():
    if len(sys.argv) != 6:
        print(
            json.dumps({"unavailable": "missing ground deployment load lock"}),
            flush=True,
        )
        return
    source, base, weights, manifest_path = (
        Path(arg).resolve() for arg in sys.argv[1:5]
    )
    expected_digest = sys.argv[5]
    # A fresh dynamic-module cache prevents reuse of a previously imported
    # processor or model implementation from another deployment.
    with TemporaryDirectory(prefix="jimu-ground-modules-") as cache:
        os.environ["HF_MODULES_CACHE"] = cache
        try:
            spec = verify_load_inputs(
                source, base, weights, manifest_path, expected_digest
            )
            with redirect_stdout(sys.stderr):
                server = load_engine(source, base, weights)
                import torch
                from grounding_anything.protocol import parse_dense_bbox_prompt
                from infer.dlm.qwen3_openai_server import _TRANSFORMERS_REVISION
            if _TRANSFORMERS_REVISION != spec["transformers_revision"]:
                raise ValueError("ground Transformers source differs")
            if str(torch.__version__) != spec["torch_version"]:
                raise ValueError("ground Torch version differs")
        except (
            ValueError,
            OSError,
            KeyError,
            ImportError,
            RuntimeError,
            CalledProcessError,
        ) as exc:
            print(
                json.dumps({"unavailable": f"{type(exc).__name__}: {exc}"}), flush=True
            )
            return
        ref = spec["checkpoint"]["model.safetensors"]
        print(
            json.dumps(
                {
                    "model_hash": ref,
                    "parser_hash": spec["source"]["grounding_anything/protocol.py"],
                    "source_revision": spec["source_revision"],
                    "transformers_revision": _TRANSFORMERS_REVISION,
                    "torch_version": str(torch.__version__),
                    "dtype": "bfloat16",
                    "decoding": "speculative",
                    "engine": "native-qwen3-dlm/reference",
                    "worker_sha256": spec["worker_sha256"].removeprefix("sha256:"),
                    "load_manifest_digest": expected_digest,
                }
            ),
            flush=True,
        )
        serve(server, torch, parse_dense_bbox_prompt, ref)


def serve(server, torch, parse_dense_bbox_prompt, ref):
    for line in sys.stdin:
        packet = json.loads(line)
        try:
            req = packet["input"]
            raw = base64.b64decode(req["image_base64"], validate=True)
            if (
                req["image_digest"] != "sha256:" + hashlib.sha256(raw).hexdigest()
                or req["model"]["content_hash"] != ref
                or req["decoder"] != "speculative"
                or req["temperature"] != 0
                or req["max_tokens"] != 4096
                or req["skip_special_tokens"]
                or req["spaces_between_special_tokens"]
            ):
                raise ValueError("GAM request does not match locked codec")
            parse_dense_bbox_prompt(req["prompt"])
            messages = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/png;base64," + req["image_base64"]
                            },
                        },
                        {"type": "text", "text": req["prompt"]},
                    ],
                }
            ]
            with redirect_stdout(sys.stderr), torch.inference_mode():
                raw_text, stats = server.run_inference(
                    messages, 4096, temperature=0.0, decoding="speculative"
                )
            result = {
                "dispatch": packet["dispatch"],
                "result": {
                    "raw_output": raw_text,
                    "finish_reason": stats["finish_reason"],
                    "stats": stats,
                },
            }
        except Exception as exc:
            result = {
                "dispatch": packet["dispatch"],
                "error": type(exc).__name__ + ": " + str(exc),
            }
        print(json.dumps(result, ensure_ascii=False, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
