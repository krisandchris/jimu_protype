"""Canonical execution archive, business result and resumable AST delivery."""

from typing import Literal, Self, TypeAlias

from pydantic import Field, model_validator

from .adapter_io import ContentReference, PendingCallKey
from .base import AssetVersionRef, NonNegativeInt
from .canonical import digest
from .graph_engineering import BindCode, HookPhase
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
from .wp_a5_comparison import ComparisonProtocolFailure, TargetComparisonResult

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
    image_execution_id: Identifier
    target_instance_id: Identifier
    content_digest: Digest
    receipt_ref: Identifier

    @model_validator(mode="after")
    def check_key(self) -> Self:
        if self.receipt_ref != "ast-receipt:" + digest(
            ["M3.1/ast-receipt/1", self.image_execution_id, self.target_instance_id]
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
    image_execution_id: Identifier
    stage: Literal[
        "preflight", "planner", "n04", "archive_ast", "comparator", "scene_hook"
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
    comparison_failures: list[ComparisonProtocolFailure] = Field(default_factory=list)
    comparisons: list[TargetComparisonResult] = Field(
        default_factory=list, max_length=0
    )

    @model_validator(mode="after")
    def check_delivery(self) -> Self:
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
        return self


class DeliveryCheckpoint(Record):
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
        targets = [a.summary.target_instance_id for a in self.artifacts]
        if targets != sorted(
            {e.target_instance_id for e in plan.base.active_evaluations}
        ):
            raise ValueError("checkpoint has incomplete AST coverage")
        return self
