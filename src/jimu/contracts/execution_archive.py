"""Canonical execution archive, business result and resumable AST delivery."""

from typing import Literal, Self, TypeAlias

from pydantic import Field, field_validator, model_validator

from .adapter_io import ContentReference, PendingCallKey
from .base import AssetVersionRef, NonNegativeInt
from .canonical import digest
from .graph_engineering import BindCode, BoundDeployment, HookPhase
from .image_execution import (
    ExecutionIssue,
    GraphImagePlan,
    ImageExecutionInput,
    ImageQualityAssessment,
    MatchedRuleSet,
)
from .observation_execution import CapacityPreflightRecord, N04RetrySummary
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier
from .tool_execution import ToolExecutionEnvelope
from .wp_a1_trace import TargetASTExecution
from .wp_a2_validation import N06RequestContext, TargetValidationOutcome
from .wp_a5_comparison import (
    ComparatorPolicyLock,
    ComparisonProtocolFailure,
    TargetComparisonResult,
)

InferenceFailureCode: TypeAlias = Literal[
    "image_quality_rejected",
    "n02_failed",
    "n03_failed",
    "n04_unavailable",
    "n04_reconciliation_failed",
    "n04_capacity_exceeded",
    "n06_capacity_exceeded",
    "n06_failed",
]


class ArchiveReceipt(Record):
    logical_archive_id: Identifier
    image_execution_id: Identifier
    target_instance_id: Identifier
    content_digest: Digest
    receipt_ref: Identifier

    @staticmethod
    def identity(archive: str, image: str, target: str) -> str:
        return "ast-receipt:" + digest(["M3.1/ast-receipt/2", archive, image, target])

    @model_validator(mode="after")
    def check_key(self) -> Self:
        if self.receipt_ref != self.identity(
            self.logical_archive_id, self.image_execution_id, self.target_instance_id
        ):
            raise ValueError("receipt key mismatch")
        return self


class SceneHookReceipt(Record):
    image_execution_id: Identifier
    deployment_digest: Digest
    hook_id: Identifier
    hook_version: Identifier
    adapter_ref: AssetVersionRef
    scope: Literal["frame", "scene"]
    phase: HookPhase
    required: bool
    hook_call_id: Identifier
    logical_request_digest: Digest
    sealed_inference_digest: Digest
    status: Literal["succeeded", "failed"]
    output_refs: list[ContentReference]
    issue: ExecutionIssue | None

    @model_validator(mode="after")
    def check_receipt(self) -> Self:
        if self.hook_call_id != "hook:" + digest(
            [
                self.image_execution_id,
                self.deployment_digest,
                self.hook_id,
                self.hook_version,
                self.phase,
                self.sealed_inference_digest,
            ]
        ):
            raise ValueError("hook receipt identity mismatch")
        if (self.status == "failed") != (self.issue is not None) or (
            self.issue and self.output_refs
        ):
            raise ValueError("invalid hook receipt")
        return self


class NodeExecutionRecord(Record):
    stage: Identifier
    status: Identifier
    source_ref: Identifier
    key: PendingCallKey | None = None
    reason: Identifier | None = None


class N06Observation(Record):
    failure_code: Literal["n06_failed", "n06_capacity_exceeded"] | None
    subcode: Identifier | None
    transport_reason: Identifier | None
    raw_response_ref: Digest | None
    outcomes: list[TargetValidationOutcome]
    preflight: CapacityPreflightRecord | None
    key: PendingCallKey

    @model_validator(mode="after")
    def check_failure(self) -> Self:
        if bool(self.failure_code) == bool(self.outcomes):
            raise ValueError("N06 requires either outcomes or an image failure")
        return self


