"""Sealed M3.1 graph roles, declaration projections and deployment identity."""

from typing import Literal, Self, TypeAlias

from pydantic import (
    ConfigDict,
    Field,
    JsonValue,
    PositiveInt,
    field_validator,
    model_validator,
)

from ._bundle_values import ordered
from .base import AssetVersionRef, TargetKind
from .canonical import digest
from .engineering_manifest import BundleEngineeringManifest
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier
from .wp_a1_ast import FactFieldSchema
from .wp_a1_types import CanonicalType
from .wp_a5_comparison import ComparatorPolicyLock

Role: TypeAlias = Literal["n01", "n02", "n03", "n04", "n05", "n06", "condition", "hook"]
HookPhase: TypeAlias = Literal[
    "post_quality_rejected", "post_clean_frame", "post_evaluated"
]
BindCode: TypeAlias = Literal[
    "UNSUPPORTED_BUNDLE_VERSION",
    "BUNDLE_DIGEST_MISMATCH",
    "PROVENANCE_MISMATCH",
    "ENGINEERING_LOCK_MISMATCH",
]


class NodeAdapterBinding(Record):
    model_config = ConfigDict(protected_namespaces=("model_validate", "model_dump"))
    stage: Role
    slot_id: Identifier
    io_version: Literal[
        "M3.1/1",
        "object-rule-match/v1",
        "stage1-n02-selection/2",
        "stage1-n02-selection/3",
        "stage1-n02-selection/4",
        "n04-coordinate-shards/1",
        "n06-coordinate-jev/1",
        "n06-coordinate-object-match/1",
    ]
    adapter_ref: AssetVersionRef
    renderer_ref: AssetVersionRef | None
    model_binding_ref: AssetVersionRef | None
    implementation_ref: AssetVersionRef

    @property
    def key(self) -> tuple[str, str]:
        return self.stage, self.slot_id

    @model_validator(mode="after")
    def check_role(self) -> Self:
        if self.io_version == "n04-coordinate-shards/1" and self.stage != "n04":
            raise ValueError("coordinate shards are an N04 protocol")
        if (
            self.io_version
            in (
                "object-rule-match/v1",
                "n06-coordinate-jev/1",
                "n06-coordinate-object-match/1",
            )
            and self.stage != "n06"
        ):
            raise ValueError("judgment protocol requires an N06 binding")
        if (
            self.io_version
            in (
                "stage1-n02-selection/2",
                "stage1-n02-selection/3",
                "stage1-n02-selection/4",
            )
            and self.stage != "n02"
        ):
            raise ValueError("subject and rule candidate selection is an N02 protocol")
        model = self.stage in {"n02", "n03", "n04", "n06"}
        if model != (self.model_binding_ref is not None) or model != (
            self.renderer_ref is not None
        ):
            raise ValueError("model roles require renderer and model locks")
        refs = [
            self.adapter_ref,
            self.implementation_ref,
            self.renderer_ref,
            self.model_binding_ref,
        ]
        if any(r and not valid_digest(r.content_hash) for r in refs):
            raise ValueError("component revision must lock its SHA-256")
        return self


def valid_digest(value: str) -> bool:
    import re

    return re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None


class ExecutionConfig(Record):
    n04_max_attempts: PositiveInt
    retry_partial: bool
    n04_capacity_bytes: PositiveInt
    n06_capacity_bytes: PositiveInt
    timeout_ms: PositiveInt
    capacity_estimator: Literal["utf8_bytes/v1"]
    grounding_profile_version: Identifier
    condition_language: Literal["condition/v1"]
    quality_measurement_version: Identifier
    som_rendering_version: Identifier


class CompactExecutionConfig(ExecutionConfig):
    n04_protocol: Literal["n04-coordinate-shards/1"]
    max_targets_per_shard: int = Field(default=5, ge=1, le=50)
    max_concurrent_shards: int = Field(default=2, ge=1, le=16)

    @model_validator(mode="after")
    def require_atomic_retry(self) -> Self:
        if self.retry_partial:
            raise ValueError("coordinate N04 uses mandatory full-shard reconciliation")
        return self


class GroundingProfile(Record):
    subject_ref: AssetVersionRef
    profile: dict[str, JsonValue]


