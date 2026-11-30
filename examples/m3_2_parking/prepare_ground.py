(
    "Materialize an exact native base view and optionally stage the full"
    " checkpoint on local storage."
)

import argparse
import hashlib
import json
import shutil
import struct
import tempfile
from pathlib import Path

TRAINED_SHA = "3cf09355cde8cf4877cdc76e0a72301d572c1d6263b2831f8a03368285bb65e2"


def prepare(source, base, staged=None):
    source = source.resolve(strict=True)
    path = source / "model.safetensors"
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != TRAINED_SHA:
            raise ValueError("unexpected trained tensor digest")
    base.mkdir(parents=True, exist_ok=False)
    for p in source.iterdir():
        if p.suffix in (".py", ".txt", ".json", ".jinja") and p.name != "config.json":
            (base / p.name).symlink_to(p)
    with path.open("rb") as src:
        header = json.loads(src.read(struct.unpack("<Q", src.read(8))[0]))
        if not all(k == "__metadata__" or k.startswith("base_model.") for k in header):
            raise ValueError("unexpected DLM wrapper tensor")
        view = {k.removeprefix("base_model."): v for k, v in header.items()}
        encoded = json.dumps(view, separators=(",", ":")).encode()
        encoded += b" " * (-len(encoded) % 8)
        with (base / "model.safetensors").open("xb") as dest:
            dest.write(struct.pack("<Q", len(encoded)))
            dest.write(encoded)
            shutil.copyfileobj(src, dest, 16 * 1024**2)
    config = json.loads((source / "config.json").read_bytes())
    rows = view["model.language_model.embed_tokens.weight"]["shape"][0]
    if (
        rows != view["lm_head.weight"]["shape"][0]
        or rows != config["text_config"]["vocab_size"] + 1
    ):
        raise ValueError("unexpected trained mask-token row")
    config["text_config"]["vocab_size"] = rows
    (base / "config.json").write_text(json.dumps(config, indent=2) + "\n")
    if staged:
        staged.mkdir(parents=True, exist_ok=False)
        for p in source.iterdir():
            if p != path:
                (staged / p.name).symlink_to(p)
        with tempfile.NamedTemporaryFile(dir=staged, delete=False) as dest:
            with path.open("rb") as src:
                shutil.copyfileobj(src, dest, 16 * 1024**2)
            temp = Path(dest.name)
        try:
            with temp.open("rb") as rd:
                if hashlib.file_digest(rd, "sha256").hexdigest() != TRAINED_SHA:
                    raise ValueError("staged checkpoint digest mismatch")
            temp.rename(staged / path.name)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("weights", type=Path)
    p.add_argument("base", type=Path)
    p.add_argument("--stage", type=Path)
    args = p.parse_args()
    prepare(args.weights, args.base, args.stage)
