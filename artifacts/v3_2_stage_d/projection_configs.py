"""Prepare isolated engine settings using the repository's audited adapter locks."""

import json
import sys
from pathlib import Path

from examples.m3_2_parking.create_release import parking_release
from examples.m3_2_parking.grounding_profile import parking_grounding
from jimu.api.scenes import SceneEngineering
from jimu.contracts import AssetVersionRef
from jimu.contracts.canonical import digest
from jimu.control_plane.offline_gate import OfflineEvidence
from tests.host.deployment_fixture import INPUTS

root = Path(sys.argv[1])
archived = Path("artifacts/v3_2_stage_b/physical")
fixture = json.loads((INPUTS / "parking.engineering.json").read_bytes())
config = {
    key: value
    for key, value in fixture.items()
    if key in {"compiler_version", "engineering_manifest", "graph_settings"}
}
for version in ("1", "2"):
    # Read each fresh copy because these are two independent settings documents.
    setting = json.loads(json.dumps(config))
    graph = setting["graph_settings"]
    manifest = setting["engineering_manifest"]
    receipt = json.loads((archived / f"n03-v{version}-receipt.json").read_bytes())
    graph["bindings"] = [
        receipt["binding"] if row["stage"] == "n03" else row
        for row in graph["bindings"]
    ]
    for name in ("adapter", "renderer", "model_binding"):
        locked = receipt["binding"][f"{name}_ref"]
        manifest[f"{name}_refs"].append(locked)
    location, = graph["grounding_profiles"]
    profile = parking_grounding(AssetVersionRef.model_validate(location["subject_ref"]))
    assert digest(profile) == receipt["profile_digest"]
    assert profile.terms == receipt["terms"]
    location["profile"] = profile.model_dump(mode="json")
    graph["execution_config"]["grounding_profile_version"] = profile.identity_version
    model = SceneEngineering.model_validate_json(json.dumps(setting))
    (root / f"grounding-{version}.json").write_text(model.model_dump_json())

score = json.loads((root / "engineering.json").read_bytes())
n06, = [row for row in score["graph_settings"]["bindings"] if row["stage"] == "n06"]
n06["io_version"] = "object-rule-match/v1"
model = SceneEngineering.model_validate_json(json.dumps(score))
(root / "object-score.json").write_text(model.model_dump_json())

# The browser's deliberately under-threshold report remains immutable.
# A separate two-row controlled fixture exercises passage for both parking locks.
labels = json.loads((root / "rule-labels.json").read_bytes())
datasets = json.loads((root / "datasets.json").read_bytes())
dataset = {
    "asset_id": "stage-d-projection-fixture",
    "version": "1",
    "content_hash": digest("stage-d-projection-fixture/1"),
}
datasets.append({
    "ref": dataset,
    "name": "定位版本投影受控标签",
    "source": "阶段 D 合成二元标注夹具，无现场或模型测量",
    "scope": "仅验证精确锁定发布与编译",
})
categories = parking_release().release.categories
parking_refs = [row.rule_ref.model_dump() for row in categories]
labels["runs"] = [row for row in labels["runs"] if row["rule_ref"] not in parking_refs]
for row in categories:
    labels["runs"].append({
        "rule_ref": row.rule_ref.model_dump(),
        "dataset_ref": dataset,
        "minimum_precision": 1,
        "minimum_recall": 1,
        "samples": [
            {"sample_id": "controlled-positive", "expected": "true", "observed": "true"},
            {"sample_id": "controlled-negative", "expected": "false", "observed": "false"},
        ],
    })
(root / "parking-fixture-dataset.json").write_text(json.dumps(dataset))
(root / "rule-labels.json").write_text(
    OfflineEvidence.model_validate_json(json.dumps(labels)).model_dump_json()
)
(root / "datasets.json").write_text(json.dumps(datasets, ensure_ascii=False))
