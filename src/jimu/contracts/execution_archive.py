"""Canonical execution archive, business result and resumable AST delivery."""

from typing import Literal, Self, TypeAlias

from pydantic import Field, field_validator, model_validator

from .adapter_io import ContentReference, PendingCallKey
from .base import AssetVersionRef, NonNegativeInt
from .bundle import CompiledBundle
from .canonical import digest
from .graph_engineering import (
    BindCode,
    BoundDeployment,
    GraphEngineeringManifest,
    HookPhase,
)
from .image_execution import (
    ExecutionIssue,
    GraphImagePlan,
    ImageExecutionInput,
    ImageQualityAssessment,
    MatchedRuleSet,
    N01TaskContext,
    N02JointSelection,
    N02SubjectSelection,
    N02TaskSubjectSelection,
    TaskImageExecutionInput,
    member_union,
)
from .n02_task import check_task_selection, project_evaluations
from .object_matching import (
    MatchError,
    MatchVersion,
    ObjectMatchRequest,
    ObjectMatchResult,
    ObjectRuleCitations,
    ScopedObjectMatchRequest,
    ScoreWireArchiveCode,
)
from .observation_execution import (
    CapacityPreflightRecord,
    CompactN04RetrySummary,
    N04RetrySummary,
    ObservationSummary,
    rule_observation_evidence,
)
from .observation_visual import SoMMember
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier
from .tool_execution import ScoringToolExecution, ToolExecutionEnvelope
from .tool_execution_plan import ToolPlanEntry
from .wp_a1_trace import FinalFactRecord, TargetASTExecution
from .wp_a2_runtime import ObservationFactEvidenceRef
from .wp_a2_validation import (
    N06RequestContext,
    TargetValidationOutcome,
)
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