class HookSchedule(Record):
    hook_id: Identifier
    run_on: list[HookPhase] = Field(min_length=1)

    @field_validator("run_on")
    @classmethod
    def sort_phases(cls, phases: list[HookPhase]) -> list[HookPhase]:
        return sorted(phases)

    @model_validator(mode="after")
    def check_phases(self) -> Self:
        ordered(self.run_on, "hook phases")
        return self


class DependencyRead(Record):
    fact_key: Identifier
    consumer_input_path: Identifier
    use: Literal["condition", "argument"]
    value_type: CanonicalType


class LocalDataEdge(Record):
    rule_ref: AssetVersionRef
    step_key: Identifier
    predecessor_step: Identifier
    reads: list[DependencyRead] = Field(min_length=1)

    @field_validator("reads")
    @classmethod
    def sort_reads(cls, reads: list[DependencyRead]) -> list[DependencyRead]:
        return sorted(reads, key=lambda r: (r.consumer_input_path, r.fact_key, r.use))

    @model_validator(mode="after")
    def check_reads(self) -> Self:
        ordered(
            ((r.consumer_input_path, r.fact_key, r.use) for r in self.reads),
            "edge input reads",
        )
        return self


class GraphCompilationSettings(Record):
    bindings: list[NodeAdapterBinding]
    execution_config: CompactExecutionConfig | ExecutionConfig
    grounding_profiles: list[GroundingProfile]
    hook_schedules: list[HookSchedule]
    data_edges: list[LocalDataEdge]
    evaluator_version_ref: AssetVersionRef

    @field_validator("bindings")
    @classmethod
    def sort_bindings(cls, rows: list[NodeAdapterBinding]) -> list[NodeAdapterBinding]:
        return sorted(rows, key=lambda r: r.key)

    @field_validator("grounding_profiles")
    @classmethod
    def sort_profiles(cls, rows: list[GroundingProfile]) -> list[GroundingProfile]:
        return sorted(rows, key=lambda r: r.subject_ref.asset_id)

    @field_validator("hook_schedules")
    @classmethod
    def sort_schedules(cls, rows: list[HookSchedule]) -> list[HookSchedule]:
        return sorted(rows, key=lambda r: r.hook_id)

    @field_validator("data_edges")
    @classmethod
    def sort_edges(cls, rows: list[LocalDataEdge]) -> list[LocalDataEdge]:
        return sorted(
            rows, key=lambda r: (r.rule_ref.asset_id, r.step_key, r.predecessor_step)
        )

    @model_validator(mode="after")
    def check_keys(self) -> Self:
        ordered((b.key for b in self.bindings), "installed roles")
        coordinate = any(
            b.io_version == "n04-coordinate-shards/1" for b in self.bindings
        )
        if coordinate != isinstance(self.execution_config, CompactExecutionConfig):
            raise ValueError(
                "N04 coordinate binding and execution configuration must agree"
            )
        if coordinate != any(
            b.io_version in ("n06-coordinate-jev/1", "n06-coordinate-object-match/1")
            for b in self.bindings
        ):
            raise ValueError("coordinate N04 requires a rule-scoped N06 binding")
        ordered(
            (p.subject_ref.asset_id for p in self.grounding_profiles),
            "grounding profiles",
        )
        ordered((s.hook_id for s in self.hook_schedules), "hook schedules")
        ordered(
            (
                (e.rule_ref.asset_id, e.step_key, e.predecessor_step)
                for e in self.data_edges
            ),
            "rule data edges",
        )
        return self


class RuleSelectionSemantics(Record):
    required_question_refs: list[AssetVersionRef]
    applicable_subject_refs: list[AssetVersionRef]
    target_kinds: list[TargetKind]
    rule_ref: AssetVersionRef
    category_id: Identifier
    violation_semantics: dict[str, JsonValue]
    candidate_definition: dict[str, JsonValue]


class ToolOutputContract(Record, FactFieldSchema):
    description: str


class ToolCapabilityProjection(Record):
    tool_ref: AssetVersionRef
    implementation_id: Identifier
    implementation_version: Identifier
    input_schema: dict[str, JsonValue]
    supported_scopes: list[Literal["OBJECT", "OBJECT_GROUP", "GLOBAL"]] = Field(
        min_length=1
    )
    output_fields: list[ToolOutputContract]

    @model_validator(mode="after")
    def check_output_schema(self) -> Self:
        ordered(self.supported_scopes, "supported tool scopes")
        ordered((f.field_key for f in self.output_fields), "tool output schema")
        return self


