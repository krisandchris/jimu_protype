"""Local Stage1 counterfactual and order controls for restricted reason selection."""

import argparse
import base64
import json
from pathlib import Path

from jimu.contracts.canonical import canonical_bytes, digest
from jimu_host.native import Stage1Process
from jimu_host.physical import PhysicalArchive, byte_digest, read_object

OPTIONS = {
    "on": (
        "At least one wheel contact point of the marked"
        " vehicle lies on tactile paving."
    ),
    "off": (
        "Both wheel contact points of the marked"
        " vehicle lie clear of tactile paving."
    ),
    "insufficient": (
        "The available information does not establish"
        " the wheel contact relation."
    ),
}


def questions(case):
    """Held-out reference labels are never copied into the neutral visual question."""
    if set(case["boxes"]) != {"target", "control"}:
        raise ValueError("expected a target and a distinct control region")
    a, b = case["boxes"]["target"], case["boxes"]["control"]
    if a == b:
        raise ValueError("wrong-anchor control must differ")
    width, height = case["size"]

    def grid(xyxy):
        if not (0 <= xyxy[0] < xyxy[2] < width and 0 <= xyxy[1] < xyxy[3] < height):
            raise ValueError("unnormalized or invalid original box")
        return [
            round(v * 1000 / ((width, height)[i % 2] - 1)) for i, v in enumerate(xyxy)
        ]

    field = case["criterion"]
    if field == "wheel_on_tactile_paving":
        labels = OPTIONS
    elif field == "outside_marked_bay":
        labels = {
            "on": (
                "Both wheel contact points of the marked vehicle lie"
                " outside the visible painted parking bay."
            ),
            "off": (
                "At least one wheel contact point of the marked vehicle"
                " is within the visible painted parking bay."
            ),
            "insufficient": (
                "The available information does not establish"
                " the wheel-to-parking-bay relation."
            ),
        }
    else:
        raise ValueError("unknown parking criterion")
    out = {}
    states = {
        "image_only": "Use the original image to decide.",
        "given_true": (
            "For this controlled question, use only the"
            f" supplied observation: {field} = true."
        ),
        "given_false": (
            "For this controlled question, use only the"
            f" supplied observation: {field} = false."
        ),
        "given_unknown": (
            "For this controlled question, the only supplied observation"
            " is unknown. No other evidence is available."
        ),
    }
    for key, evidence in states.items():
        for order in ("forward", "reverse"):
            opts = [dict(key=k, text=text) for k, text in labels.items()]
            if order == "reverse":
                opts.reverse()
            head = (
                f"Target original xyxy {a} in the {width}x{height} image. {evidence}"
                " Which statement is justified? Abstention is allowed."
            )
            out[f"{key}/{order}"] = dict(
                type="choice", instructions=head, options=[*opts, dict(abstain=True)]
            )
    for order in ("forward", "reverse"):
        opts = [
            dict(key="wrong", region={"box": grid(b)}),
            dict(key="none", text="No offered region matches the requested target."),
        ]
        if order == "reverse":
            opts.reverse()
        out["mismatched_anchor/" + order] = dict(
            type="choice",
            instructions=(
                f"The requested object is at original xyxy {a} in the {width}x{height}"
                " image. Which offered region matches? You may abstain."
            ),
            options=[*opts, dict(abstain=True)],
        )
    for key, text in (("on", labels["on"]), ("off", labels["off"])):
        out["independent_predicate/" + key] = dict(
            type="noul",
            region={"box": grid(a)},
            instructions=f"Inspect the requested vehicle only. {text}",
        )
    return out


def run(stage, root, suite):
    ref = json.loads(suite.read_bytes())
    root.mkdir(parents=True, exist_ok=False)
    store = PhysicalArchive(root / "physical")
    art = stage / "router/artifacts"
    meta = (art / "models/adapter/head_meta.json").read_bytes()
    (root / "controls-issued.json").write_bytes(suite.read_bytes())
    with Stage1Process(
        stage / "router/.venv/bin/python",
        stage,
        "n06",
        art / "models/adapter",
        art / "models/base",
        art / "consensus_training/trained/calibration.json",
    ) as worker:
        (root / "installation.json").write_bytes(
            canonical_bytes(
                {
                    "worker": worker.ready,
                    "head_meta_ref": store.put(meta),
                    "temperatures": read_object(meta)["temperatures"],
                }
            )
        )
        for case in ref:
            if case["source"] == "parking-example":
                path = Path(__file__).parent / "images/parking.png"
            elif case["source"] == "stage1-test":
                index = art / "run_consensus_v1/test.jsonl"
                with index.open() as records:
                    paths = [
                        Path(r["image_path"])
                        for r in map(json.loads, records)
                        if r["sample_id"] == case["sample_id"]
                    ]
                if len(paths) != 1:
                    raise ValueError("ambiguous or missing independent test image")
                path = paths[0]
            else:
                raise ValueError("unknown source in control suite")
            image = path.read_bytes()
            if byte_digest(image) != "sha256:" + case["sha256"]:
                raise ValueError("control image changed")
            spec = questions(case)
            wire = canonical_bytes(
                dict(
                    questions=spec,
                    image_digest=store.put(image),
                    image_base64=base64.b64encode(image).decode(),
                )
            )
            request = store.put(wire)
            key = digest(["reason-trial/1", case["id"], request])
            raw = worker.infer(key, wire)
            packet = read_object(raw)
            rows = packet.get("result", {})
            if rows.keys() != spec.keys():
                raise ValueError(packet.get("error", "incomplete joint reply"))
            (root / (case["id"] + ".json")).write_bytes(
                canonical_bytes(
                    {
                        "origin": "live",
                        "role": "experimental_reason_selection",
                        "request_ref": request,
                        "response_ref": store.put(raw),
                        "dispatch": key,
                        "questions": spec,
                        "raw_answers": rows,
                        "head_meta_ref": byte_digest(meta),
                        "image_sha256": case["sha256"],
                    }
                )
            )
            print(
                case["id"],
                [(k, v.get("choice", v.get("noul"))) for k, v in rows.items()],
                flush=True,
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for field in ("stage1", "output", "suite"):
        p.add_argument("--" + field, type=Path, required=True)
    args = p.parse_args()
    run(args.stage1, args.output, args.suite)
