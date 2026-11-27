"""D05 §3.4 image-local physical tool entry identities."""

from typing import Self

from pydantic import JsonValue, model_validator

from ._bundle_values import _BundleModel, ordered, validate_dag
from .base import AssetVersionRef
from .canonical import digest
from .compiled_plans import CompiledToolPlanStep
from .snapshot_values import Digest, Identifier
from .wp_a1_ast import ToolScope


class ToolPlanEntry(_BundleModel):
    entry_id: Identifier
    template_step_id: Identifier
    tool_ref: AssetVersionRef
    tool_scope: ToolScope
    target_instance_id: Identifier | None
    input_binding: dict[str, JsonValue]
    input_binding_hash: Digest
    precondition_expression: dict[str, JsonValue] | None
    precondition_digest: Digest
    dependency_entry_ids: list[Identifier]

    @model_validator(mode="after")
    def check_entry(self) -> Self:
        ordered(self.dependency_entry_ids, "physical predecessors")
        if (self.target_instance_id is None) != (self.tool_scope == "GLOBAL"):
            raise ValueError("physical target differs from tool scope")
        if self.input_binding_hash != digest(
            self.input_binding
        ) or self.precondition_digest != digest(self.precondition_expression):
            raise ValueError("physical parameter or precondition digest mismatch")
        if self.template_step_id != CompiledToolPlanStep.identity(
            self.tool_ref,
            self.tool_scope,
            self.input_binding_hash,
            self.precondition_digest,
        ):
            raise ValueError("physical entry differs from its template signature")
        return self

    @staticmethod
    def identity(image: str, template: str, target: str | None) -> str:
        return "entry:" + digest([image, template, target])


class ExecutableToolPlan(_BundleModel):
    image_execution_id: Identifier
    compiled_tool_plan_digest: Digest
    entries: list[ToolPlanEntry]
    runtime_tool_plan_hash: Digest

    @model_validator(mode="after")
    def check_plan(self) -> Self:
        ordered((e.entry_id for e in self.entries), "physical entries")
        for e in self.entries:
            if e.entry_id != e.identity(
                self.image_execution_id, e.template_step_id, e.target_instance_id
            ):
                raise ValueError("entry_id differs from image, template or target")
        validate_dag({e.entry_id: e.dependency_entry_ids for e in self.entries})
        if self.runtime_tool_plan_hash != digest(
            [self.compiled_tool_plan_digest, self.image_execution_id, self.entries]
        ):
            raise ValueError("runtime tool plan hash mismatch")
        return self
