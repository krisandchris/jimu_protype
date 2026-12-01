"""Project hypothetical grounding through the normal coordinate N04 planner."""

from typing import Annotated, Literal, TypedDict

from pydantic import Field, PositiveInt

from jimu.contracts import (
    AssetVersionRef,
    CompiledBundle,
    GroundingCandidates,
    MatchedRuleSet,
    RuleMatch,
    StrictModel,
    TargetKind,
)
from jimu.contracts.canonical import digest
from jimu.contracts.graph_engineering import (
    CompactExecutionConfig,
    GraphEngineeringManifest,
)
from jimu.contracts.image_execution import GroundingCandidateRow
from jimu.contracts.observation_question import model_json
from jimu.contracts.observation_shards import ObservationShardPlan
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.runtime.graph_plan import index_grounding, project_graph_plan
from jimu.runtime.observation_shards import quantize, shard_inputs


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


class ObservationSimulation(StrictModel):
    source: Literal["assumed_targets"] = "assumed_targets"
    release_ref: AssetVersionRef
    bundle_digest: Digest
    status: Literal["planned", "zero_tasks", "legacy_protocol", "configuration_missing"]
    max_targets_per_shard: int | None = None
    shards: list[SimulatedShard] = Field(default_factory=list)


class _Identity(TypedDict):
    release_ref: AssetVersionRef
    bundle_digest: str


def simulate_observation(
    bundle: CompiledBundle, assumptions: SimulationInput
) -> ObservationSimulation:
    identity: _Identity = {
        "release_ref": bundle.source_snapshot_ref,
        "bundle_digest": bundle.bundle_hash,
    }
    manifest = bundle.engineering_manifest
    if not isinstance(manifest, GraphEngineeringManifest):
        return ObservationSimulation(**identity, status="configuration_missing")
    config = manifest.graph.execution_config
    if not isinstance(config, CompactExecutionConfig):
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
    shards = shard_inputs(bundle, plan, assumptions.width, assumptions.height, config)
    return ObservationSimulation(
        **identity,
        status="planned" if shards else "zero_tasks",
        max_targets_per_shard=config.max_targets_per_shard,
        shards=[
            SimulatedShard(
                mapping=body.shard,
                task_text=model_json(
                    [owner.wire.model_dump(mode="json") for owner in body.shard.owners]
                ),
            )
            for body in shards
        ],
    )