class ImageExecutionArchive(Record):
    logical_archive_id: Identifier
    source_snapshot_ref: AssetVersionRef
    image_ref: Identifier
    bound: BoundDeployment
    image_execution_id: Identifier
    image_input_digest: Digest
    bundle_digest: Digest
    deployment_digest: Digest
    quality: ImageQualityAssessment | None = None
    matched: MatchedRuleSet | None = None
    plan: GraphImagePlan | None = None
    n04: N04RetrySummary | None = None
    n05: ToolExecutionEnvelope | None = None
    n06: N06Observation | None = None
    nodes: list[NodeExecutionRecord]
    issues: list[ExecutionIssue]
    receipts: list[ArchiveReceipt]

    @field_validator("issues")
    @classmethod
    def order_issues(cls, rows: list[ExecutionIssue]) -> list[ExecutionIssue]:
        return sorted(rows, key=lambda i: i.sort_key)

    @model_validator(mode="after")
    def validate_sources(self) -> Self:
        image = self.image_execution_id
        if (
            self.bound.deployment_digest != self.deployment_digest
            or self.bound.bundle_digest != self.bundle_digest
        ):
            raise ValueError("archive deployment lock mismatch")
        plan = self.plan
        if plan and (
            plan.grounding_catalog.image_execution_id,
            plan.image_input_digest,
            plan.base.bundle_digest,
            plan.deployment_digest,
        ) != (
            image,
            self.image_input_digest,
            self.bundle_digest,
            self.deployment_digest,
        ):
            raise ValueError("archive plan belongs to a different invocation")
        for n in self.nodes:
            if n.key and (
                n.key.image_execution_id,
                n.key.deployment_digest,
                n.key.stage,
            ) != (image, self.deployment_digest, n.stage):
                raise ValueError("archive node dispatch identity mismatch")
        if self.n04 and any(
            r.image_execution_id != image
            or r.deployment_digest != self.deployment_digest
            or not plan
            or r.plan_digest != plan.plan_digest
            for r in self.n04.attempts
        ):
            raise ValueError("archive contains a foreign observation attempt")
        if self.n04 and self.n04.preflight:
            visual = self.n04.preflight.observation_visual
            if (
                not plan
                or not self.quality
                or not visual
                or (
                    visual.source_image_digest,
                    visual.width,
                    visual.height,
                    [m.target for m in visual.marks],
                )
                != (
                    self.image_input_digest,
                    self.quality.width,
                    self.quality.height,
                    plan.grounding_catalog.rows,
                )
            ):
                raise ValueError(
                    "N04 visual attachment differs from original grounding or image"
                )
        if self.n05:
            if (
                not plan
                or self.n05.summary.image_execution_id != image
                or (
                    self.n05.summary.runtime_tool_plan_hash
                    != plan.base.tool_plan.runtime_tool_plan_hash
                    or self.n05.summary.compiled_tool_plan_digest
                    != plan.base.tool_plan.compiled_tool_plan_digest
                )
            ):
                raise ValueError("archive contains a foreign tool execution")
            entries = plan.base.tool_plan.entries
            if [r.outcome.entry_id for r in self.n05.entries] != [
                e.entry_id for e in entries
            ]:
                raise ValueError("incomplete tool outcome coverage")
            for row, entry in zip(self.n05.entries, entries, strict=True):
                o = row.outcome
                if (
                    o.tool_ref,
                    o.target_instance_id,
                    o.tool_run_id,
                    row.proof.image_plan_digest,
                    row.proof.precondition_digest,
                ) != (
                    entry.tool_ref,
                    entry.target_instance_id,
                    "tool-run:" + digest(["M3.1/tool-run/1", image, entry.entry_id, 1]),
                    plan.plan_digest,
                    entry.precondition_digest,
                ):
                    raise ValueError("tool run differs from locked entry")
        if self.n06:
            if (
                not plan
                or not self.n04
                or self.n04.retry_state != "converged"
                or not self.n05
            ):
                raise ValueError("N06 observation precedes the joint gate")
            if (
                self.n06.key.image_execution_id,
                self.n06.key.deployment_digest,
                self.n06.key.stage,
            ) != (image, self.deployment_digest, "n06"):
                raise ValueError("foreign N06 invocation")
            if not self.n06.failure_code and {
                r.target_ref_index for r in self.n06.outcomes
            } != {r.target_ref_index for r in plan.n06_request_catalog.entries}:
                raise ValueError("N06 outcomes do not cover issued indices")
        ids = [r.target_instance_id for r in self.receipts]
        if ids != sorted(set(ids)) or any(
            (r.image_execution_id, r.logical_archive_id)
            != (image, self.logical_archive_id)
            for r in self.receipts
        ):
            raise ValueError("invalid AST receipts")
        return self


