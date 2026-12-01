"""Prepare the reviewer's label inputs and a separate two-report test fixture."""

import json
import os
import sys
from pathlib import Path

from jimu.contracts.canonical import digest
from jimu.control_plane.offline_gate import OfflineEvidence

state = Path(os.environ["JIMU_STAGE_C_STATE"])
raw = json.loads((state / "rule-labels.json").read_text())
(state / "review-label-inputs.json").write_text(json.dumps(raw))
kept = [row for row in raw["runs"] if row["dataset_ref"]["asset_id"] not in {
    "precision-only-fails", "recall-only-fails",
}]
if sys.argv[1] == "repair":
    locks = json.loads((state / "locks.json").read_bytes())
    park = next(row for row in kept if row["rule_ref"] == locks["parking"]["target_ref"])
    # These are controlled binary inputs to the existing scorer, with no model dispatch.
    park["samples"] = [
        {"sample_id": "repair-positive", "expected": "true", "observed": "true"},
        {"sample_id": "repair-negative", "expected": "false", "observed": "false"},
    ]
    dataset = {
        "asset_id": "stage-d-race-parking",
        "version": "1",
        "content_hash": digest(park["samples"]),
    }
    park["dataset_ref"] = dataset
    locks["parking"]["dataset_ref"] = dataset
    catalog = json.loads((state / "datasets.json").read_bytes())
    catalog.append({
        "ref": dataset,
        "name": "停车算法竞态验收受控标签",
        "source": "阶段 D 修订合成标注夹具，无现场或模型测量",
        "scope": "两条合成二元标注",
    })
    (state / "locks.json").write_text(json.dumps(locks, ensure_ascii=False))
    (state / "datasets.json").write_text(json.dumps(catalog, ensure_ascii=False))
(state / "rule-labels.json").write_text(OfflineEvidence.model_validate_json(
    json.dumps({"runs": kept})
).model_dump_json())
