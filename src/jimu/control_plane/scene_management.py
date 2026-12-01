"""Scene identifiers and operator-entered device associations."""

import re
from typing import Annotated

from pydantic import Field, field_validator

from jimu.contracts import AssetVersionRef, StrictModel

SceneIdentifier = Annotated[str, Field(min_length=1, max_length=120)]
_MULTIPLE_VALUES = re.compile(r"[\s,;，；、|]")


class SceneRegistration(StrictModel):
    scenario_id: SceneIdentifier
    device_id: SceneIdentifier

    @field_validator("scenario_id", "device_id", mode="before")
    @classmethod
    def single_identifier(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if _MULTIPLE_VALUES.search(value):
                raise ValueError("expected a single identifier")
        return value


class ManagedSceneDraft(SceneRegistration):
    version: str


class SceneDeviceAssociation(StrictModel):
    release_ref: AssetVersionRef
    device_id: SceneIdentifier


SCENE_MANAGEMENT_SCHEMA = """
CREATE TABLE IF NOT EXISTS scene_management (
    scenario_id TEXT NOT NULL,
    version TEXT NOT NULL,
    device_id TEXT NOT NULL,
    release_digest TEXT,
    PRIMARY KEY (scenario_id, version)
)
"""