class ObjectMatchObservation(Record):
    task: ObjectMatchRequest
    objects: list[ObjectMatchResult]
    failure_code: Literal["n06_failed", "n06_capacity_exceeded"] | None
    subcode: MatchError | None
    transport_reason: Identifier | None
    raw_response_ref: Digest | None
    preflight: CapacityPreflightRecord | None
    key: PendingCallKey

    def check_evidence(
        self,
        plan: GraphImagePlan,
        n04: ObservationSummary,
        n05: ToolExecutionEnvelope,
        bound: BoundDeployment,
    ) -> None:
        rows = {r.target_instance_id: r for r in plan.grounding_catalog.rows}
        observations = [f for f in n04.final_facts if isinstance(f, FinalFactRecord)]
        scoped = isinstance(self.task, ScopedObjectMatchRequest)
        if scoped != bound.rule_scoped_n06 or (
            scoped
            and not isinstance(
                self,
                (ScopedObjectMatchObservation, ScopedObjectMatchWireArchiveFailure),
            )
        ):
            raise ValueError("score evidence protocol differs from deployment")
        if isinstance(self.task, ScopedObjectMatchRequest) and (
            self.task.rule_observations != rule_observation_evidence(n04, bound, plan)
        ):
            raise ValueError("score request differs from exact rule observations")
        tools = {r.outcome.entry_id: r for r in n05.entries}
        templates = (
            n05.issued_bundle.n05_plan.steps
            if isinstance(n05, ScoringToolExecution)
            else []
        )
        assigned_entries: set[str] = set()
        for task in self.task.objects:
            row = rows[task.object_id]
            members = [SoMMember.from_object(rows[k]) for k in row.member_target_ids]
            if (task.target_kind, task.visual_anchor, task.box, task.members) != (
                row.target_kind,
                row.visual_anchor,
                row.bbox or member_union([m.bbox for m in members]),
                members,
            ):
                raise ValueError("score request geometry differs from grounding")
            rule_indices = {
                self.task.rule_set[i].rule_ref: i for i in task.rule_set_index
            }
            if task.evidence != (
                []
                if scoped
                else sorted(
                    [
                        f
                        for f in observations
                        if f.fact_ref.target_instance_id == task.object_id
                    ],
                    key=lambda f: f.fact_id,
                )
            ):
                raise ValueError("score request differs from final target observations")
            expected = {}
            for template in templates:
                indices = sorted(
                    {
                        rule_indices[s.rule_ref]
                        for s in template.sources
                        if s.rule_ref in rule_indices
                    }
                )
                if indices:
                    target = None if template.tool_scope == "GLOBAL" else task.object_id
                    entry_id = ToolPlanEntry.identity(
                        self.task.image_execution_id, template.template_step_id, target
                    )
                    expected[entry_id] = indices
            if [
                (t.outcome.entry_id, t.rule_set_index) for t in task.tool_res
            ] != sorted(expected.items()):
                raise ValueError(
                    "score tool assignments differ from issued entries and rules"
                )
            assigned_entries.update(expected)
            for tool in task.tool_res:
                entry = tools.get(tool.outcome.entry_id)
                if (
                    entry is None
                    or tool.outcome != entry.outcome
                    or tool.facts != sorted(entry.facts, key=lambda f: f.fact_id)
                ):
                    raise ValueError("score request differs from final tool execution")
        if assigned_entries != tools.keys():
            raise ValueError(
                "final tool runs differ from all issued object assignments"
            )

    @model_validator(mode="after")
    def check_dispatch(self) -> Self:
        if (self.key.stage, self.key.image_execution_id) != (
            "n06",
            self.task.image_execution_id,
        ):
            raise ValueError("foreign scoring dispatch")
        if bool(self.subcode) != bool(self.failure_code) or (
            not self.failure_code and not self.raw_response_ref
        ):
            raise ValueError("invalid matching disposition")
        if (self.subcode == "capacity_exceeded") != (
            self.failure_code == "n06_capacity_exceeded"
        ) or (self.subcode == "capacity_exceeded") != bool(
            self.preflight and self.preflight.exceeded
        ):
            raise ValueError("capacity disposition differs from preflight")
        archive_failed = isinstance(self, ObjectMatchWireArchiveFailure)
        if archive_failed != (
            self.subcode
            in (
                "score_wire_archive_write_failed",
                "score_wire_archive_digest_mismatch",
            )
        ):
            raise ValueError(
                "score wire archive failure requires its expected byte digest"
            )
        if (self.subcode == "dispatch_failed") != bool(self.transport_reason) or (
            self.raw_response_ref is None
        ) != (
            archive_failed or self.subcode in ("capacity_exceeded", "dispatch_failed")
        ):
            raise ValueError("score disposition differs from transport evidence")
        if len(self.objects) != len(self.task.objects):
            raise ValueError("incomplete object coverage")
        for result, task in zip(self.objects, self.task.objects, strict=True):
            if (result.object_id, result.target_index, result.rule_set_index) != (
                task.object_id,
                task.target_index,
                task.rule_set_index,
            ):
                raise ValueError("result differs from issued object")
            if self.subcode and (
                result.error_codes != [self.subcode] or result.raw_scores
            ):
                raise ValueError("image failure cannot publish object scores")
            for score in result.raw_scores:
                rule = self.task.rule_set[score.rule_index]
                if (score.rule_ref, score.category_id) != (
                    rule.rule_ref,
                    rule.category_id,
                ):
                    raise ValueError("score differs from issued rule identity")
            if (
                task.unavailable_rule_indices
                and not self.failure_code
                and "input_unavailable" not in result.error_codes
            ):
                raise ValueError("unavailable evidence must be reported")
            if result.status == "evaluated" and result.matched_rules != sorted(
                (
                    r
                    for r in result.raw_scores
                    if r.score >= self.task.ranking_policy.min_candidate_score
                ),
                key=lambda r: (-r.score, r.category_id),
            ):
                raise ValueError(
                    "matched rules differ from the inclusive locked threshold"
                )
        return self


