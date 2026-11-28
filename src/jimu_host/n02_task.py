"""Stage1 dual-capability slot. The platform supplies the mode per image."""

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
    N02SubjectSelection,
    NodeAdapterBinding,
    NodeAdapterRequest,
    RenderedRequest,
    TaskImageExecutionInput,
    TriggerInput,
    TriggerReply,
)
from jimu.contracts.base import require_unique, revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.snapshot_values import CanonicalSnapshotModel
from jimu.runtime.adapters import InstalledSlot

from .n02_task_native import (
    MissingPropositionScore,
    joint_scores,
    proposition_questions,
    router_subjects,
)
from .native import NativeClient, NativeWorkerUnavailable, native_result
from .physical import LocalModelExchange, PhysicalArchive, byte_digest
from .stage1_trigger import RouteUnavailable


class SubjectLabel(CanonicalSnapshotModel):
    subject_ref: AssetVersionRef
    native_label: str


class TaskSelectionPolicy(CanonicalSnapshotModel):
    router_model_ref: AssetVersionRef
    router_policy_ref: AssetVersionRef
    router_calibration_ref: AssetVersionRef
    scoring_model_ref: AssetVersionRef
    subject_labels: list[SubjectLabel]
    router_reasons: list[Literal["threshold", "conservative_margin"]]
    subject_threshold: FiniteScore
    rule_threshold: FiniteScore

    @model_validator(mode="after")
    def check_subject_labels(self) -> Self:
        require_unique(
            (s.subject_ref for s in self.subject_labels), "N02 mapped subject"
        )
        require_unique(
            (s.native_label for s in self.subject_labels), "N02 mapped label"
        )
        if self.router_reasons not in (
            ["threshold"],
            ["threshold", "conservative_margin"],
        ):
            raise ValueError("invalid subject gate reasons")
        return self

    def declaration(self) -> dict[str, object]:
        return dict(
            purpose="n02_selection",
            protocol="stage1-n02-selection/4",
            supported_modes=["subject", "rule_probability"],
            default_mode="subject",
            selection_digest=digest(self),
            subject_threshold=self.subject_threshold,
            rule_threshold=self.rule_threshold,
            subject_calibration="uncalibrated",
            rule_calibration="uncalibrated",
        )


class TaskSelectionRenderer:
    io_version = "stage1-n02-selection/4"

    def __init__(self, master: AssetVersionRef, policy: TaskSelectionPolicy):
        self.master = revalidate(AssetVersionRef, master)
        self.policy = revalidate(TaskSelectionPolicy, policy)
        self.labels = {
            row.subject_ref: row.native_label for row in self.policy.subject_labels
        }
        self.revision = AssetVersionRef(
            asset_id="stage1-n02-task-renderer",
            version="4",
            content_hash=digest([master, policy, self.source_hash()]),
        )

    @staticmethod
    def source_hash() -> str:
        return digest(
            [
                byte_digest(Path(__file__).read_bytes()),
                byte_digest(
                    Path(__file__).with_name("n02_task_native.py").read_bytes()
                ),
            ]
        )

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        if (
            not isinstance(req.payload, TriggerInput)
            or not isinstance(req.image, TaskImageExecutionInput)
            or [p.prompt for p in req.prompts if p.asset_ref == self.master]
            != [self.policy.declaration()]
        ):
            raise ValueError(
                "N02 requires the caller context and locked selection policy"
            )
        body: dict[str, object] = {
            "image_digest": req.image.image_input_digest,
            "image_base64": req.image.content_base64,
        }
        if req.image.n01_context.n02_mode == "subject":
            body["fixed"] = False
        else:
            body["questions"] = proposition_questions(
                req.payload.rules, self.labels, joint=True
            )
        return RenderedRequest(
            logical_request_digest=digest(req),
            renderer_ref=self.revision,
            text=canonical_bytes(body).decode(),
        )