class PromptProjection(Record):
    asset_ref: AssetVersionRef
    prompt: dict[str, JsonValue]
    component_refs: list[AssetVersionRef]


class GraphEngineeringManifest(BundleEngineeringManifest):
    graph: GraphCompilationSettings
    execution_config_digest: Digest
    selection: list[RuleSelectionSemantics]
    tool_capabilities: list[ToolCapabilityProjection]
    prompts: list[PromptProjection]

    @model_validator(mode="after")
    def check_engineering(self) -> Self:
        if self.execution_config_digest != digest(self.graph.execution_config):
            raise ValueError("execution config digest mismatch")
        ordered((r.category_id for r in self.selection), "selection semantics")
        ordered(
            (t.tool_ref.asset_id for t in self.tool_capabilities), "tool capabilities"
        )
        ordered((p.asset_ref.asset_id for p in self.prompts), "prompt projections")
        roles = {b.key: b for b in self.graph.bindings}
        required = {(s, s) for s in ("n01", "n02", "n03", "n04", "n06", "condition")}
        required.update(("n05", t.tool_ref.asset_id) for t in self.tool_capabilities)
        required.update(("hook", h.hook_id) for h in self.scene_hooks)
        if roles.keys() != required:
            raise ValueError("engineering roles do not cover the executable slots")
        if (
            {b.adapter_ref for b in roles.values()} != set(self.adapter_refs)
            or {b.model_binding_ref for b in roles.values() if b.model_binding_ref}
            != set(self.model_binding_refs)
            or {b.renderer_ref for b in roles.values() if b.renderer_ref}
            != set(self.renderer_refs)
        ):
            raise ValueError("role locks differ from engineering manifest")
        if (
            roles["condition", "condition"].implementation_ref
            != self.graph.evaluator_version_ref
        ):
            raise ValueError("condition evaluator revision mismatch")
        if {s.hook_id for s in self.graph.hook_schedules} != {
            h.hook_id for h in self.scene_hooks
        }:
            raise ValueError("hook schedule coverage mismatch")
        for hook in self.scene_hooks:
            if (
                roles["hook", hook.hook_id].implementation_ref.asset_id
                != hook.execution_ref
            ):
                raise ValueError("hook role differs from its execution reference")
        for tool in self.tool_capabilities:
            impl = roles["n05", tool.tool_ref.asset_id].implementation_ref
            if (impl.asset_id, impl.version) != (
                tool.implementation_id,
                tool.implementation_version,
            ):
                raise ValueError("tool capability and installation revisions differ")
        return self


class RegistrySnapshotRef(Record):
    registry_id: Identifier
    revision: Identifier
    snapshot_digest: Digest


class BoundDeployment(Record):
    compiler_version: Literal["M3.1/2"]
    bundle_digest: Digest
    policy_lock: ComparatorPolicyLock
    execution_config_digest: Digest
    registry_snapshot_ref: RegistrySnapshotRef
    bindings: list[NodeAdapterBinding]
    deployment_digest: Digest

    @property
    def object_rule_matching(self) -> bool:
        return any(
            b.stage == "n06"
            and b.io_version
            in ("object-rule-match/v1", "n06-coordinate-object-match/1")
            for b in self.bindings
        )

    @property
    def rule_scoped_n06(self) -> bool:
        return any(
            b.io_version in ("n06-coordinate-jev/1", "n06-coordinate-object-match/1")
            for b in self.bindings
        )

    @property
    def requires_score_tool_proof(self) -> bool:
        return self.object_rule_matching and any(
            b.stage == "n05" for b in self.bindings
        )

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        ordered((b.key for b in self.bindings), "resolved bindings")
        if self.deployment_digest != digest(
            [
                "M3.1/deployment/1",
                self.compiler_version,
                self.bundle_digest,
                self.policy_lock,
                self.execution_config_digest,
                self.registry_snapshot_ref,
                self.bindings,
            ]
        ):
            raise ValueError("deployment digest mismatch")
        return self


class DeploymentBindFailure(Record):
    code: BindCode
    issues: list[str] = Field(min_length=1)
    expected_refs: list[AssetVersionRef]
    actual_refs: list[AssetVersionRef]
