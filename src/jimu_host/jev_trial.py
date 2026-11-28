"""Stage1 joint capability trial with the model's original selected options."""

import asyncio
from pathlib import Path
from typing import Any

from pydantic import Field

from jimu.contracts import (
    AdapterFailure,
    AssetVersionRef,
    FiniteScore,
    LogicalNodeRequest,
    NodeAdapterRequest,
    RenderedRequest,
)
from jimu.contracts.adapter_io import JEVInput
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.snapshot_values import CanonicalSnapshotModel

from .grounding import original_size
from .native import NativeClient, native_result
from .physical import LocalModelExchange, PhysicalArchive, byte_digest, read_object


def _questions(body: JEVInput, width: int, height: int) -> dict[str, dict[str, Any]]:
    by_cat = {r.category_id: r for r in body.candidates}
    by_index = {
        r.category_id: r.category_index for r in body.context.category_catalog.entries
    }
    rows = {r.target_instance_id: r for r in body.grounding}
    all_questions: dict[str, dict[str, Any]] = {}
    for target in body.context.target_catalog.entries:
        name = target.target_instance_id
        row = rows[name]
        if (
            row.target_ref_index != target.target_ref_index
            or row.target_kind != "OBJECT"
            or row.bbox is None
        ):
            raise ValueError("parking probe requires exact OBJECT geometry")
        grid = [
            round(v * 1000 / (width - 1 if i % 2 == 0 else height - 1))
            for i, v in enumerate(row.bbox)
        ]
        facts = {
            f.fact_id: f for f in body.facts if f.fact_ref.target_instance_id == name
        }
        indexed = []
        options = []
        for e in body.context.evidence_catalog:
            ref = e.evidence_ref
            if ref.source == "visual" and ref.evidence_id == row.visual_anchor:
                indexed.append(
                    {"source": "visual", "index": e.evidence_index, "xyxy": row.bbox}
                )
                options.append(
                    {"key": f"visual/{e.evidence_index}", "region": {"box": grid}}
                )
            elif ref.source == "observation" and ref.target_instance_id == name:
                f = facts.get(ref.fact_id)
                if f is None or f.fact_ref.field_key != ref.field_key:
                    raise ValueError("missing final observation for cited index")
                indexed.append(
                    {
                        "source": "observation",
                        "index": e.evidence_index,
                        "field": ref.field_key,
                        "status": f.status,
                        "value": f.value,
                    }
                )
                options.append(
                    {
                        "key": f"observation/{e.evidence_index}",
                        "text": (
                            f"The issued target's final {ref.field_key} "
                            f"observation is {f.status} {f.value}."
                        ),
                    }
                )
        if body.tool_execution.entries or body.context.tool_refs:
            raise ValueError(
                "this approved parking trial requires an empty tool catalog"
            )
        prefix = f"t{target.target_ref_index}"
        header = (
            f"Inspect only target {target.target_ref_index} "
            f"at original xyxy {row.bbox} "
            f"in this {width}x{height} image. Issued evidence: "
            + canonical_bytes(indexed).decode()
            + ". "
        )
        cats = sorted(
            (
                e.category_id
                for e in body.context.active_evaluations
                if e.target_instance_id == name
            ),
            key=by_index.__getitem__,
        )
        definitions = []
        for cat in cats:
            semantics = by_cat[cat].candidate_definition.get("when")
            if not isinstance(semantics, str) or not semantics:
                raise ValueError("unsupported issued parking candidate definition")
            definitions.append(semantics)
            pre = f"{prefix}/c{by_index[cat]}"
            premise = header + "Evaluate this criterion: " + semantics
            all_questions[pre + "/score"] = {
                "type": "noul",
                "region": {"box": grid},
                "instructions": premise,
            }
            all_questions[pre + "/evidence"] = {
                "type": "choice",
                "instructions": premise
                + ". Select one issued item that supports this criterion, or abstain.",
                "options": [
                    *options,
                    {"key": "none", "text": "No item supports this criterion."},
                    {"abstain": True},
                ],
            }
            texts = [
                {
                    "key": "supports",
                    "text": (
                        "The visible geometry of this target "
                        "supports the stated criterion."
                    ),
                },
                {
                    "key": "contradicts",
                    "text": (
                        "The visible geometry of this target "
                        "contradicts the stated criterion."
                    ),
                },
                {
                    "key": "none",
                    "text": "The available evidence is insufficient to tell.",
                },
                {"abstain": True},
            ]
            all_questions[pre + "/reason_option"] = {
                "type": "choice",
                "instructions": premise
                + ". Select an evidence-consistent statement or abstain.",
                "options": texts,
            }
        all_questions[prefix + "/none"] = {
            "type": "noul",
            "region": {"box": grid},
            "instructions": header
            + "None of these violations holds for this target: "
            + canonical_bytes(definitions).decode(),
        }
        # Wrong-anchor controls are separate from the issued evidence.
        other = next(
            (r for r in rows.values() if r.target_instance_id != name and r.bbox), None
        )
        if other is not None and other.bbox is not None:
            wrong = [
                round(v * 1000 / (width - 1 if i % 2 == 0 else height - 1))
                for i, v in enumerate(other.bbox)
            ]
            all_questions[prefix + "/control_wrong_anchor"] = {
                "type": "choice",
                "instructions": header
                + (
                    "Select the issued target region only if this offered region "
                    "matches it; otherwise abstain."
                ),
                "options": [
                    {"key": "other_region", "region": {"box": wrong}},
                    {"key": "none", "text": "The region does not match."},
                    {"abstain": True},
                ],
            }
    return all_questions


