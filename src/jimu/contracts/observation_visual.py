"""N04 Set-of-Marks attachment and its original-image coordinate contract."""

import hashlib
from typing import Annotated, Self

from pydantic import Field, PositiveInt, model_validator

from .base import NonNegativeInt
from .image_execution import GroundingResult, GroundingRow, member_union
from .image_plan import ImageTargetCatalog
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier

BBox = Annotated[list[int | float], Field(min_length=4, max_length=4)]


def mark_label(row: GroundingRow) -> str:
    prefix = "O" if row.target_kind == "OBJECT" else "G"
    return f"{prefix}{row.target_ref_index + 1:04d}"


class SoMMember(Record):
    target_ref_index: NonNegativeInt
    target_instance_id: Identifier
    label: Identifier
    visual_anchor: Identifier
    bbox: BBox

    @classmethod
    def from_object(cls, row: GroundingRow) -> Self:
        if row.target_kind != "OBJECT" or row.bbox is None:
            raise ValueError("a SoM member must identify an original object")
        return cls(
            target_ref_index=row.target_ref_index,
            target_instance_id=row.target_instance_id,
            label=mark_label(row),
            visual_anchor=row.visual_anchor,
            bbox=row.bbox,
        )


class ObservationMark(Record):
    target: GroundingRow
    label: Identifier
    bbox: BBox
    members: list[SoMMember]


class ObservationVisualView(Record):
    image_execution_id: Identifier
    source_image_digest: Digest
    som_overlay_version: Identifier
    width: PositiveInt
    height: PositiveInt
    marks: list[ObservationMark] = Field(min_length=1)
    overlay_svg: str = Field(min_length=1)
    artifact_digest: Digest
    artifact_ref: Identifier

    @model_validator(mode="after")
    def verify_marks(self) -> Self:
        grounding = GroundingResult(
            image_execution_id=self.image_execution_id,
            rows=[m.target for m in self.marks],
        )
        if grounding.rows != [m.target for m in self.marks]:
            raise ValueError("unordered visual marks")
        objects = {
            m.target.target_instance_id: SoMMember.from_object(m.target)
            for m in self.marks
            if m.target.target_kind == "OBJECT"
        }
        for mark in self.marks:
            row = mark.target
            if mark.label != mark_label(row):
                raise ValueError("mark label differs from original index")
            if row.target_kind == "OBJECT":
                if mark.members or mark.bbox != row.bbox:
                    raise ValueError("object mark differs from original geometry")
            else:
                expected = [objects[k] for k in row.member_target_ids]
                if mark.members != expected:
                    raise ValueError(
                        "group membership differs from original object marks"
                    )
                union = member_union([m.bbox for m in expected])
                if mark.bbox != union or (row.bbox is not None and row.bbox != union):
                    raise ValueError("group geometry differs from the member union")
            if mark.bbox[2] > self.width or mark.bbox[3] > self.height:
                raise ValueError("mark outside original image")
        raw_digest = (
            "sha256:" + hashlib.sha256(self.overlay_svg.encode("utf-8")).hexdigest()
        )
        if self.artifact_digest != raw_digest or self.artifact_ref != raw_digest:
            raise ValueError("SoM attachment content address mismatch")
        return self

    def check_catalog(self, catalog: ImageTargetCatalog) -> None:
        grounding = GroundingResult(
            image_execution_id=self.image_execution_id,
            rows=[m.target for m in self.marks],
        )
        if (
            catalog.image_execution_id != self.image_execution_id
            or catalog.catalog_digest != grounding.catalog_digest
            or [
                (t.target_ref_index, t.target_instance_id, t.target_kind)
                for t in catalog.entries
            ]
            != [
                (r.target_ref_index, r.target_instance_id, r.target_kind)
                for r in grounding.rows
            ]
        ):
            raise ValueError("visual anchoring differs from the target catalog")
