"""Apply native calibrated gates to explicitly issued Rule revisions."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

from pydantic import ConfigDict, Field, field_validator, model_validator

from jimu.contracts import (
    AdapterFailure,
    AssetVersionRef,
    CompiledBundle,
    FiniteScore,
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
from jimu.contracts.snapshot_values import CanonicalSnapshotModel, Identifier
from jimu.runtime.adapters import InstalledSlot

from .native import NativeClient, native_result
from .physical import LocalModelExchange, PhysicalArchive, byte_digest, read_object


class RouteBinding(CanonicalSnapshotModel):
    rule_ref: AssetVersionRef
    subject_ref: AssetVersionRef
    label: Identifier


@dataclass(frozen=True)
class RoutingApproval:
    """Installed independently of the release whose selectors are being checked."""

    master_ref: AssetVersionRef
    bindings: tuple[RouteBinding, ...]

    def check(self, master: AssetVersionRef, bindings: list[RouteBinding]) -> None:
        if master != self.master_ref or tuple(bindings) != self.bindings:
            raise ValueError(
                "N02 Master or Rule/Subject/label outside deployment scope"
            )


def _approved_v1(asset_id: str, sha: str) -> AssetVersionRef:
    return AssetVersionRef(asset_id=asset_id, version="1", content_hash="sha256:" + sha)


_PARKING_SUBJECT = _approved_v1(
    "non_motor_vehicle",
    "379c9c11286a7678a96b5b65271265b246d1f5b367f2e335df36904d461cd6f7",
)
PARKING_APPROVAL = RoutingApproval(
    _approved_v1(
        "parking-subject-selection",
        "6ff28b69efbbbb6dd7f7b1ac535b5a65ec656230723339d45fe47e07e97a7b5b",
    ),
    tuple(
        RouteBinding(
            rule_ref=_approved_v1(rule_id, sha),
            subject_ref=_PARKING_SUBJECT,
            label="non_motor_vehicle",
        )
        for rule_id, sha in (
            (
                "parking_outside_marked_bay",
                "ae066936a5acede3b13f4d99b61e58058a855e7317e137143e9d1cfbf17e4b8c",
            ),
            (
                "parking_wheel_on_tactile_paving",
                "2b60deec67e8fd28f2bf40ff44303510b192bf9da9e9690419f91fad7ab9fce3",
            ),
        )
    ),
)


class SceneSelection(CanonicalSnapshotModel):
    model_config = ConfigDict(protected_namespaces=("model_validate", "model_dump"))
    purpose: Literal["n02_selection"]
    schema_version: Literal["parking-trigger/1", "person-visual-trigger/1"]
    policy_ref: AssetVersionRef
    model_ref: AssetVersionRef
    calibration_ref: AssetVersionRef
    allowed_reasons: list[Literal["threshold", "conservative_margin"]]
    bindings: list[RouteBinding] = Field(min_length=1)

    @field_validator("bindings")
    @classmethod
    def order_bindings(cls, bindings: list[RouteBinding]) -> list[RouteBinding]:
        return sorted(
            bindings, key=lambda b: (b.rule_ref.asset_id, b.subject_ref.asset_id)
        )

    @model_validator(mode="after")
    def check(self) -> Self:
        reasons = (
            ["threshold", "conservative_margin"]
            if self.schema_version == "parking-trigger/1"
            else ["threshold"]
        )
        if self.allowed_reasons != reasons:
            raise ValueError("unknown scene selection policy")
        require_unique((b.rule_ref.asset_id for b in self.bindings), "trigger rule")
        return self

    def declaration(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "purpose": self.purpose,
            "eligible_reasons": list(self.allowed_reasons),
            "rules": [
                {
                    "rule_id": b.rule_ref.asset_id,
                    "subject_id": b.subject_ref.asset_id,
                    "label": b.label,
                }
                for b in self.bindings
            ],
            "binding_digest": digest(self),
        }


class TriggerRenderer:
    def __init__(self, prompt_ref: AssetVersionRef, selection: SceneSelection):
        self.prompt_ref = revalidate(AssetVersionRef, prompt_ref)
        self.selection = revalidate(SceneSelection, selection)
        self._issued_rules_digest: str | None = None
        self._revision = AssetVersionRef(
            asset_id="stage1-router-renderer",
            version="1",
            content_hash=digest(
                [
                    self.prompt_ref,
                    self.selection,
                    byte_digest(Path(__file__).read_bytes()),
                ]
            ),
        )

    @property
    def revision(self) -> AssetVersionRef:
        return self._revision

    @classmethod
    def from_bundle(
        cls,
        bundle: CompiledBundle,
        prompt_ref: AssetVersionRef,
        *,
        model_ref: AssetVersionRef,
        calibration_ref: AssetVersionRef,
        policy_ref: AssetVersionRef,
    ) -> Self:
        from jimu.contracts import GraphEngineeringManifest

        graph = revalidate(CompiledBundle, bundle).engineering_manifest
        if not isinstance(graph, GraphEngineeringManifest):
            raise ValueError("graph engineering manifest required")
        matches = [
            p for p in graph.prompts if p.prompt.get("purpose") == "n02_selection"
        ]
        if len(matches) != 1 or matches[0].asset_ref != prompt_ref:
            raise ValueError("issued N02 scene prompt unavailable")
        clause = matches[0].prompt
        rows = clause.get("rules")
        if not isinstance(rows, list) or not rows:
            raise ValueError("missing scene rule selectors")
        rules = {r.rule_ref.asset_id: r for r in graph.selection}
        bindings = []
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("rule_id"), str):
                raise ValueError("invalid scene rule selector")
            rule = rules.get(str(row["rule_id"]))
            subjects = (
                []
                if rule is None
                else [
                    s
                    for s in rule.applicable_subject_refs
                    if s.asset_id == row.get("subject_id")
                ]
            )
            if rule is None or len(subjects) != 1:
                raise ValueError("unresolved typed scene rule/subject")
            bindings.append(
                RouteBinding.model_validate(
                    {
                        "subject_ref": subjects[0],
                        "rule_ref": rule.rule_ref,
                        "label": row.get("label"),
                    }
                )
            )
        selection = SceneSelection.model_validate(
            {
                "purpose": clause.get("purpose"),
                "schema_version": clause.get("schema_version"),
                "policy_ref": policy_ref,
                "model_ref": model_ref,
                "calibration_ref": calibration_ref,
                "allowed_reasons": clause.get("eligible_reasons"),
                "bindings": bindings,
            }
        )
        if selection.declaration() != clause:
            raise ValueError("scene binding digest or selection differs")
        renderer = cls(prompt_ref, selection)
        renderer._issued_rules_digest = digest(graph.selection)
        return renderer

    def checked(self, req: LogicalNodeRequest) -> TriggerInput:
        payload = req.payload
        matches = [p for p in req.prompts if p.asset_ref == self.prompt_ref]
        if (
            not isinstance(payload, TriggerInput)
            or len(matches) != 1
            or matches[0].prompt != self.selection.declaration()
        ):
            raise ValueError("selected scene prompt revision/body unavailable")
        if self._issued_rules_digest != digest(payload.rules):
            raise ValueError("N02 rules differ from the verified bundle's active scope")
        rules = {r.rule_ref.asset_id: r for r in payload.rules}
        for b in self.selection.bindings:
            r = rules.get(b.rule_ref.asset_id)
            # A disabled rule is outside this dispatch. Reused IDs require exact pins.
            if r is not None and (
                b.rule_ref != r.rule_ref
                or b.subject_ref not in r.applicable_subject_refs
            ):
                raise ValueError("stale trigger rule or subject reference")
        return payload

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        self.checked(req)
        return RenderedRequest(
            logical_request_digest=digest(req),
            renderer_ref=self.revision,
            text=canonical_bytes(
                {
                    "image_digest": req.image.image_input_digest,
                    "image_base64": req.image.content_base64,
                    "fixed": False,
                }
            ).decode(),
        )


class RouterQuestion(CanonicalSnapshotModel):
    question_id: Identifier
    need_probability: FiniteScore | None
    selected: bool
    selection_reason: Identifier
    question: str


class RouterObject(CanonicalSnapshotModel):
    target_type: Identifier
    presence_probability: FiniteScore
    route_enabled: bool
    selection_reason: Identifier
    questions: list[RouterQuestion]


class NativeRouting(CanonicalSnapshotModel):
    model_config = ConfigDict(protected_namespaces=("model_validate", "model_dump"))
    schema_version: Literal["routing/1.0"]
    policy_version: Identifier
    objects: list[RouterObject]
    model_id: Identifier
    latency_s: float = Field(ge=0)


class RouteUnavailable(ValueError):
    """The installed router cannot establish a result for the issued scope."""


class Stage1Trigger:
    def __init__(
        self,
        bundle: CompiledBundle,
        prompt_ref: AssetVersionRef,
        client: NativeClient,
        calibration: bytes,
        archive: PhysicalArchive,
        *,
        approval: RoutingApproval = PARKING_APPROVAL,
    ) -> None:
        def installed_ref(
            name: str, version_key: str, hash_key: str
        ) -> AssetVersionRef:
            version = client.ready.get(version_key)
            sha = client.ready.get(hash_key)
            if not isinstance(version, str) or not isinstance(sha, str):
                raise ValueError("missing installed Stage1 revision")
            return AssetVersionRef(
                asset_id=name, version=version, content_hash="sha256:" + sha
            )

        model_ref = installed_ref(
            "stage1-trained-router", "checkpoint_version", "model_id"
        )
        policy_ref = installed_ref(
            "stage1-inspection-routing", "policy_version", "policy_hash"
        )
        calibration_ref = AssetVersionRef(
            asset_id="stage1-presence-calibration",
            version="1",
            content_hash=byte_digest(calibration),
        )
        renderer = TriggerRenderer.from_bundle(
            bundle,
            prompt_ref,
            model_ref=model_ref,
            calibration_ref=calibration_ref,
            policy_ref=policy_ref,
        )
        approval.check(renderer.prompt_ref, renderer.selection.bindings)
        self.renderer, self.client, self.archive = renderer, client, archive
        config = renderer.selection
        self.cal = read_object(calibration)
        self.gates = {
            key.removeprefix("presence."): v
            for key, v in self.cal["gates"].items()
            if key.startswith("presence.")
        }
        installed = {
            "model_id": self.cal["model_id"],
            "checkpoint_version": model_ref.version,
            "policy_hash": self.cal["policy_hash"],
            "policy_version": policy_ref.version,
            "calibration_digest": byte_digest(calibration),
            "margin": self.cal["margin"],
            "gates": self.gates,
        }
        if (
            installed != client.ready
            or config.calibration_ref.content_hash != byte_digest(calibration)
            or config.policy_ref.content_hash != "sha256:" + self.cal["policy_hash"]
            or config.model_ref.content_hash != "sha256:" + self.cal["model_id"]
            or any(b.label not in self.gates for b in config.bindings)
        ):
            raise ValueError("Stage1 installation or calibrated subject lock mismatch")
        self.binding = self.descriptor(renderer, client.origin)
        from jimu.contracts import GraphEngineeringManifest

        manifest = bundle.engineering_manifest
        if (
            not isinstance(manifest, GraphEngineeringManifest)
            or self.binding not in manifest.graph.bindings
        ):
            raise ValueError(
                "bundle N02 engineering slot differs from installed router"
            )
        archive.put(calibration)

    @staticmethod
    def descriptor(renderer: TriggerRenderer, origin: str) -> NodeAdapterBinding:
        cfg = renderer.selection
        root = Path(__file__).parent
        adapter_ref = AssetVersionRef(
            asset_id="stage1-n02-adapter",
            version="1",
            content_hash=digest(
                [
                    byte_digest((root / name).read_bytes())
                    for name in ("stage1_worker.py", "native.py", "stage1_trigger.py")
                ]
            ),
        )
        impl = AssetVersionRef(
            asset_id="stage1-n02-" + origin,
            version="1",
            content_hash=digest(
                [
                    origin,
                    adapter_ref,
                    renderer.revision,
                    cfg.calibration_ref,
                    cfg.policy_ref,
                ]
            ),
        )
        return NodeAdapterBinding(
            stage="n02",
            slot_id="n02",
            io_version="M3.1/1",
            adapter_ref=adapter_ref,
            renderer_ref=renderer.revision,
            implementation_ref=impl,
            model_binding_ref=cfg.model_ref,
        )

    def slot(self) -> InstalledSlot:
        return InstalledSlot(self.binding, self, self.renderer)

    def _matches(
        self, raw: NativeRouting, body: TriggerInput, audit: list[object]
    ) -> MatchedRuleSet:
        cfg = self.renderer.selection
        if (
            raw.policy_version != cfg.policy_ref.version
            or "sha256:" + raw.model_id != cfg.model_ref.content_hash
        ):
            raise ValueError("router policy/model mismatch")
        require_unique((r.target_type for r in raw.objects), "native subject")
        objects = {o.target_type: o for o in raw.objects}
        if set(objects) != set(self.gates):
            raise ValueError("missing or extra native subject gate")
        issued = {r.rule_ref.asset_id for r in body.rules}
        bindings = {b.rule_ref.asset_id: b for b in cfg.bindings}
        matches = []
        for rule in sorted(issued):
            b = bindings[rule]
            obj = objects[b.label]
            gate = self.gates[b.label]
            threshold, margin = gate["threshold"], self.cal["margin"]
            prob = obj.presence_probability
            # Verify the native reason and probability against the exact calibration.
            if gate["fallback"]:
                expected = "insufficient_evidence"
            elif prob >= threshold:
                expected = "threshold"
            elif prob >= max(0, threshold - margin):
                expected = "conservative_margin"
            else:
                expected = "below_threshold"
            audit.append(
                {
                    "rule_ref": b.rule_ref,
                    "subject_ref": b.subject_ref,
                    "label": b.label,
                    "threshold": threshold,
                    "margin": margin,
                    "score": prob,
                    "reason": obj.selection_reason,
                    "route_enabled": obj.route_enabled,
                }
            )
            if expected != obj.selection_reason or obj.route_enabled != (
                expected != "below_threshold"
            ):
                raise ValueError("native reason differs from calibration")
            if expected == "insufficient_evidence":
                raise RouteUnavailable(
                    "insufficient calibrated evidence for issued subject"
                )
            if obj.route_enabled and expected not in cfg.allowed_reasons:
                raise RouteUnavailable("native gate below the issued scene threshold")
            if obj.route_enabled:
                matches.append(
                    RuleMatch(rule_ref=b.rule_ref, subject_refs=[b.subject_ref])
                )
        return MatchedRuleSet(matches=matches)

    async def select(
        self, request: NodeAdapterRequest
    ) -> TriggerReply | AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        body = self.renderer.checked(req.logical)
        rendered = self.renderer.render(req.logical)
        if (
            req.key.stage != "n02"
            or req.key.logical_request_digest != rendered.logical_request_digest
            or req.logical.image.image_execution_id != req.key.image_execution_id
            or req.logical.deployment_digest != req.key.deployment_digest
            or req.logical.role_ref != self.binding.implementation_ref
            or req.rendered != rendered
        ):
            raise ValueError("N02 physical dispatch mismatch")
        raw = rendered.text.encode()
        request_ref = self.archive.put(raw)
        key = digest(req.key)
        audit: list[object] = []
        response_ref = None
        try:
            supported = {
                (b.rule_ref, b.subject_ref) for b in self.renderer.selection.bindings
            }
            missing = sorted(
                (r.rule_ref.asset_id, s.asset_id)
                for r in body.rules
                for s in r.applicable_subject_refs
                if (r.rule_ref, s) not in supported
            )
            if missing:
                audit.append({"unsupported_rule_subjects": missing})
                raise RouteUnavailable("insufficient_capability")
            response = await asyncio.to_thread(self.client.infer, key, raw)
            response_ref = self.archive.put(response)
            result = self._matches(
                NativeRouting.model_validate(native_result(response, key, request_ref)),
                body,
                audit,
            )
            reply: TriggerReply | AdapterFailure = TriggerReply(
                key=req.key, matched=result
            )
        except RouteUnavailable as exc:
            audit.append({"failure": str(exc)})
            reply = AdapterFailure(
                key=req.key,
                failure="unavailable",
                retryable=False,
            )
        except (KeyError, TypeError, ValueError, OSError, RuntimeError) as exc:
            audit.append({"failure": str(exc)})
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
