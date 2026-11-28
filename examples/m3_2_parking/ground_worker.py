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


def main():
    source, base, weights = map(lambda v: Path(v).resolve(), sys.argv[1:4])
    with redirect_stdout(sys.stderr):
        from subprocess import check_output, run

        revision = check_output(
            ["git", "-C", str(source), "rev-parse", "HEAD"], text=True
        ).strip()
        run(
            [
                "git",
                "-C",
                str(source),
                "diff",
                "--exit-code",
                "HEAD",
                "--",
                "infer",
                "models",
                "grounding_anything",
                "third_party",
            ],
            check=True,
        )

        run(["sha256sum", "--quiet", "-c", "checksums.sha256"], cwd=weights, check=True)
        locks = {
            name.lstrip("*"): sha
            for sha, name in (
                s.split(None, 1)
                for s in (weights / "checksums.sha256").read_text().splitlines()
            )
        }
        ref = "sha256:" + locks["model.safetensors"]
        server = load_engine(source, base, weights)
        import torch
        from grounding_anything.protocol import parse_dense_bbox_prompt
    print(
        json.dumps(
            {
                "model_hash": ref,
                "parser_hash": "sha256:"
                + hashlib.sha256(
                    (source / "grounding_anything/protocol.py").read_bytes()
                ).hexdigest(),
                "source_revision": revision,
                "transformers_revision": __import__(
                    "infer.dlm.qwen3_openai_server", fromlist=["_TRANSFORMERS_REVISION"]
                )._TRANSFORMERS_REVISION,
                "torch_version": str(torch.__version__),
                "dtype": "bfloat16",
                "decoding": "speculative",
                "engine": "native-qwen3-dlm/reference",
                "worker_sha256": hashlib.sha256(
                    Path(__file__).read_bytes()
                ).hexdigest(),
            }
        ),
        flush=True,
    )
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
