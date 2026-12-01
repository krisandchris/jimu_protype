"""Import the independently authored review assets into an isolated database."""
import json
import os

from independent import multi_release

from jimu.control_plane import AssetLibrary

assets = multi_release().assets
AssetLibrary(os.environ["JIMU_ASSET_DB"]).import_json(
    json.dumps([asset.model_dump() for asset in assets])
)