class NativeChoice(CanonicalSnapshotModel):
    choice: str | None
    valid: bool
    abstain: FiniteScore
    probabilities: dict[str, FiniteScore]
    confidence: FiniteScore
    latency_s: float = Field(ge=0)
    latency_total_s: float | None = Field(default=None, ge=0)
    score: None = None


class NativeProposition(CanonicalSnapshotModel):
    noul: FiniteScore
    latency_s: float = Field(ge=0)
    latency_total_s: float | None = Field(default=None, ge=0)


def selected_option(question: dict[str, Any], answer: dict[str, Any]) -> str | None:
    result = NativeChoice.model_validate(answer)
    key = result.choice
    valid = {opt["key"] for opt in question["options"] if "key" in opt}
    if not result.valid or key is None:
        return None
    if key not in valid or set(result.probabilities) != valid:
        raise ValueError("native choice differs from the issued options")
    if key == "none" or result.abstain >= result.probabilities[key]:
        return None
    return str(key)


class TrialRenderer:
    @property
    def revision(self) -> AssetVersionRef:
        return AssetVersionRef(
            asset_id="n06-stage1-joint-trial",
            version="1",
            content_hash=byte_digest(Path(__file__).read_bytes()),
        )

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        if not isinstance(req.payload, JEVInput):
            raise ValueError("requires an issued JEV request")
        size = original_size(req.image.content_base64)
        wire = canonical_bytes(
            {
                "image_digest": req.image.image_input_digest,
                "image_base64": req.image.content_base64,
                "questions": _questions(req.payload, *size),
            }
        )
        return RenderedRequest(
            logical_request_digest=digest(req),
            renderer_ref=self.revision,
            text=wire.decode(),
        )


class Stage1JointTrial:
    def __init__(
        self, client: NativeClient, renderer: TrialRenderer, archive: PhysicalArchive
    ):
        self.client, self.renderer, self.archive = client, renderer, archive

    async def invoke(self, request: NodeAdapterRequest) -> AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        r = self.renderer.render(req.logical)
        if (
            req.key.stage != "n06"
            or req.rendered != r
            or req.key.logical_request_digest != r.logical_request_digest
            or req.key.image_execution_id != req.logical.image.image_execution_id
            or req.key.deployment_digest != req.logical.deployment_digest
        ):
            raise ValueError("N06 physical trial dispatch mismatch")
        self.archive.put(canonical_bytes(req.logical))
        payload = r.text.encode()
        request_ref = self.archive.put(payload)
        key = digest(req.key)
        response_ref = None
        try:
            raw = await asyncio.to_thread(self.client.infer, key, payload)
            response_ref = self.archive.put(raw)
            answered = native_result(raw, key, request_ref)
            questions = read_object(payload)["questions"]
            if set(answered) != set(questions):
                raise ValueError("Stage1 did not return every issued question")
            fields = {
                k: (
                    {"answer": NativeProposition.model_validate(v).noul}
                    if questions[k]["type"] == "noul"
                    else {"restricted_choice": selected_option(questions[k], v)}
                )
                for k, v in answered.items()
            }
            report = {"status": "trial_only", "fields": fields}
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            report = {"status": "trial_failed", "failure": str(exc)}
        self.archive.record_local(
            LocalModelExchange(
                origin=self.client.origin,
                key=req.key,
                request_digest=request_ref,
                response_digest=response_ref,
                interpretation_digest=self.archive.put(canonical_bytes(report)),
            )
        )
        # The approved trial has no WP-A2 reasoning projection.
        return AdapterFailure(key=req.key, failure="request_failed", retryable=False)
