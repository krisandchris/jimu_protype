"""Versioned image-level candidate selection for Stage1 hosts."""

import asyncio
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator

from jimu.contracts import (
    AdapterFailure,
    AssetVersionRef,
    CompiledBundle,
    FiniteScore,
    GraphEngineeringManifest,
    LogicalNodeRequest,
    MatchedRuleSet,
    NodeAdapterBinding,
    NodeAdapterRequest,
    RenderedRequest,
    RuleMatch,
    TriggerReply,
)
from jimu.contracts.adapter_io import TriggerInput
from jimu.contracts.base import require_unique, revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.graph_engineering import RuleSelectionSemantics
from jimu.contracts.snapshot_values import CanonicalSnapshotModel
from jimu.runtime.adapters import InstalledSlot

from .jev_trial import NativeProposition
from .native import NativeClient, NativeWorkerUnavailable, native_result
from .physical import LocalModelExchange, PhysicalArchive, byte_digest
from .stage1_trigger import NativeRouting, RouteUnavailable, SceneSelection

SelectionMode = Literal["subject", "rule_probability"]
RuleSubject = tuple[AssetVersionRef, AssetVersionRef]


class SelectionConfig(CanonicalSnapshotModel):
    purpose: Literal["n02_selection"] = "n02_selection"
    protocol: Literal["stage1-n02-selection/2"] = "stage1-n02-selection/2"
    mode: SelectionMode = "subject"
    approved_scope: SceneSelection
    scoring_model_ref: AssetVersionRef | None = None
    rule_threshold: FiniteScore | None = None
    rule_calibration: Literal["uncalibrated"] | None = None

    @model_validator(mode="after")
    def check_mode(self) -> Self:
        fields = (self.scoring_model_ref, self.rule_threshold, self.rule_calibration)
        if self.mode == "subject" and any(value is not None for value in fields):
            raise ValueError("subject mode has no rule scoring policy")
        if self.mode == "rule_probability" and any(value is None for value in fields):
            raise ValueError("rule scoring requires a model and uncalibrated threshold")
        return self

    def declaration(self) -> dict[str, object]:
        return {
            "purpose": self.purpose,
            "protocol": self.protocol,
            "mode": self.mode,
            "rule_threshold": self.rule_threshold,
            "rule_calibration": self.rule_calibration,
            "selection_digest": digest(self),
        }


class SelectionRenderer:
    io_version = "stage1-n02-selection/2"

    def __init__(self, master: AssetVersionRef, config: SelectionConfig):
        self.master = master
        self.config = config
        self.revision = AssetVersionRef(
            asset_id="stage1-n02-selection-renderer",
            version="2",
            content_hash=digest(
                [master, config, byte_digest(Path(__file__).read_bytes())]
            ),
        )

    def questions(
        self, rules: list[RuleSelectionSemantics]
    ) -> dict[str, dict[str, str]]:
        labels = {b.subject_ref: b.label for b in self.config.approved_scope.bindings}
        return {
            digest([r.rule_ref, r.applicable_subject_refs]): {
                "type": "noul",
                "instructions": (
                    "In the whole image, is there at least one applicable subject "
                    "showing visible signs of this candidate condition, worth sending "
                    "to localization for closer inspection? Applicable subjects: "
                    + ", ".join(
                        labels.get(s, s.asset_id) for s in r.applicable_subject_refs
                    )
                    + ". Candidate condition: "
                    + canonical_bytes(r.candidate_definition).decode()
                ),
            }
            for r in rules
        }

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        payload = req.payload
        prompts = [p.prompt for p in req.prompts if p.asset_ref == self.master]
        if not isinstance(payload, TriggerInput) or prompts != [
            self.config.declaration()
        ]:
            raise ValueError("N02 request differs from its published mode")
        body: dict[str, object] = {
            "image_digest": req.image.image_input_digest,
            "image_base64": req.image.content_base64,
        }
        if self.config.mode == "rule_probability":
            body["questions"] = self.questions(payload.rules)
        else:
            body["fixed"] = False
        return RenderedRequest(
            logical_request_digest=digest(req),
            renderer_ref=self.revision,
            text=canonical_bytes(body).decode(),
        )


