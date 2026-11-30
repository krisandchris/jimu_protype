"""Start a loopback development API with the repository's actual example releases."""

import json
import os
from pathlib import Path
import sys

import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from jimu.control_plane import AssetLibrary


def main() -> None:
    if not os.environ.get("JIMU_ASSET_DB"):
        state = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state"))
        path = state / "jimu" / "workbench-local" / "capabilities.sqlite"
        path.parent.mkdir(parents=True, exist_ok=True)
        library = AssetLibrary(path)
        for scene in (parking_release(), mask_release()[0]):
            library.import_json(json.dumps([a.model_dump() for a in scene.assets]))
            library.publish_json(scene.release.model_dump_json())
        os.environ["JIMU_ASSET_DB"] = str(path)
    uvicorn.run(
        "jimu_host.workbench_app:factory",
        factory=True,
        host="127.0.0.1",
        port=int(os.getenv("JIMU_DEV_PORT", "8000")),
    )


if __name__ == "__main__":
    main()
