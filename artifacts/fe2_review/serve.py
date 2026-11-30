"""Seed a fresh isolated demonstration library and run the production API."""

import json
import os
import sys
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from jimu.control_plane import AssetLibrary

path = Path(os.environ["JIMU_ASSET_DB"])
library = AssetLibrary(path)
mask = mask_release()[0]
parking = parking_release()
for scene in (mask, parking):
    library.import_json(json.dumps([asset.model_dump() for asset in scene.assets]))
    library.publish_json(scene.release.model_dump_json())

question = next(asset for asset in mask.assets if asset.asset_type == "question")
broken = question.model_dump(exclude={"content_hash"})
broken.update(
    version="2",
    lifecycle_status="draft",
    output_fields=[f for f in broken["output_fields"] if f["field_key"] != "mask_absent"],
)
parking_rule = next(asset for asset in parking.assets if asset.asset_type == "rule")
draft = parking_rule.model_dump(exclude={"content_hash"})
draft.update(version="2", lifecycle_status="draft")
library.import_json(json.dumps([broken, draft]))
uvicorn.run("jimu.api.app:app", host="127.0.0.1", port=int(os.environ["JIMU_DEV_PORT"]))