class Stage1Selection:
    io_version = SelectionRenderer.io_version

    def __init__(
        self,
        bundle: CompiledBundle,
        renderer: SelectionRenderer,
        client: NativeClient,
        expected_ready: dict[str, object],
        archive: PhysicalArchive,
        *,
        approved_bindings: SceneSelection,
        scoring_code: dict[str, str] | None = None,
    ):
        graph = revalidate(CompiledBundle, bundle).engineering_manifest
        config = revalidate(SelectionConfig, renderer.config)
        binding = self.descriptor(renderer, client.origin)
        if (
            not isinstance(graph, GraphEngineeringManifest)
            or binding not in graph.graph.bindings
            or [p.prompt for p in graph.prompts if p.asset_ref == renderer.master]
            != [config.declaration()]
            or config.approved_scope != approved_bindings
            or client.ready != expected_ready
        ):
            raise ValueError(
                "N02 selection installation differs from its approved release"
            )
        if config.mode == "rule_probability":
            if config.scoring_model_ref is None or (
                expected_ready.get("native_api") != "MSO1.system_one"
                or config.scoring_model_ref.content_hash
                != digest([expected_ready, scoring_code])
            ):
                raise ValueError("wrong Stage1 proposition model")
        else:
            scope = config.approved_scope
            if (
                expected_ready.get("calibration_digest")
                != scope.calibration_ref.content_hash
                or expected_ready.get("policy_hash")
                != scope.policy_ref.content_hash[7:]
                or expected_ready.get("model_id") != scope.model_ref.content_hash[7:]
                or expected_ready.get("policy_version") != scope.policy_ref.version
                or expected_ready.get("checkpoint_version") != scope.model_ref.version
            ):
                raise ValueError("wrong Stage1 presence model or calibration")
        self.binding, self.renderer, self.client, self.archive = (
            binding,
            renderer,
            client,
            archive,
        )
        self.rules = graph.selection
        self.ready = canonical_bytes(expected_ready)
        archive.put(canonical_bytes(config))
        archive.put(self.ready)
        if scoring_code is not None:
            archive.put(canonical_bytes(scoring_code))

    @staticmethod
    def descriptor(renderer: SelectionRenderer, origin: str) -> NodeAdapterBinding:
        cfg = renderer.config
        adapter = AssetVersionRef(
            asset_id="stage1-n02-selection-adapter",
            version="2",
            content_hash=byte_digest(Path(__file__).read_bytes()),
        )
        model = cfg.scoring_model_ref or cfg.approved_scope.model_ref
        return NodeAdapterBinding(
            stage="n02",
            slot_id="n02",
            io_version="stage1-n02-selection/2",
            adapter_ref=adapter,
            renderer_ref=renderer.revision,
            model_binding_ref=model,
            implementation_ref=AssetVersionRef(
                asset_id="stage1-n02-selection-" + origin,
                version="2",
                content_hash=digest([renderer.revision, adapter, model]),
            ),
        )

    def slot(self) -> InstalledSlot:
        return InstalledSlot(self.binding, self, self.renderer)

    def _subjects(
        self, answer: object, audit: dict[str, object]
    ) -> set[AssetVersionRef]:
        raw = NativeRouting.model_validate(answer)
        ready = self.client.ready
        scope = self.renderer.config.approved_scope
        gates = ready["gates"]
        margin = ready["margin"]
        if not isinstance(gates, dict) or type(margin) not in (int, float):
            raise ValueError("malformed installed presence calibration")
        require_unique((row.target_type for row in raw.objects), "native subject")
        if raw.policy_version != scope.policy_ref.version or (
            "sha256:" + raw.model_id != scope.model_ref.content_hash
        ):
            raise ValueError("unexpected native model revision")
        observed = {row.target_type for row in raw.objects}
        if observed - gates.keys():
            raise ValueError("unexpected native subject labels")
        labels = {b.label for b in scope.bindings}
        if not labels <= gates.keys() or not labels <= observed:
            raise RouteUnavailable("required subject labels outside model coverage")
        detected = set()
        observations: list[dict[str, object]] = []
        audit["presence"] = observations
        for row in raw.objects:
            threshold = gates[row.target_type]["threshold"]
            reason = (
                "insufficient_evidence"
                if gates[row.target_type]["fallback"]
                else "threshold"
                if row.presence_probability >= threshold
                else "conservative_margin"
                if row.presence_probability >= max(0, threshold - margin)
                else "below_threshold"
            )
            if row.selection_reason != reason or row.route_enabled != (
                reason != "below_threshold"
            ):
                raise ValueError("invalid calibrated subject disposition")
            if row.target_type not in labels:
                continue
            observations.append(
                dict(
                    label=row.target_type,
                    score=row.presence_probability,
                    threshold=threshold,
                    margin=margin,
                    reason=reason,
                )
            )
            if reason == "insufficient_evidence":
                raise RouteUnavailable("insufficient calibrated subject evidence")
            if reason in scope.allowed_reasons:
                detected.add(row.target_type)
            elif row.route_enabled:
                raise RouteUnavailable("unsupported calibrated subject gate")
        subjects = {b.subject_ref for b in scope.bindings if b.label in detected}
        audit["detected_subjects"] = sorted(subjects, key=lambda s: s.asset_id)
        return subjects

    async def select(
        self, request: NodeAdapterRequest
    ) -> TriggerReply | AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        rendered = self.renderer.render(req.logical)
        if (
            req.rendered != rendered
            or req.key.stage != "n02"
            or req.key.logical_request_digest != rendered.logical_request_digest
            or req.logical.role_ref != self.binding.implementation_ref
            or req.logical.image.image_execution_id != req.key.image_execution_id
            or req.logical.deployment_digest != req.key.deployment_digest
        ):
            raise ValueError("foreign N02 dispatch")
        payload = req.logical.payload
        assert isinstance(payload, TriggerInput)
        config = self.renderer.config
        wire = rendered.text.encode()
        request_ref = self.archive.put(wire)
        self.archive.put(canonical_bytes(req.logical))
        key = digest(req.key)
        response_ref = None
        audit: dict[str, object] = {
            "mode": config.mode,
            "master": self.renderer.master,
            "selection_digest": digest(config),
        }
        try:
            if payload.rules != self.rules:
                raise ValueError("N02 rules differ from sealed scope")
            allowed = {
                (b.rule_ref, b.subject_ref) for b in config.approved_scope.bindings
            }
            issued = {
                (r.rule_ref, s) for r in self.rules for s in r.applicable_subject_refs
            }
            if (
                not issued <= allowed
                or canonical_bytes(self.client.ready) != self.ready
            ):
                raise RouteUnavailable(
                    "unapproved Rule/Subject or unavailable model revision"
                )
            raw = await asyncio.to_thread(self.client.infer, key, wire)
            response_ref = self.archive.put(raw)
            answer = native_result(raw, key, request_ref)
            if config.mode == "subject":
                detected = self._subjects(answer, audit)
                selected = {(r, s) for r, s in issued if s in detected}
            else:
                questions = self.renderer.questions(self.rules)
                if set(answer) != questions.keys():
                    raise ValueError("missing or extra rule proposition answer")
                threshold = config.rule_threshold
                assert threshold is not None
                selected = set()
                rows = []
                for rule in self.rules:
                    subjects = rule.applicable_subject_refs
                    qid = digest([rule.rule_ref, subjects])
                    score = NativeProposition.model_validate(answer[qid]).noul
                    hit = score >= threshold
                    rows.append(
                        dict(
                            rule_ref=rule.rule_ref,
                            subject_refs=subjects,
                            question_id=qid,
                            score=score,
                            matched=hit,
                        )
                    )
                    if hit:
                        selected.update((rule.rule_ref, s) for s in subjects)
                audit.update(
                    score_source="MSO1.system_one/noul",
                    calibration="uncalibrated",
                    threshold=threshold,
                    rules=rows,
                )
            matched = MatchedRuleSet(
                matches=[
                    RuleMatch(
                        rule_ref=r.rule_ref,
                        subject_refs=[
                            s
                            for s in r.applicable_subject_refs
                            if (r.rule_ref, s) in selected
                        ],
                    )
                    for r in sorted(self.rules, key=lambda r: r.rule_ref.asset_id)
                    if any(
                        (r.rule_ref, s) in selected for s in r.applicable_subject_refs
                    )
                ]
            )
            audit["matched"] = matched
            reply: TriggerReply | AdapterFailure = TriggerReply(
                key=req.key, matched=matched
            )
        except (RouteUnavailable, NativeWorkerUnavailable) as exc:
            audit["failure"] = str(exc)
            reply = AdapterFailure(key=req.key, failure="unavailable", retryable=False)
        except (ValueError, TypeError, KeyError, RuntimeError, OSError) as exc:
            audit["failure"] = str(exc)
            reply = AdapterFailure(
                key=req.key, failure="request_failed", retryable=False
            )
        self.archive.record_local(
            LocalModelExchange(
                origin=self.client.origin,
                key=req.key,
                request_digest=request_ref,
                response_digest=response_ref,
                interpretation_digest=self.archive.put(canonical_bytes(audit)),
            )
        )
        return reply