class ImageInferenceResult(Record):
    image_execution_id: Identifier
    status: Literal["succeeded", "failed", "rejected"]
    execution_outcome: Literal["clean_frame", "evaluated"] | None
    failure_code: InferenceFailureCode | None
    failure_reason: str | None
    final_attempt_id: Identifier | None
    n05_execution_ref: Identifier | None
    retryable: bool
    retry_exhausted: bool
    target_count: NonNegativeInt | None
    rule_evaluation_count: NonNegativeInt
    violation_count: NonNegativeInt | None
    comparisons: list[TargetComparisonResult]
    archive: ImageExecutionArchive
    hook_receipts: list[SceneHookReceipt] = Field(default_factory=list)
    skipped_hooks: list[NodeExecutionRecord] = Field(default_factory=list)
    warnings: list[ExecutionIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_result(self) -> Self:
        if self.archive.image_execution_id != self.image_execution_id:
            raise ValueError("archive belongs to another image")
        if (self.status == "succeeded") != (self.execution_outcome is not None) or (
            (self.status == "succeeded") != (self.failure_code is None)
        ):
            raise ValueError("invalid inference status triple")
        if (self.status == "rejected") != (
            self.failure_code == "image_quality_rejected"
        ):
            raise ValueError("quality rejection has its own status")
        if self.execution_outcome == "clean_frame" and (
            self.rule_evaluation_count
            or self.violation_count != 0
            or self.target_count is None
        ):
            raise ValueError("invalid Clean Frame counters")
        plan = self.archive.plan
        if self.rule_evaluation_count != (
            len(plan.base.active_evaluations) if plan else 0
        ) or self.target_count != (len(plan.grounding_catalog.rows) if plan else None):
            raise ValueError("inference counts differ from the sealed plan")
        if self.failure_code in ("n06_failed", "n06_capacity_exceeded") and (
            not plan
            or [r.target_instance_id for r in self.archive.receipts]
            != sorted({e.target_instance_id for e in plan.base.active_evaluations})
        ):
            raise ValueError("N06 graph failure requires complete AST receipts")
        if self.execution_outcome != "evaluated" and self.comparisons:
            raise ValueError("only evaluated images carry comparisons")
        if self.execution_outcome == "evaluated":
            plan = self.archive.plan
            targets = (
                sorted({e.target_instance_id for e in plan.base.active_evaluations})
                if plan
                else []
            )
            if (
                not targets
                or [c.target_instance_id for c in self.comparisons] != targets
                or [r.target_instance_id for r in self.archive.receipts] != targets
            ):
                raise ValueError("evaluated image must cover every active target")
        if self.archive.n06 and self.archive.n06.failure_code != (
            self.failure_code
            if self.failure_code in ("n06_failed", "n06_capacity_exceeded")
            else None
        ):
            raise ValueError(
                "published N06 status differs from the archived disposition"
            )
        if (self.final_attempt_id, self.n05_execution_ref, self.retry_exhausted) != (
            self.archive.n04.final_attempt_id if self.archive.n04 else None,
            self.archive.n05.summary.execution_id if self.archive.n05 else None,
            bool(self.archive.n04 and self.archive.n04.retry_exhausted),
        ):
            raise ValueError("published execution references differ from the archive")
        return self


class N01TechnicalFailure(Record):
    kind: Literal["n01_technical_failure"] = "n01_technical_failure"
    image_execution_id: Identifier
    deployment_digest: Digest
    stage: Literal["n01"] = "n01"
    attempt_id: Identifier
    logical_request_digest: Digest
    issue: ExecutionIssue
    trace_refs: list[Identifier]


class ImageExecutionProtocolFailure(Record):
    image_execution_id: Identifier | None
    stage: Literal[
        "preflight", "planner", "n04", "n05", "archive_ast", "comparator", "scene_hook"
    ]
    code: (
        BindCode
        | Literal[
            "ARCHIVE_WRITE_FAILED",
            "REQUIRED_SCENE_HOOK_FAILED",
            "TARGET_COMPARISON_PROTOCOL_FAILURE",
        ]
    )
    issues: list[ExecutionIssue]
    archive: ImageExecutionArchive | None = None
    sealed_inference: ImageInferenceResult | None = None
    observed_n06: N06Observation | None = None
    confirmed_receipts: list[ArchiveReceipt] = Field(default_factory=list)
    pending_target_ids: list[Identifier] = Field(default_factory=list)
    checkpoint_ref: Identifier | None = None
    hook_receipts: list[SceneHookReceipt] = Field(default_factory=list)
    skipped_hooks: list[NodeExecutionRecord] = Field(default_factory=list)
    comparison_failures: list[ComparisonProtocolFailure] = Field(default_factory=list)
    comparisons: list[TargetComparisonResult] = Field(
        default_factory=list, max_length=0
    )

    @model_validator(mode="after")
    def check_delivery(self) -> Self:
        if self.image_execution_id is None and not (
            self.stage == "archive_ast"
            and self.code == "PROVENANCE_MISMATCH"
            and [i.code for i in self.issues] == ["CHECKPOINT_UNREADABLE"]
            and self.archive is None
        ):
            raise ValueError("only an unreadable checkpoint can lack an image identity")
        if self.code == "ARCHIVE_WRITE_FAILED" and (
            not self.pending_target_ids
            or not self.checkpoint_ref
            or self.observed_n06 is None
        ):
            raise ValueError("incomplete AST delivery needs a recoverable checkpoint")
        if (self.code == "REQUIRED_SCENE_HOOK_FAILED") != (
            self.sealed_inference is not None
        ):
            raise ValueError("required hook failure must carry the sealed inference")
        if self.archive and self.archive.image_execution_id != self.image_execution_id:
            raise ValueError("protocol failure carries a foreign archive")
        if self.code == "ARCHIVE_WRITE_FAILED":
            if (
                self.stage != "archive_ast"
                or self.archive is None
                or self.archive.plan is None
                or self.archive.n06 != self.observed_n06
                or self.archive.receipts != self.confirmed_receipts
            ):
                raise ValueError("archive failure differs from the observed execution")
            active = {
                e.target_instance_id for e in self.archive.plan.base.active_evaluations
            }
            confirmed = {r.target_instance_id for r in self.confirmed_receipts}
            if not confirmed <= active or self.pending_target_ids != sorted(
                active - confirmed
            ):
                raise ValueError(
                    "AST delivery receipt partition differs from the active targets"
                )
        elif (
            self.pending_target_ids
            or self.checkpoint_ref
            or self.observed_n06
            or self.confirmed_receipts
        ):
            raise ValueError("only unconfirmed AST delivery has a pending checkpoint")
        if self.sealed_inference is not None and (
            self.stage != "scene_hook"
            or self.sealed_inference.image_execution_id != self.image_execution_id
            or not any(r.required and r.status == "failed" for r in self.hook_receipts)
            or any(
                r.sealed_inference_digest != digest(self.sealed_inference)
                or r.image_execution_id != self.image_execution_id
                for r in self.hook_receipts
            )
        ):
            raise ValueError("required hook failure differs from its sealed inference")
        return self


class ExpectedTargetAST(Record):
    target_instance_id: Identifier
    content_digest: Digest


class DeliverySeal(Record):
    """Write-once original execution, independent of mutable delivery progress."""

    image_execution_id: Identifier
    image_execution_input_digest: Digest
    logical_archive_id: Identifier
    deployment_digest: Digest
    bundle_hash: Digest
    policy_lock: ComparatorPolicyLock
    n06_dispatch_identity: PendingCallKey
    n06_raw_response_ref: Digest | None
    n06_disposition_digest: Digest
    context_digest: Digest
    archive_basis_digest: Digest
    expected_asts: list[ExpectedTargetAST] = Field(min_length=1)

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        ids = [a.target_instance_id for a in self.expected_asts]
        key = self.n06_dispatch_identity
        if ids != sorted(set(ids)) or (
            key.image_execution_id,
            key.deployment_digest,
            key.stage,
        ) != (self.image_execution_id, self.deployment_digest, "n06"):
            raise ValueError("delivery seal identity mismatch")
        return self

    @property
    def seal_digest(self) -> str:
        return digest(self)


PublishedKind: TypeAlias = Literal[
    "inference", "required_hook_failure", "comparison_failure"
]


class PublishedDelivery(Record):
    """Immutable publication metadata, read separately from the cache body."""

    image_execution_id: Identifier
    logical_archive_id: Identifier
    deployment_digest: Digest
    delivery_seal_digest: Digest
    result_kind: PublishedKind
    result_digest: Digest


class DeliveryCheckpoint(Record):
    delivery_seal_digest: Digest
    image: ImageExecutionInput
    archive: ImageExecutionArchive
    context: N06RequestContext
    artifacts: list[TargetASTExecution]
    ast_issues: list[ExecutionIssue]
    bundle_json: str
    checkpoint_ref: Identifier

    @model_validator(mode="after")
    def check_checkpoint(self) -> Self:
        if self.checkpoint_ref != "checkpoint:" + digest(
            self.model_dump(exclude={"checkpoint_ref"})
        ):
            raise ValueError("checkpoint content changed")
        plan = self.archive.plan
        if (
            not plan
            or not self.archive.n06
            or not self.archive.n04
            or not self.archive.n05
        ):
            raise ValueError("incomplete judgment checkpoint")
        if (
            self.image.image_execution_id,
            self.image.image_input_digest,
            self.image.image_ref,
        ) != (
            self.archive.image_execution_id,
            self.archive.image_input_digest,
            self.archive.image_ref,
        ):
            raise ValueError("checkpoint image identity mismatch")
        if (
            self.context.bundle_digest != self.archive.bundle_digest
            or self.context.active_evaluations != plan.base.active_evaluations
            or self.context.target_catalog.model_dump()
            != plan.n06_request_catalog.model_dump()
        ):
            raise ValueError("checkpoint context differs from issued catalog")
        for a in self.artifacts:
            if a.summary.image_execution_id != self.image.image_execution_id:
                raise ValueError("foreign checkpoint artifact")
            expected = [
                e
                for e in plan.base.active_evaluations
                if e.target_instance_id == a.summary.target_instance_id
            ]
            if [r.trace.evaluation for r in a.rule_results] != expected:
                raise ValueError("checkpoint target rule coverage mismatch")
        seals = {a.summary.target_instance_id: digest(a) for a in self.artifacts}
        if any(
            seals.get(r.target_instance_id) != r.content_digest
            for r in self.archive.receipts
        ):
            raise ValueError("checkpoint receipt differs from its artifact")
        targets = [a.summary.target_instance_id for a in self.artifacts]
        if targets != sorted(
            {e.target_instance_id for e in plan.base.active_evaluations}
        ):
            raise ValueError("checkpoint has incomplete AST coverage")
        return self