class ScopedObjectMatchObservation(ObjectMatchObservation):
    task: ScopedObjectMatchRequest
    citations: list[ObjectRuleCitations]

    @model_validator(mode="after")
    def check_citations(self) -> Self:
        if [(r.target_instance_id, r.rule_index) for r in self.citations] != [
            (obj.object_id, score.rule_index)
            for obj in self.objects
            for score in obj.raw_scores
        ] or any(
            not set(row.observation_fact_ids)
            <= self.task.observation_ids(
                row.target_instance_id, self.task.rule_set[row.rule_index].rule_ref
            )
            for row in self.citations
        ):
            raise ValueError("archived scores cite observations outside their rule")
        return self


class ObjectMatchWireArchiveFailure(ObjectMatchObservation):
    """Digest of the received bytes for diagnostics. No readable wire was confirmed."""

    subcode: ScoreWireArchiveCode
    expected_wire_digest: Digest
    failure_code: Literal["n06_failed"] = "n06_failed"
    raw_response_ref: None = None
    transport_reason: None = None


class ScopedObjectMatchWireArchiveFailure(ObjectMatchWireArchiveFailure):
    task: ScopedObjectMatchRequest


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
    matched: (
        N02JointSelection
        | N02TaskSubjectSelection
        | N02SubjectSelection
        | MatchedRuleSet
        | None
    ) = None
    plan: GraphImagePlan | None = None
    n04: ObservationSummary | None = None
    n05: ScoringToolExecution | ToolExecutionEnvelope | None = None
    n06: (
        N06Observation
        | ScopedObjectMatchWireArchiveFailure
        | ObjectMatchWireArchiveFailure
        | ScopedObjectMatchObservation
        | ObjectMatchObservation
        | None
    ) = None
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
        if any(
            b.stage == "n02" and b.io_version == "stage1-n02-selection/4"
            for b in self.bound.bindings
        ) and not isinstance(self, TaskImageExecutionArchive):
            raise ValueError(
                "dual-capability archive requires the caller's task context"
            )
        scored_trigger = any(
            b.stage == "n02"
            and b.io_version in ("stage1-n02-selection/3", "stage1-n02-selection/4")
            for b in self.bound.bindings
        )
        has_trigger_evidence = isinstance(
            self.matched, (N02JointSelection, N02SubjectSelection)
        )
        if scored_trigger:
            n02_completed = any(
                n.stage == "n02" and n.status == "completed" for n in self.nodes
            )
            empty_task = (
                isinstance(self, TaskImageExecutionArchive)
                and self.plan is not None
                and not self.plan.base.active_evaluations
                and not self.plan.grounding_catalog.rows
                and any(
                    n.stage == "n02"
                    and n.status == "skipped"
                    and n.reason == "NO_ACTIVE_RULES"
                    for n in self.nodes
                )
            )
            if n02_completed != has_trigger_evidence or (
                not has_trigger_evidence
                and (
                    self.matched is not None
                    or (self.plan is not None and not empty_task)
                )
            ):
                raise ValueError("N02 completion and typed selection evidence disagree")
        elif has_trigger_evidence:
            raise ValueError("N02 trigger result differs from the bound protocol")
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
        if isinstance(self.n04, CompactN04RetrySummary) and (
            not any(
                b.io_version == "n04-coordinate-shards/1" for b in self.bound.bindings
            )
            or self.n04.image_execution_id != image
            or self.n04.deployment_digest != self.deployment_digest
            or not plan
            or self.n04.plan_digest != plan.plan_digest
            or not {rule for rules in self.n04.global_rules.values() for rule in rules}
            <= {row.rule_ref for row in plan.base.active_evaluations}
        ):
            raise ValueError("archive contains a foreign coordinate observation")
        if isinstance(self.n04, CompactN04RetrySummary) and plan:
            self.n04.global_views(self.bound, plan)
        if isinstance(self.n04, N04RetrySummary) and any(
            r.image_execution_id != image
            or r.deployment_digest != self.deployment_digest
            or not plan
            or r.plan_digest != plan.plan_digest
            for r in self.n04.attempts
        ):
            raise ValueError("archive contains a foreign observation attempt")
        if isinstance(self.n04, N04RetrySummary) and self.n04.preflight:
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
            if self.bound.requires_score_tool_proof != isinstance(
                self.n05, ScoringToolExecution
            ):
                raise ValueError("signed deployment and scoring tool proof disagree")
            if isinstance(self.n05, ScoringToolExecution):
                if self.n05.issued_bundle.bundle_hash != self.bound.bundle_digest:
                    raise ValueError(
                        "score tool assignments come from a different issued bundle"
                    )
            elif self.bound.object_rule_matching and (
                self.n05.entries
                or self.n05.summary.compiled_tool_plan_digest != digest(["M3.1/2", []])
            ):
                raise ValueError(
                    "scoring deployment without N05 slots requires an empty tool plan"
                )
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
            if self.bound.object_rule_matching != isinstance(
                self.n06, ObjectMatchObservation
            ):
                raise ValueError("N06 result protocol differs from deployment")
            if isinstance(self.n06, ObjectMatchObservation):
                task = self.n06.task
                if (
                    task.image_digest,
                    task.bundle_digest,
                    task.plan_digest,
                    task.ranking_policy.asset_ref,
                    task.n04_final_attempt_id,
                    task.n05_execution_id,
                ) != (
                    self.image_input_digest,
                    self.bundle_digest,
                    plan.plan_digest,
                    self.bound.policy_lock.ranking_policy_ref,
                    self.n04.final_attempt_id,
                    self.n05.summary.execution_id,
                ):
                    raise ValueError("scored task differs from sealed input or policy")
                if [(t.object_id, t.target_index) for t in task.objects] != [
                    (t.target_instance_id, t.target_ref_index)
                    for t in plan.n06_request_catalog.entries
                ] or {
                    (
                        t.object_id,
                        task.rule_set[i].category_id,
                        task.rule_set[i].rule_ref,
                    )
                    for t in task.objects
                    for i in t.rule_set_index
                } != {
                    (e.target_instance_id, e.category_id, e.rule_ref)
                    for e in plan.base.active_evaluations
                }:
                    raise ValueError("score assignments differ from the planner")
                self.n06.check_evidence(plan, self.n04, self.n05, self.bound)
            elif not self.n06.failure_code and {
                r.target_ref_index for r in self.n06.outcomes
            } != {r.target_ref_index for r in plan.n06_request_catalog.entries}:
                raise ValueError("N06 outcomes do not cover issued indices")
            if self.bound.rule_scoped_n06 and isinstance(self.n06, N06Observation):
                self.check_scoped_jev(self.n06, plan, self.n04)

        ids = [r.target_instance_id for r in self.receipts]
        if ids != sorted(set(ids)) or any(
            (r.image_execution_id, r.logical_archive_id)
            != (image, self.logical_archive_id)
            for r in self.receipts
        ):
            raise ValueError("invalid AST receipts")
        return self

    def check_scoped_jev(
        self,
        n06: N06Observation,
        plan: GraphImagePlan,
        n04: ObservationSummary,
    ) -> None:
        issued = {row.target_ref_index: row for row in plan.n06_request_catalog.entries}
        if not n06.failure_code and [
            row.target_ref_index for row in n06.outcomes
        ] != sorted(issued):
            raise ValueError("scoped N06 has invalid target order or coverage")
        rows = rule_observation_evidence(n04, self.bound, plan)
        allowed = {
            (row.target_instance_id, row.rule_ref): [
                ObservationFactEvidenceRef(
                    source="observation",
                    image_execution_id=self.image_execution_id,
                    fact_id=item.fact.fact_id,
                    target_instance_id=row.target_instance_id,
                    question_ref=ref,
                    field_key=field,
                )
                for item in row.observations
                if (ref := item.fact.fact_ref.question_ref) is not None
                and (field := item.fact.fact_ref.field_key) is not None
            ]
            for row in rows
        }
        bundle = n04.global_bundle if isinstance(n04, CompactN04RetrySummary) else None
        for outcome in n06.outcomes:
            judgment = outcome.jev_judgment
            if judgment is None:
                continue
            target = issued[outcome.target_ref_index]
            if (
                judgment.image_execution_id,
                judgment.target_instance_id,
                judgment.target_kind,
                judgment.bundle_digest,
            ) != (
                self.image_execution_id,
                target.target_instance_id,
                target.target_kind,
                self.bundle_digest,
            ):
                raise ValueError("archived N06 judgment differs from issued target")
            categories = bundle.category_catalog.entries if bundle else []
            for candidate in judgment.raw_ranking:
                if bundle and not any(
                    (entry.category_index, entry.category_id, entry.rule_ref)
                    == (
                        candidate.category_index,
                        candidate.category_id,
                        candidate.rule_ref,
                    )
                    for entry in categories
                ):
                    raise ValueError("archived N06 candidate differs from issued rule")
                if any(
                    isinstance(ref, ObservationFactEvidenceRef)
                    and ref
                    not in allowed.get(
                        (target.target_instance_id, candidate.rule_ref), []
                    )
                    for ref in candidate.evidence_refs
                ):
                    raise ValueError("archived N06 cites observations outside its rule")


