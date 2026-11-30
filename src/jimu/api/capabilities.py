"""Thin workbench routes for the persistent capability library."""

from typing import Literal

from fastapi import APIRouter
from pydantic import JsonValue

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.control_plane.assets import RuleDefinition
from jimu.control_plane.impact_gate import SharedAsset

from .workbench import Library

router = APIRouter(prefix="/api/v1/capabilities")


class CapabilityChange(StrictModel):
    expected: SharedAsset
    action: Literal["save", "derive", "advance"]
    fields: dict[str, JsonValue] | None = None
    version: str | None = None


class CapabilityKey(StrictModel):
    kind: Literal["subject", "question", "tool"]
    ref: AssetVersionRef


@router.get("", operation_id="listCapabilities")
def catalog(library: Library) -> list[SharedAsset | RuleDefinition]:
    return library.capability_catalog()


@router.post("/change", operation_id="changeCapability")
def change(body: CapabilityChange, library: Library) -> SharedAsset:
    return library.work_on_capability(
        body.expected, body.action, fields=body.fields, version=body.version
    )


@router.post("/delete", operation_id="deleteCapability")
def delete(body: CapabilityKey, library: Library) -> None:
    library.delete(body.kind, body.ref)
