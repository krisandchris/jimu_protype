"""Host renderers of evidence assigned to each exact coordinate N06 candidate."""

from pathlib import Path

from pydantic import JsonValue

from jimu.contracts import AssetVersionRef, LogicalNodeRequest, RenderedRequest
from jimu.contracts.adapter_io import ScopedJEVInput
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.object_matching import ObjectMatchRequest, ScopedObjectMatchRequest
from jimu.contracts.observation_execution import RuleObservationEvidence
from jimu.contracts.wp_a2_runtime import ObservationFactEvidenceRef

from .object_matching import ObjectMatchRenderer, Stage1ObjectMatcher, _pair_key
from .physical import byte_digest, read_object


def _observations(row: RuleObservationEvidence) -> list[dict[str, JsonValue]]:
    return [
        {
            "id": item.fact.fact_id,
            "scope": item.observation_scope,
            "field": item.fact.fact_ref.field_key,
            "status": item.fact.status,
            "value": item.fact.value,
        }
        for item in row.observations
    ]


class ScopedJEVRenderer:
    io_version = "n06-coordinate-jev/1"

    @property
    def revision(self) -> AssetVersionRef:
        return AssetVersionRef(
            asset_id="coordinate-jev-renderer",
            version="1",
            content_hash=byte_digest(Path(__file__).read_bytes()),
        )

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        body = req.payload
        if not isinstance(body, ScopedJEVInput):
            raise ValueError("requires coordinate JEV input")
        indexed = {
            ref.fact_id: item.evidence_index
            for item in body.context.evidence_catalog
            if isinstance(ref := item.evidence_ref, ObservationFactEvidenceRef)
        }
        categories = {
            c.rule_ref: c.category_index for c in body.context.category_catalog.entries
        }
        criteria = {c.rule_ref: c.candidate_definition for c in body.candidates}
        grounding = {row.target_instance_id: row for row in body.grounding}
        candidate_rows = []
        for row in body.rule_observations:
            target = grounding[row.target_instance_id]
            candidate_rows.append(
                {
                    "target_ref_index": target.target_ref_index,
                    "category_index": categories[row.rule_ref],
                    "criterion": criteria[row.rule_ref],
                    "bbox_xyxy": target.bbox,
                    "observations": [
                        {"observation_evidence_index": indexed[str(item["id"])], **item}
                        for item in _observations(row)
                        if item["id"] is not None
                    ],
                }
            )
        text = canonical_bytes(
            {
                "image_base64": req.image.content_base64,
                "prompts": [prompt.prompt for prompt in req.prompts],
                "candidates": candidate_rows,
                "other_evidence": [
                    item
                    for item in body.context.evidence_catalog
                    if item.evidence_ref.source != "observation"
                ],
                "tool_facts": [f for f in body.facts if f.fact_ref.source == "tool"],
            }
        ).decode()
        return RenderedRequest(
            logical_request_digest=digest(req),
            renderer_ref=self.revision,
            text=text,
        )


class ScopedObjectMatchRenderer(ObjectMatchRenderer):
    io_version = "n06-coordinate-object-match/1"  # type: ignore[assignment]

    @property
    def revision(self) -> AssetVersionRef:
        return AssetVersionRef(
            asset_id="coordinate-object-match-renderer",
            version="1",
            content_hash=byte_digest(Path(__file__).read_bytes()),
        )

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        body = req.payload
        if not isinstance(body, ScopedObjectMatchRequest):
            raise ValueError("requires coordinate object-match input")
        # Reuse the historical renderer's geometry and tool projection. The
        # lowered input contains no observations for any rule.
        legacy_task = ObjectMatchRequest.model_validate(
            body.model_dump(exclude={"evidence_protocol", "rule_observations"})
        )
        legacy_request = req.model_copy(update={"payload": legacy_task})
        physical = read_object(super().render(legacy_request).text)
        rows = {
            (row.target_instance_id, row.rule_ref): _observations(row)
            for row in body.rule_observations
        }
        for obj in body.objects:
            for index in obj.rule_set_index:
                pair = physical["questions"][
                    _pair_key(obj.object_id, obj.target_index, index)
                ]
                geometry, marker, tail = pair["instructions"].partition(
                    ". Final observations: []. Final tools: "
                )
                if not marker:
                    raise ValueError("legacy renderer omitted the observation boundary")
                facts = rows[obj.object_id, body.rule_set[index].rule_ref]
                pair["instructions"] = (
                    geometry
                    + ". Final observations: "
                    + canonical_bytes(facts).decode()
                    + ". Final tools: "
                    + tail
                )
        key = digest(req)
        physical["logical_request_digest"] = key
        return RenderedRequest(
            logical_request_digest=key,
            renderer_ref=self.revision,
            text=canonical_bytes(physical).decode(),
        )


class ScopedStage1ObjectMatcher(Stage1ObjectMatcher):
    io_version = ScopedObjectMatchRenderer.io_version  # type: ignore[assignment]
