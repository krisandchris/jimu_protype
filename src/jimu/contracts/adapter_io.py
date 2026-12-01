"""Logical adapter requests and dispatch-slot echoes. Transport metadata is separate."""

from typing import Annotated, Literal, Self, TypeAlias

from pydantic import Field, JsonValue, model_validator

from .base import AssetVersionRef
from .compiled_plans import BundleQuestionCatalog
from .engineering_manifest import BundleSceneHook, ImageQualityPolicy
from .graph_engineering import (
    GroundingProfile,
    HookPhase,
    PromptProjection,
    RuleSelectionSemantics,
    ToolCapabilityProjection,
)
from .image_execution import (
    GroundingCandidates,
    GroundingResult,
    GroundingRow,
    ImageExecutionInput,
    ImageQualityAssessment,
    MatchedRuleSet,
    N02JointSelection,
    N02SubjectSelection,
    TaskImageExecutionInput,
)
from .image_plan import ImageTargetCatalog, ObservationTask
from .object_matching import ObjectMatchRequest, ScopedObjectMatchRequest
from .observation_execution import RuleObservationEvidence
from .observation_shards import CompactObservationInput
from .observation_visual import ObservationVisualView
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier
from .tool_execution import PreconditionEvaluationProof, ToolExecutionEnvelope
from .tool_execution_plan import ToolPlanEntry
from .wp_a1_trace import FinalFactRecord
from .wp_a2_validation import N06RequestContext


class PendingCallKey(Record):
    stage: Literal["n01", "n02", "n03", "n04", "n05", "n06", "scene_hook"]
    image_execution_id: Identifier
    deployment_digest: Digest
    attempt_id: Identifier | None
    entry_id: Identifier | None
    tool_run_id: Identifier | None
    logical_request_digest: Digest

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        if self.stage == "n05":
            if self.attempt_id or not self.entry_id or not self.tool_run_id:
                raise ValueError("N05 requires an entry/run pair")
        elif not self.attempt_id or self.entry_id or self.tool_run_id:
            raise ValueError("node call requires its dispatch attempt")
        return self


class QualityInput(Record):
    stage: Literal["n01"] = "n01"
    policy: ImageQualityPolicy


class TriggerInput(Record):
    stage: Literal["n02"] = "n02"
    rules: list[RuleSelectionSemantics]
    profiles: list[GroundingProfile]


class GroundingInput(Record):
    stage: Literal["n03"] = "n03"
    matched: MatchedRuleSet
    profiles: list[GroundingProfile]


class ObservationInput(Record):
    stage: Literal["n04"] = "n04"
    plan_digest: Digest
    question_catalog: BundleQuestionCatalog
    target_catalog: ImageTargetCatalog
    tasks: list[ObservationTask]
    visual: ObservationVisualView

    @model_validator(mode="after")
    def check_marks(self) -> Self:
        self.visual.check_catalog(self.target_catalog)
        return self


class ToolInput(Record):
    stage: Literal["n05"] = "n05"
    plan_digest: Digest
    entry: ToolPlanEntry
    capability: ToolCapabilityProjection
    arguments: dict[str, JsonValue]
    proof: PreconditionEvaluationProof


class JEVInput(Record):
    stage: Literal["n06"] = "n06"
    plan_digest: Digest
    context: N06RequestContext
    candidates: list[RuleSelectionSemantics]
    grounding: list[GroundingRow]
    facts: list[FinalFactRecord]
    tool_execution: ToolExecutionEnvelope


class ScopedJEVInput(JEVInput):
    protocol: Literal["n06-coordinate-jev/1"] = "n06-coordinate-jev/1"
    rule_observations: list[RuleObservationEvidence]

    @model_validator(mode="after")
    def check_observation_assignments(self) -> Self:
        if [(r.target_instance_id, r.rule_ref) for r in self.rule_observations] != [
            (r.target_instance_id, r.rule_ref) for r in self.context.active_evaluations
        ]:
            raise ValueError("candidate evidence differs from active evaluations")
        observations = {
            f.fact_id: f for f in self.facts if f.fact_ref.source == "observation"
        }
        if observations != {
            row.fact.fact_id: row.fact
            for r in self.rule_observations
            for row in r.observations
        }:
            raise ValueError("logical fact pool differs from candidate evidence")
        return self