class TaskImageExecutionArchive(ImageExecutionArchive):
    n01_context: N01TaskContext
    execution_input_digest: Digest

    issued_bundle: CompiledBundle

    @model_validator(mode="after")
    def verify_task_mode(self) -> Self:
        if not any(
            b.stage == "n02" and b.io_version == "stage1-n02-selection/4"
            for b in self.bound.bindings
        ):
            raise ValueError("task context requires a dual-capability deployment")
        manifest = self.issued_bundle.engineering_manifest
        if (
            not isinstance(manifest, GraphEngineeringManifest)
            or self.issued_bundle.bundle_hash != self.bound.bundle_digest
            or self.issued_bundle.source_snapshot_ref != self.source_snapshot_ref
            or manifest.graph.bindings != self.bound.bindings
            or self.issued_bundle.policy_lock != self.bound.policy_lock
        ):
            raise ValueError("N02 scope proof differs from the issued deployment")
        if self.n01_context.n02_mode == "subject" and self.matched is not None:
            if (
                not isinstance(self.matched, N02TaskSubjectSelection)
                or self.matched.scene_rules != manifest.selection
            ):
                raise ValueError(
                    "N02 scene rule catalog differs from the issued bundle"
                )
        quality_nodes = [node for node in self.nodes if node.stage == "n01"]
        if self.quality is not None or quality_nodes:
            if (
                len(quality_nodes) != 1
                or (key := quality_nodes[0].key) is None
                or key.attempt_id
                != self.n01_context.n01_attempt(
                    self.image_execution_id,
                    self.deployment_digest,
                    key.logical_request_digest,
                )
                or quality_nodes[0].source_ref
                != manifest.image_quality_policy.content_hash
            ):
                raise ValueError(
                    "N01 context differs from the archived dispatch identity"
                )
        check_task_selection(manifest, self.n01_context, self.matched)
        if self.plan and self.matched is None and manifest.selection:
            raise ValueError("N02 cannot omit the issued rules in a planned image")
        if self.plan:
            matches = self.matched or MatchedRuleSet(matches=[])
            subjects = {ref for match in matches.matches for ref in match.subject_refs}
            if any(
                row.subject_ref not in subjects
                for row in self.plan.grounding_catalog.rows
            ) or self.plan.base.active_evaluations != project_evaluations(
                self.issued_bundle, matches, self.plan.grounding_catalog
            ):
                raise ValueError(
                    "Planner scope differs from the archived N02 selection"
                )
        return self


