"""Sealed Planner inputs to M1 for one image (D05 §7.8 and §9.4)."""

from typing import Self

from pydantic import Field, field_validator, model_validator

from ._bundle_values import _BundleModel, ordered
from .base import AssetVersionRef, NonNegativeInt, TargetKind, require_unique
from .canonical import digest
from .evaluation import RuleTargetEvaluation
from .snapshot_values import Digest, Identifier
from .tool_execution_plan import ExecutableToolPlan
from .wp_a2_runtime import TargetReferenceEntry


class ImageTargetCatalog(_BundleModel):
    """N03 targets for one image. A clean frame can have zero targets."""

    entries: list[TargetReferenceEntry]
    image_execution_id: str
    catalog_digest: str

    @field_validator("entries")
    @classmethod
    def order_entries(
        cls, entries: list[TargetReferenceEntry]
    ) -> list[TargetReferenceEntry]:
        entries = sorted(entries, key=lambda e: e.target_ref_index)
        require_unique((e.target_ref_index for e in entries), "target_ref_index")
        require_unique((e.target_instance_id for e in entries), "target_instance_id")
        return entries


class ObservationTask(_BundleModel):
    task_id: Identifier
    target_index: NonNegativeInt
    question_index: NonNegativeInt
    target_instance_id: Identifier
    target_kind: TargetKind
    question_ref: AssetVersionRef
    source_rule_refs: list[AssetVersionRef] = Field(min_length=1)

    @staticmethod
    def identity(image: str, target: str, question_id: str) -> str:
        return "task:" + digest([image, target, question_id])

    @model_validator(mode="after")
    def check_sources(self) -> Self:
        ordered((r.asset_id for r in self.source_rule_refs), "task sources")
        return self


class BundleImagePlan(_BundleModel):
    bundle_digest: Digest
    planner_version: Identifier
    target_catalog: ImageTargetCatalog
    active_evaluations: list[RuleTargetEvaluation]
    observation_tasks: list[ObservationTask]
    tool_plan: ExecutableToolPlan
    target_planning_snapshot_hash: Digest

    @model_validator(mode="after")
    def check_image(self) -> Self:
        image = self.target_catalog.image_execution_id
        if self.tool_plan.image_execution_id != image:
            raise ValueError(
                "target catalog and physical plan belong to different images"
            )
        targets = {e.target_instance_id: e for e in self.target_catalog.entries}
        ordered(
            ((e.target_instance_id, e.category_id) for e in self.active_evaluations),
            "active evaluations",
        )
        active = set()
        for e in self.active_evaluations:
            if (
                e.target_instance_id not in targets
                or targets[e.target_instance_id].target_kind != e.target_kind
            ):
                raise ValueError("evaluation differs from target catalog")
            active.add((e.target_instance_id, e.rule_ref))
        evaluated_targets = {target for target, _ in active}
        for entry in self.tool_plan.entries:
            if not active or (
                entry.target_instance_id is not None
                and entry.target_instance_id not in evaluated_targets
            ):
                raise ValueError(
                    "physical tool entry outside active target evaluations"
                )
        ordered(
            (
                (t.target_instance_id, t.question_ref.asset_id)
                for t in self.observation_tasks
            ),
            "observation tasks",
        )
        for task in self.observation_tasks:
            t = targets.get(task.target_instance_id)
            if (
                t is None
                or t.target_ref_index != task.target_index
                or t.target_kind != task.target_kind
                or task.task_id
                != task.identity(
                    image, t.target_instance_id, task.question_ref.asset_id
                )
                or any(
                    (t.target_instance_id, r) not in active
                    for r in task.source_rule_refs
                )
            ):
                raise ValueError("observation task has an invalid target or source")
        if self.target_planning_snapshot_hash != digest(
            self.model_dump(exclude={"target_planning_snapshot_hash"})
        ):
            raise ValueError("target planning snapshot digest mismatch")
        return self
