"""Seed isolated Stage B browser state with repository fixtures."""

import json
import os
from pathlib import Path

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from examples.m3_2_parking.grounding_profile import parking_grounding
from jimu.control_plane import AssetLibrary
from tests.bundle_samples import engineering_locks
from tests.control_plane.samples import sample_snapshot
from tests.graph_samples import graph_settings

root = Path(os.environ["JIMU_STATE"])
root.mkdir(parents=True, exist_ok=True)
library = AssetLibrary(root / "assets.sqlite")
parking = parking_release()
for snapshot in (parking, mask_release()[0], sample_snapshot()):
    library.import_json(json.dumps([asset.model_dump() for asset in snapshot.assets]))
    library.publish_json(snapshot.release.model_dump_json())
subject = parking.release.subject_refs[0]
graph = graph_settings(parking).model_dump()
graph["grounding_profiles"] = [
    {
        "subject_ref": subject.model_dump(),
        "profile": parking_grounding(subject).model_dump(),
    }
]
(root / "engineering.json").write_text(
    json.dumps(
        {
            "compiler_version": "M3.1/2",
            "engineering_manifest": engineering_locks().model_dump(),
            "graph_settings": graph,
        },
        sort_keys=True,
    )
)
