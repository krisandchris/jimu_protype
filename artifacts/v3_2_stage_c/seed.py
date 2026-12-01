"""Register controlled label evidence in a new local state directory."""

import json
import os
from pathlib import Path

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from jimu.contracts.canonical import digest
from jimu.control_plane import AssetLibrary
from tests.host.deployment_fixture import INPUTS

state = Path(os.environ["JIMU_STAGE_C_STATE"])
state.mkdir()


def write(name, value):
    (state / name).write_text(json.dumps(value, ensure_ascii=False, indent=2))


def dataset(name, version):
    return {
        "asset_id": name,
        "version": version,
        "content_hash": digest([name, version]),
    }


def samples(pairs):
    return [
        {"sample_id": f"{name}-sample", "expected": expected, "observed": observed}
        for name, expected, observed in pairs
    ]


mask, parking = mask_release()[0], parking_release()
library = AssetLibrary(state / "assets.sqlite")
for snapshot in (mask, parking):
    library.import_json(json.dumps([asset.model_dump() for asset in snapshot.assets]))
    library.publish_json(snapshot.release.model_dump_json())

mask_ref = mask.release.categories[0].rule_ref.model_dump()
parking_ref = parking.release.categories[0].rule_ref.model_dump()
passed = dataset("stage-c-mask-labels", "1")
zero = dataset("stage-c-parking-labels", "1")
catalog_only = dataset("stage-c-parking-labels", "2")

write("datasets.json", [
    {"ref": ref, "name": name, "source": "阶段 C 受控离线标注登记", "scope": scope}
    for ref, name, scope in (
        (passed, "口罩离线样本", "算法／N04 二元标注"),
        (zero, "停车零值样本", "算法二元标注"),
        (catalog_only, "停车目录版本", "仅目录，尚无标签与观测"),
    )
])
write("rule-labels.json", {"runs": [
    {
        "rule_ref": ref,
        "dataset_ref": data,
        "minimum_precision": 0.8,
        "minimum_recall": 0.8,
        "samples": samples(pairs),
    }
    for ref, data, pairs in (
        (mask_ref, passed, (
            ("positive", "true", "true"), ("negative", "false", "false"),
            ("unknown", "false", "unknown"),
        )),
        (parking_ref, zero, (
            ("false-negative", "true", "false"), ("false-positive", "false", "true"),
            ("unknown-truth", "unknown", "true"),
        )),
    )
]})
question = next(
    asset for asset in mask.assets if asset.asset_type == "question"
    and any(field.data_type.kind == "boolean" for field in asset.output_fields)
)
field_key = next(
    field.field_key for field in question.output_fields
    if field.data_type.kind == "boolean"
)
write("question-labels.json", [{
    "question_ref": question.asset_ref.model_dump(),
    "field_key": field_key,
    "dataset_ref": passed,
    "minimum_precision": 0,
    "minimum_recall": 0,
    "samples": samples((("question-unknown", "true", "unknown"),)),
}])
engineering = json.loads((INPUTS / "mask.engineering.json").read_text())
write("engineering.json", {
    key: engineering[key]
    for key in ("compiler_version", "engineering_manifest", "graph_settings")
})
write("locks.json", {
    "mask_release": mask.release.asset_ref.model_dump(),
    "mask_categories": [category.model_dump() for category in mask.release.categories],
    "mask_active": mask.release.active_category_ids,
    "mask": {"kind": "rule", "target_ref": mask_ref, "dataset_ref": passed},
    "parking": {"kind": "rule", "target_ref": parking_ref, "dataset_ref": zero},
    "question": {
        "kind": "question", "target_ref": question.asset_ref.model_dump(),
        "dataset_ref": passed, "field_key": field_key,
    },
    "catalog_only": catalog_only,
})