class TaskStage1Selection:
    io_version = TaskSelectionRenderer.io_version

    def __init__(
        self,
        bundle: CompiledBundle,
        renderer: TaskSelectionRenderer,
        router: NativeClient,
        scorer: NativeClient,
        archive: PhysicalArchive,
        *,
        router_ready: dict[str, object],
        scorer_ready: dict[str, object],
        scoring_code: dict[str, str],
    ):
        manifest = revalidate(CompiledBundle, bundle).engineering_manifest
        if (
            not isinstance(manifest, GraphEngineeringManifest)
            or router.origin != scorer.origin
            or [p.prompt for p in manifest.prompts if p.asset_ref == renderer.master]
            != [renderer.policy.declaration()]
        ):
            raise ValueError("N02 task configuration differs from release")
        binding = self.descriptor(renderer, router.origin)
        policy = renderer.policy
        if (
            binding not in manifest.graph.bindings
            or router.ready != router_ready
            or scorer.ready != scorer_ready
            or router_ready.get("model_id") != policy.router_model_ref.content_hash[7:]
            or router_ready.get("checkpoint_version") != policy.router_model_ref.version
            or router_ready.get("policy_hash")
            != policy.router_policy_ref.content_hash[7:]
            or router_ready.get("policy_version") != policy.router_policy_ref.version
            or router_ready.get("calibration_digest")
            != policy.router_calibration_ref.content_hash
            or scorer_ready.get("native_api") != "MSO1.system_one"
            or digest([scorer_ready, scoring_code])
            != policy.scoring_model_ref.content_hash
            or not set(renderer.labels)
            <= {p.subject_ref for p in manifest.graph.grounding_profiles}
        ):
            raise ValueError(
                "N02 installed capabilities differ from the deployment lock"
            )
        self.renderer, self.router, self.scorer = renderer, router, scorer
        self.binding, self.archive, self.rules = binding, archive, manifest.selection
        self.router_ready, self.scorer_ready = (
            canonical_bytes(router_ready),
            canonical_bytes(scorer_ready),
        )
        for body in (policy, router_ready, scorer_ready, scoring_code):
            archive.put(canonical_bytes(body))

    @staticmethod
    def descriptor(renderer: TaskSelectionRenderer, origin: str) -> NodeAdapterBinding:
        policy = renderer.policy
        model = AssetVersionRef(
            asset_id="stage1-n02-dual-models",
            version="4",
            content_hash=digest(
                [
                    policy.router_model_ref,
                    policy.router_policy_ref,
                    policy.router_calibration_ref,
                    policy.scoring_model_ref,
                ]
            ),
        )
        adapter = AssetVersionRef(
            asset_id="stage1-n02-task-adapter",
            version="4",
            content_hash=renderer.source_hash(),
        )
        return NodeAdapterBinding(
            stage="n02",
            slot_id="n02",
            io_version="stage1-n02-selection/4",
            model_binding_ref=model,
            adapter_ref=adapter,
            renderer_ref=renderer.revision,
            implementation_ref=AssetVersionRef(
                asset_id="stage1-n02-task-" + origin,
                version="4",
                content_hash=digest([renderer.revision, model, adapter]),
            ),
        )

    def slot(self) -> InstalledSlot:
        return InstalledSlot(self.binding, self, self.renderer)

    async def select(
        self, request: NodeAdapterRequest
    ) -> TriggerReply | AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        rendered = self.renderer.render(req.logical)
        image = req.logical.image
        body = req.logical.payload
        assert isinstance(image, TaskImageExecutionInput) and isinstance(
            body, TriggerInput
        )
        if (
            req.rendered != rendered
            or req.key.stage != "n02"
            or req.key.image_execution_id != image.image_execution_id
            or req.key.deployment_digest != req.logical.deployment_digest
            or req.key.logical_request_digest != rendered.logical_request_digest
            or req.logical.role_ref != self.binding.implementation_ref
            or body.rules != self.rules
        ):
            raise ValueError("foreign N02 task dispatch")
        mode = image.n01_context.n02_mode
        client, ready = (
            (self.router, self.router_ready)
            if mode == "subject"
            else (self.scorer, self.scorer_ready)
        )
        wire = rendered.text.encode()
        request_ref = self.archive.put(wire)
        self.archive.put(canonical_bytes(req.logical))
        response_ref = None
        audit: dict[str, object] = {"mode": mode, "master": self.renderer.master}
        policy = self.renderer.policy
        reply: TriggerReply | AdapterFailure
        try:
            required = {
                ref for rule in body.rules for ref in rule.applicable_subject_refs
            }
            if (
                not required <= self.renderer.labels.keys()
                or canonical_bytes(client.ready) != ready
            ):
                raise RouteUnavailable("unavailable subject mapping or locked model")
            raw = await asyncio.to_thread(client.infer, digest(req.key), wire)
            response_ref = self.archive.put(raw)
            answer = native_result(raw, digest(req.key), request_ref)
            if mode == "subject":
                subjects = router_subjects(
                    answer,
                    audit,
                    client.ready,
                    policy.router_policy_ref,
                    policy.router_model_ref,
                    self.renderer.labels,
                    policy.router_reasons,
                )
                reply = TriggerReply(
                    key=req.key,
                    matched=N02SubjectSelection(
                        protocol="stage1-n02-selection/3",
                        mode="subject",
                        matches=[],
                        request_ref=request_ref,
                        response_ref=response_ref,
                        detected_subjects=sorted(subjects, key=lambda s: s.asset_id),
                    ),
                )
            else:
                reply = TriggerReply(
                    key=req.key,
                    matched=joint_scores(
                        body.rules,
                        answer,
                        request_ref,
                        response_ref,
                        policy.subject_threshold,
                        policy.rule_threshold,
                    ),
                )
        except MissingPropositionScore as exc:
            audit["failure"] = exc.kind
            reply = AdapterFailure(key=req.key, failure=exc.kind, retryable=False)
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
                origin=client.origin,
                key=req.key,
                request_digest=request_ref,
                response_digest=response_ref,
                interpretation_digest=self.archive.put(canonical_bytes(audit)),
            )
        )
        return reply
