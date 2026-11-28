"""Materialize the version-locked vector overlay in original pixel coordinates."""

import hashlib
from urllib.parse import quote
from xml.etree import ElementTree as ET

from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.image_execution import (
    GroundingResult,
    ImageQualityAssessment,
    member_union,
)
from jimu.contracts.observation_visual import (
    ObservationMark,
    ObservationVisualView,
    SoMMember,
    mark_label,
)


def build_visual(
    grounding: GroundingResult,
    quality: ImageQualityAssessment,
    source_digest: str,
    version: str,
) -> ObservationVisualView:
    objects = {
        row.target_instance_id: SoMMember.from_object(row)
        for row in grounding.rows
        if row.target_kind == "OBJECT"
    }
    marks = []
    svg = ET.Element(
        "svg",
        {
            "xmlns": "http://www.w3.org/2000/svg",
            "viewBox": f"0 0 {quality.width} {quality.height}",
            "data-source": source_digest,
            "data-overlay-version": quote(version),
        },
    )
    for row in grounding.rows:
        members = [objects[k] for k in row.member_target_ids]
        bbox = member_union([m.bbox for m in members]) if members else row.bbox
        assert bbox is not None
        mark = ObservationMark(
            target=row, label=mark_label(row), bbox=bbox, members=members
        )
        marks.append(mark)
        x1, y1, x2, y2 = bbox
        x, y, width, height = (
            canonical_bytes(n).decode("ascii") for n in (x1, y1, x2 - x1, y2 - y1)
        )
        group = ET.SubElement(
            svg,
            "g",
            {
                "id": mark.label,
                "data-target": quote(row.target_instance_id),
                "data-anchor": quote(row.visual_anchor),
            },
        )
        color = "#ff9933" if members else "#00ccff"
        ET.SubElement(
            group,
            "rect",
            {
                "x": x,
                "y": y,
                "width": width,
                "height": height,
                "fill": "none",
                "stroke": color,
            },
        )
        ET.SubElement(
            group,
            "text",
            {"x": x, "y": y, "dominant-baseline": "hanging", "fill": color},
        ).text = " ".join([mark.label, *(m.label for m in members)])
    data = ET.tostring(svg, encoding="utf-8")
    address = "sha256:" + hashlib.sha256(data).hexdigest()
    return ObservationVisualView(
        image_execution_id=grounding.image_execution_id,
        source_image_digest=source_digest,
        som_overlay_version=version,
        width=quality.width,
        height=quality.height,
        marks=marks,
        overlay_svg=data.decode("utf-8"),
        artifact_digest=address,
        artifact_ref=address,
    )
