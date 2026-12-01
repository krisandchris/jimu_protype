"""Check rendered metric rows and viewport geometry against the preserved evidence."""

import json
import struct
import sys
from pathlib import Path


root = Path(sys.argv[1]).resolve() / "browser"
flow = root / "flow"


def dom(folder, name):
    return json.loads((folder / (name + ".dom.json")).read_bytes())


def metrics(name, identifier, expected):
    lines = [line for line in dom(flow, name)["text"].splitlines() if line.strip()]
    (index,) = [i for i, line in enumerate(lines) if line.startswith(identifier + " ·")]
    assert lines[index + 1].startswith(expected), lines[index + 1]
    return lines[index + 1]


metric_rendering = {
    "object_scored": metrics(
        "05-object-and-clean",
        "stage-e-objects-evaluated",
        "规划评估 4 · JEV 违规目标 —",
    ),
    "object_clean": metrics(
        "05-object-and-clean", "stage-e-objects-clean", "规划评估 0 · JEV 违规目标 0"
    ),
    "legacy_evaluated": metrics(
        "07-legacy-after-delayed-object",
        "stage-e-legacy-evaluated",
        "规划评估 4 · JEV 违规目标 1",
    ),
    "legacy_clean": metrics(
        "07-legacy-after-delayed-object",
        "stage-e-legacy-clean",
        "规划评估 0 · JEV 违规目标 0",
    ),
}
for name, expected in (
    ("05a-zero-window", "规划规则评估\n0\nN06 JEV 违规目标\n0"),
    ("06-mixed", "规划规则评估\n8\nN06 JEV 违规目标\n—"),
    ("08-partial-and-unverified", "规划规则评估\n—\nN06 JEV 违规目标\n—"),
):
    assert expected in "\n".join(
        line for line in dom(flow, name)["text"].splitlines() if line.strip()
    )
assert "现场回流未接入" in dom(flow, "04-policy-cas-unconnected")["text"]
assert "N06 JEV 违规目标" not in dom(flow, "04-policy-cas-unconnected")["text"]
assert "归档不可核验" in dom(flow, "08-partial-and-unverified")["text"]
assert "回流索引不可用" in dom(flow, "09-corrupt-index")["text"]

counts = {}
for width, height in ((1280, 800), (1440, 900), (1920, 1080)):
    location = root / f"{width}x{height}"
    images = sorted(location.glob("*.png"))
    assert len(images) == 10
    for image in images:
        with image.open("rb") as stream:
            signature, _, chunk, png_width, png_height = struct.unpack(
                ">8sI4sII", stream.read(24)
            )
        assert signature == b"\x89PNG\r\n\x1a\n" and chunk == b"IHDR"
        assert (png_width, png_height) == (width, height)
        record = dom(location, image.stem)
        assert record["documentWidth"] == width
        if not image.name.startswith("reference"):
            assert record["topbars"] == 1
            assert record["mainWidth"] == record["mainScroll"]
        if image.stem == "07-impact-empty":
            assert not record["openDetails"]
            assert record["compareFirstX"] - record["compareX"] == 16
    counts[location.name] = len(images)
result = {"confirmed_rendered_metrics": metric_rendering, "images_per_viewport": counts}
(root / "verified-rendering.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2) + "\n"
)
print(json.dumps(result, ensure_ascii=False, indent=2))
