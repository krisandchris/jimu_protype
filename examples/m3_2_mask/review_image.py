"""Join a completed synthetic visual run to separately registered test references."""

import argparse
import json
from pathlib import Path

from jimu.contracts import ImageInferenceResult, TargetASTExecution
from jimu.contracts.canonical import digest
from jimu_host.physical import byte_digest

from .scene import mask_approval

REFERENCES = Path(__file__).parent / "reference"
# Source: LIVE_THREE_TASKS_FIX/mask/synthetic-roster/intake.json
ROSTER_DIGEST = (
    "sha256:988ccf01c689c0db59fe9a3ce2914e642b299e289266e73480b4e4779fc8fa8d"
)


def contains(box, point):
    return box[0] <= point[0] <= box[2] and box[1] <= point[1] <= box[3]


def iou(a, b):
    width = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    height = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    intersection = width * height
    return intersection / (
        (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - intersection
    )


def registered_employee(roster, image_digest, rows):
    """Reference-only association for the single enrolled historical capture."""
    if (
        roster is None
        or digest(roster) != ROSTER_DIGEST
        or image_digest != "sha256:" + roster["image_sha256"]
        or len(rows) != 1
    ):
        return None
    (row,), (person,) = rows, roster["employees"]
    box = row.bbox
    width, height = roster["dimensions"]
    if (
        row.target_kind != "OBJECT"
        or row.subject_ref != mask_approval().bindings[0].subject_ref
        or not box
        or not (0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height)
        or not contains(box, person["identity_anchor"])
        or iou(box, person["visible_person"]) < 0.65
    ):
        return None
    return person["roster_id"]


def review(result_file, physical, roster):
    result = ImageInferenceResult.model_validate_json(result_file.read_bytes())
    archive = result.archive
    if archive.source_snapshot_ref.asset_id != "synthetic_person_mask_visual":
        raise ValueError("result belongs to a different release")
    if archive.plan is None:
        return {
            "execution": result.image_execution_id,
            "failure": result.failure_code,
            "staff_applicability": "undetermined",
            "persons": [],
        }
    rows = archive.plan.grounding_catalog.rows
    employee = registered_employee(roster, archive.image_input_digest, rows)
    refs = json.loads((REFERENCES / "visual_reference.json").read_bytes())[
        archive.image_input_digest
    ]
    receipts = {r.target_instance_id: r for r in archive.receipts}

    def read(ref):
        data = (physical / "blobs" / ref.split(":", 1)[1]).read_bytes()
        if byte_digest(data) != ref:
            raise ValueError("physical archive content digest mismatch")
        return data

    read(archive.image_input_digest)
    persons = []
    for row in rows:
        receipt = receipts[row.target_instance_id]
        ast = TargetASTExecution.model_validate_json(read(receipt.content_digest))
        if (
            ast.summary.target_instance_id != row.target_instance_id
            or ast.summary.image_execution_id != result.image_execution_id
        ):
            raise ValueError("AST belongs to another target or image")
        (rule,) = ast.rule_results
        anchor_matches = [
            r
            for r in refs
            if contains(row.bbox, r["anchor"])
            and sum(contains(other.bbox, r["anchor"]) for other in rows) == 1
        ]
        persons.append(
            dict(
                target_index=row.target_ref_index,
                target=row.target_instance_id,
                bbox=row.bbox,
                grounding_source=row.source_ref,
                visual_reference=anchor_matches[0]
                if len(anchor_matches) == 1
                else None,
                historical_employee_reference=employee,
                staff_applicability_in_graph="undetermined",
                observations={
                    f.fact_ref.field_key: {
                        "status": f.evidence.fact_status,
                        "value": f.record.value if f.record else None,
                    }
                    for f in rule.trace.facts
                },
                ast=rule.judgment.status,
                evidence=rule.evidence.status,
                trace=rule.judgment.rule_trace_ref,
                ast_digest=receipt.content_digest,
            )
        )
    return dict(
        execution=result.image_execution_id,
        image_digest=archive.image_input_digest,
        target_count=result.target_count,
        rule_evaluations=result.rule_evaluation_count,
        comparisons=len(result.comparisons),
        failure=result.failure_code,
        n05_status=archive.n05.summary.final_status if archive.n05 else None,
        n05_entries=len(archive.n05.entries) if archive.n05 else None,
        persons=persons,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image_result", type=Path)
    parser.add_argument("physical", type=Path)
    parser.add_argument("--historical-roster", type=Path)
    args = parser.parse_args()
    roster = (
        json.loads(args.historical_roster.read_bytes())
        if args.historical_roster
        else None
    )
    print(
        json.dumps(
            review(args.image_result, args.physical, roster),
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
