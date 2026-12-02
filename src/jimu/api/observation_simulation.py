"""Project hypothetical grounding through the normal coordinate N04 planner."""

import subprocess
import sys
from typing import Annotated, Literal, TypedDict

from pydantic import Field, JsonValue, PositiveInt, TypeAdapter

from jimu.contracts import (
    AssetVersionRef,
    CompiledBundle,
    GraphImagePlan,
    GroundingCandidates,
    ImageQualityAssessment,
    MatchedRuleSet,
    RuleMatch,
    StrictModel,
    TargetKind,
)
from jimu.contracts.adapter_io import ObservationInput
from jimu.contracts.canonical import digest
from jimu.contracts.graph_engineering import (
    CompactExecutionConfig,
    GraphEngineeringManifest,
)
from jimu.contracts.image_execution import GroundingCandidateRow
from jimu.contracts.observation_question import model_json
from jimu.contracts.observation_shards import (
    CompactObservationInput,
    ObservationShardPlan,
)
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.runtime.graph_plan import index_grounding, project_graph_plan
from jimu.runtime.observation_shards import quantize, shard_inputs
from jimu.runtime.observation_visual import build_visual


class AssumedTarget(StrictModel):
    target_instance_id: Identifier
    subject_ref: AssetVersionRef
    target_kind: TargetKind = "OBJECT"
    bbox: Annotated[list[int | float], Field(min_length=4, max_length=4)] | None = None
    member_target_ids: list[Identifier] = Field(default_factory=list)


class SimulationInput(StrictModel):
    width: PositiveInt
    height: PositiveInt
    targets: list[AssumedTarget] = Field(max_length=200)


class SimulatedShard(StrictModel):
    mapping: ObservationShardPlan
    task_text: str
    model_input: dict[str, JsonValue] | None = None


class ObservationSimulation(StrictModel):
    source: Literal["assumed_targets"] = "assumed_targets"
    release_ref: AssetVersionRef
    bundle_digest: Digest
    status: Literal["planned", "zero_tasks", "legacy_protocol", "configuration_missing"]
    max_targets_per_shard: int | None = None
    shards: list[SimulatedShard] = Field(default_factory=list)
    historical_input: dict[str, JsonValue] | None = None


class _Identity(TypedDict):
    release_ref: AssetVersionRef
    bundle_digest: str


def simulate_observation(
    bundle: CompiledBundle, assumptions: SimulationInput, *, include_input: bool = False
) -> ObservationSimulation:
    identity: _Identity = {
        "release_ref": bundle.source_snapshot_ref,
        "bundle_digest": bundle.bundle_hash,
    }
    manifest = bundle.engineering_manifest
    if not isinstance(manifest, GraphEngineeringManifest):
        return ObservationSimulation(**identity, status="configuration_missing")
    config = manifest.graph.execution_config
    if not isinstance(config, CompactExecutionConfig) and not include_input:
        return ObservationSimulation(**identity, status="legacy_protocol")
    image = "simulation"
    for target in assumptions.targets:
        if target.bbox is not None:
            quantize(target.bbox, assumptions.width, assumptions.height)
    grounding = index_grounding(
        GroundingCandidates(
            image_execution_id=image,
            rows=[
                GroundingCandidateRow(
                    **target.model_dump(),
                    visual_anchor=target.target_instance_id,
                    source_ref="assumed_targets",
                )
                for target in assumptions.targets
            ],
        )
    )
    subjects = {row.subject_ref for row in grounding.rows}
    matches = MatchedRuleSet(
        matches=[
            RuleMatch(rule_ref=rule.rule_ref, subject_refs=matched)
            for rule in manifest.selection
            if (
                matched := [
                    ref for ref in rule.applicable_subject_refs if ref in subjects
                ]
            )
        ]
    )
    plan = project_graph_plan(
        bundle,
        manifest,
        matches,
        grounding,
        image=image,
        image_digest=digest(["assumed_targets", assumptions]),
        deployment_digest=digest(["simulation", bundle.bundle_hash]),
    )
    if not isinstance(config, CompactExecutionConfig):
        return ObservationSimulation(
            **identity,
            status="legacy_protocol" if plan.base.observation_tasks else "zero_tasks",
            historical_input=_historical_input(bundle, manifest, plan, assumptions),
        )
    shards = shard_inputs(bundle, plan, assumptions.width, assumptions.height, config)
    inputs = (
        preview_inputs(shards) if include_input and shards else [None] * len(shards)
    )
    return ObservationSimulation(
        **identity,
        status="planned" if shards else "zero_tasks",
        max_targets_per_shard=config.max_targets_per_shard,
        shards=[
            SimulatedShard(
                mapping=body.shard,
                model_input=model_input,
                task_text=model_json(
                    [owner.wire.model_dump(mode="json") for owner in body.shard.owners]
                ),
            )
            for body, model_input in zip(shards, inputs, strict=True)
        ],
    )


def preview_inputs(shards: list[CompactObservationInput]) -> list[dict[str, JsonValue]]:
    raw = _host_preview(TypeAdapter(list[CompactObservationInput]).dump_json(shards))
    return TypeAdapter(list[dict[str, JsonValue]]).validate_json(raw)


def preview_historical_question(raw: bytes, version: str) -> dict[str, JsonValue]:
    return TypeAdapter(dict[str, JsonValue]).validate_json(
        _host_preview(raw, "draft", version)
    )


def _historical_input(
    bundle: CompiledBundle,
    manifest: GraphEngineeringManifest,
    plan: GraphImagePlan,
    assumptions: SimulationInput,
) -> dict[str, JsonValue] | None:
    slot = next((row for row in manifest.graph.bindings if row.stage == "n04"), None)
    renderer = slot.renderer_ref if slot else None
    if (
        not plan.base.observation_tasks
        or renderer is None
        or renderer.asset_id != "n04-vllm-double-png"
        or renderer.version not in ("1", "2")
    ):
        return None
    visual = build_visual(
        plan.grounding_catalog,
        ImageQualityAssessment(
            status="accepted",
            width=assumptions.width,
            height=assumptions.height,
            usable_area_ratio=1,
            blur=0.0,
            occlusion_ratio=0,
            reasons=[],
        ),
        digest(["assumed_targets", assumptions]),
        manifest.graph.execution_config.som_rendering_version,
    )
    logical = ObservationInput(
        plan_digest=plan.plan_digest,
        question_catalog=bundle.n04_plan.question_catalog,
        target_catalog=plan.base.target_catalog,
        visual=visual,
        tasks=sorted(
            plan.base.observation_tasks,
            key=lambda task: (task.target_index, task.question_index),
        ),
    )
    raw = _host_preview(logical.model_dump_json().encode(), renderer.version)
    return TypeAdapter(dict[str, JsonValue]).validate_json(raw)


def _host_preview(raw: bytes, *args: str) -> bytes:
    result = subprocess.run(
        [sys.executable, "-m", "jimu_host.observation_preview", *args],
        input=raw,
        capture_output=True,
        check=True,
        timeout=30,
    )
    return result.stdout