class ImageInferenceResult(Record):
    image_execution_id: Identifier
    status: Literal["succeeded", "failed", "rejected"]
    execution_outcome: (
        Literal["clean_frame", "evaluated", "object_rule_matching"] | None
    )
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
    archive: TaskImageExecutionArchive | ImageExecutionArchive
    hook_receipts: list[SceneHookReceipt] = Field(default_factory=list)
    skipped_hooks: list[NodeExecutionRecord] = Field(default_factory=list)
    warnings: list[ExecutionIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_result(self) -> Self:
        if self.archive.bound.object_rule_matching != isinstance(
            self, ImageObjectRuleResult
        ):
            raise ValueError("published result type differs from locked N06 protocol")
        if (
            self.execution_outcome in ("evaluated", "object_rule_matching")
            and (self.execution_outcome == "object_rule_matching")
            != self.archive.bound.object_rule_matching
        ):
            raise ValueError("published outcome differs from locked N06 protocol")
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
            if self.archive.bound.rule_scoped_n06:
                n06 = self.archive.n06
                if plan is None or not isinstance(n06, N06Observation):
                    raise ValueError("scoped comparisons require archived rankings")
                by_index = {
                    row.target_ref_index: row.jev_judgment for row in n06.outcomes
                }
                expected = {
                    row.target_instance_id: by_index[row.target_ref_index]
                    for row in plan.n06_request_catalog.entries
                }
                if any(
                    row.jev_judgment != expected[row.target_instance_id]
                    for row in self.comparisons
                ):
                    raise ValueError(
                        "comparison judgment differs from archived rule evidence"
                    )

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


class ImageObjectRuleResult(ImageInferenceResult):
    protocol_version: MatchVersion
    objects: list[ObjectMatchResult]

    @model_validator(mode="after")
    def check_objects(self) -> Self:
        observation, plan = self.archive.n06, self.archive.plan
        wire_archive_failed = isinstance(observation, ObjectMatchWireArchiveFailure)
        if isinstance(observation, ObjectMatchWireArchiveFailure) and (
            self.status,
            self.failure_code,
            self.failure_reason,
        ) != ("failed", observation.failure_code, observation.subcode):
            raise ValueError("publication differs from the sealed wire archive failure")
        if self.comparisons or (
            self.execution_outcome != "clean_frame" and self.violation_count is not None
        ):
            raise ValueError(
                "object matches cannot supply WP-A5 comparisons or an image verdict"
            )
        rows = plan.grounding_catalog.rows if plan else []
        if [(r.target_instance_id, r.target_ref_index) for r in rows] != [
            (o.object_id, o.target_index) for o in self.objects
        ]:
            raise ValueError("result must cover the full grounding catalog")
        scored = [o for o in self.objects if o.status != "not_dispatched"]
        if scored != (
            observation.objects
            if isinstance(observation, ObjectMatchObservation)
            else []
        ):
            raise ValueError("published objects differ from the sealed disposition")
        if (
            self.execution_outcome == "object_rule_matching" or wire_archive_failed
        ) and (
            not scored
            or sorted(o.object_id for o in scored)
            != [r.target_instance_id for r in self.archive.receipts]
        ):
            raise ValueError(
                "publishing object scores requires every active AST receipt"
            )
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
            "EXECUTION_ID_CONFLICT",
            "INVALID_TASK_CONTEXT",
            "REQUIRED_SCENE_HOOK_FAILED",
            "TARGET_COMPARISON_PROTOCOL_FAILURE",
        ]
    )
    issues: list[ExecutionIssue]
    archive: TaskImageExecutionArchive | ImageExecutionArchive | None = None
    sealed_inference: ImageObjectRuleResult | ImageInferenceResult | None = None
    observed_n06: (
        N06Observation
        | ScopedObjectMatchWireArchiveFailure
        | ObjectMatchWireArchiveFailure
        | ScopedObjectMatchObservation
        | ObjectMatchObservation
        | None
    ) = None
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
    image: TaskImageExecutionInput | ImageExecutionInput
    archive: TaskImageExecutionArchive | ImageExecutionArchive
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
        if isinstance(self.archive, TaskImageExecutionArchive) and (
            not isinstance(self.image, TaskImageExecutionInput)
            or self.image.n01_context != self.archive.n01_context
            or digest(self.image) != self.archive.execution_input_digest
        ):
            raise ValueError("checkpoint task context differs from sealed execution")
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
