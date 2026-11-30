(
    "Fresh-process, synchronized native inference benchmark. Run in"
    " the pinned DLM environment."
)

import argparse
import base64
import hashlib
import json
import math
import statistics
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

# Standalone script in the GPU interpreter.
from ground_worker import load_engine


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("source", "base", "weights", "image", "out"):
        p.add_argument("--" + arg, type=Path, required=True)
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    import torch
    from PIL import Image

    image = args.image.read_bytes()
    with Image.open(args.image) as im:
        width, height = im.size

    def emit(name, v):
        (args.out / (name + ".json")).write_text(
            json.dumps(v, indent=2, ensure_ascii=False)
        )

    torch.cuda.synchronize()
    started = time.perf_counter()
    with redirect_stdout(sys.stderr):
        engine = load_engine(args.source, args.base, args.weights)
    torch.cuda.synchronize()
    emit(
        "load",
        {
            "seconds": time.perf_counter() - started,
            "bytes_allocated": torch.cuda.memory_allocated(),
        },
    )
    from grounding_anything.protocol import build_dense_bbox_prompt, parse_answer

    prompt = build_dense_bbox_prompt(["bicycle", "electric bicycle"])
    msg = [
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {
                        "url": "data:image/png;base64,"
                        + base64.b64encode(image).decode()
                    },
                },
                {"type": "text", "text": prompt},
            ],
        }
    ]
    emit(
        "config",
        dict(
            image_sha256=hashlib.sha256(image).hexdigest(),
            width=width,
            height=height,
            torch=torch.__version__,
            device=torch.cuda.get_device_name(),
            dtype="bfloat16",
            max_tokens=4096,
            decoder="speculative",
            temperature=0,
            attention="sdpa",
            prompt=prompt,
            checkpoint=str(args.weights),
            page_cache="uncontrolled; fresh process",
            repetitions=10,
            warmup=2,
        ),
    )
    seconds = []
    raw_reference = None
    for name in ["first", "warm0", "warm1", *["stable" + str(i) for i in range(10)]]:
        torch.cuda.reset_peak_memory_stats()
        torch.cuda.synchronize()
        start = time.perf_counter()
        with torch.inference_mode():
            text, stats = engine.run_inference(
                msg, 4096, temperature=0.0, decoding="speculative"
            )
        torch.cuda.synchronize()
        if stats["finish_reason"] != "stop":
            raise ValueError("unfinished GAM response")
        blocks = parse_answer(text, task="bbox", require_canonical=True)
        rows = [
            {
                "term": b.phrase,
                "grid": list(x),
                "xyxy": [
                    v / 999 * ((width, height)[i % 2] - 1) for i, v in enumerate(x)
                ],
            }
            for b in blocks
            for x in b.coordinates or ()
        ]
        duration = time.perf_counter() - start
        emit(
            name,
            dict(
                seconds=duration,
                raw=text,
                boxes=rows,
                stats=stats,
                allocated_peak=torch.cuda.max_memory_allocated(),
                reserved_peak=torch.cuda.max_memory_reserved(),
            ),
        )
        if raw_reference is None:
            raw_reference = text
        if text != raw_reference:
            raise ValueError("raw prediction differs during repetitions")
        if name.startswith("stable"):
            seconds.append(duration)
    emit(
        "summary",
        dict(
            seconds=seconds,
            p50=statistics.median(seconds),
            p95_nearest_rank=sorted(seconds)[math.ceil(0.95 * len(seconds)) - 1],
            images_per_second=len(seconds) / sum(seconds),
            raw_rows=len(rows),
            allocated_peak=torch.cuda.max_memory_allocated(),
            reserved_peak=torch.cuda.max_memory_reserved(),
        ),
    )


if __name__ == "__main__":
    main()