class SceneHookInput(Record):
    stage: Literal["scene_hook"] = "scene_hook"
    hook: BundleSceneHook
    phase: HookPhase
    sealed_inference_digest: Digest


_OriginalNodeInput: TypeAlias = Annotated[
    QualityInput
    | TriggerInput
    | GroundingInput
    | ObservationInput
    | ToolInput
    | JEVInput
    | SceneHookInput,
    Field(discriminator="stage"),
]
NodeInput: TypeAlias = (
    ScopedJEVInput
    | ScopedObjectMatchRequest
    | _OriginalNodeInput
    | ObjectMatchRequest
    | CompactObservationInput
)


class LogicalNodeRequest(Record):
    image: TaskImageExecutionInput | ImageExecutionInput
    deployment_digest: Digest
    role_ref: AssetVersionRef
    prompts: list[PromptProjection]
    payload: NodeInput

    @model_validator(mode="after")
    def verify_source_image(self) -> Self:
        if isinstance(self.payload, ObjectMatchRequest) and (
            self.payload.image_execution_id,
            self.payload.image_digest,
        ) != (self.image.image_execution_id, self.image.image_input_digest):
            raise ValueError("object matching task belongs to a different image")
        if isinstance(self.payload, ObservationInput) and (
            self.payload.visual.image_execution_id,
            self.payload.visual.source_image_digest,
        ) != (self.image.image_execution_id, self.image.image_input_digest):
            raise ValueError("N04 attachment belongs to a different image")
        return self


class RenderedRequest(Record):
    logical_request_digest: Digest
    renderer_ref: AssetVersionRef
    text: str


class NodeAdapterRequest(Record):
    key: PendingCallKey
    logical: LogicalNodeRequest
    rendered: RenderedRequest | None


class SceneHookRequest(NodeAdapterRequest):
    hook_call_id: Identifier


class OperationalMetadata(Record):
    provider_request_id: str | None = None
    provider_run_id: str | None = None
    wall_time: str | None = None
    duration_ms: float | None = None


class AdapterResponse(Record):
    key: PendingCallKey
    operations: OperationalMetadata | None = None


class AdapterFailure(AdapterResponse):
    failure: Literal[
        "unavailable",
        "timeout",
        "request_failed",
        "n02_missing_subject_score",
        "n02_missing_rule_score",
    ]
    retryable: bool

    @model_validator(mode="after")
    def check_stage_failure(self) -> Self:
        if self.failure.startswith("n02_missing_") and (
            self.key.stage != "n02" or self.retryable
        ):
            raise ValueError("missing N02 score requires a terminal N02 dispatch")
        return self


class QualityReply(AdapterResponse):
    quality: ImageQualityAssessment


class TriggerReply(AdapterResponse):
    matched: N02JointSelection | N02SubjectSelection | MatchedRuleSet


class GroundingReply(AdapterResponse):
    grounding: GroundingResult | GroundingCandidates


class WireReply(AdapterResponse):
    raw_text: str
    output_truncated: bool = False
    catalog_digest: Digest | None = None


class ToolOutputValue(Record):
    fact_key: Identifier
    status: Literal["known", "unknown"]
    value: JsonValue = None


class ToolReply(AdapterResponse):
    status: Literal["succeeded", "succeeded_no_fact", "skipped_precondition_unmet"]
    outputs: list[ToolOutputValue]
    proof: PreconditionEvaluationProof | None = None

    @model_validator(mode="after")
    def check_outputs(self) -> Self:
        if self.status != "succeeded" and self.outputs:
            raise ValueError("empty result cannot emit facts")
        return self


class ContentReference(Record):
    ref: Identifier
    content_digest: Digest


class SceneHookReply(AdapterResponse):
    output_refs: list[ContentReference]
