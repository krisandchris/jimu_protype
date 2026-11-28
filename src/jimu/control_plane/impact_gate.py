"""Compare published producer contracts at the fields used by exact Rule locks."""

from collections.abc import Iterator
from typing import Literal, Self, TypeAlias

from pydantic import Field, model_validator

from jimu.contracts import AssetVersionRef
from jimu.contracts.snapshot_values import Identifier, ImmutableModel

from .assets import (
    OutputFieldDefinition,
    QuestionDefinition,
    RuleDefinition,
    SubjectDefinition,
    ToolCapabilityDefinition,
    ToolOutputDefinition,
)
from .hashing import canonical_json

SharedAsset: TypeAlias = (
    SubjectDefinition | QuestionDefinition | ToolCapabilityDefinition
)
ImpactReason: TypeAlias = Literal[
    "field_removed",
    "field_type_changed",
    "field_presence_changed",
    "subject_classification_changed",
    "tool_input_schema_changed",
    "tool_scope_removed",
]


class BreakingImpact(ImmutableModel):
    asset_type: Literal["subject", "question", "tool"]
    before: AssetVersionRef
    candidate: AssetVersionRef
    rule_ref: AssetVersionRef
    path: str
    field_key: str | None
    reason: ImpactReason

    @model_validator(mode="after")
    def validate_revisions(self) -> Self:
        if (
            self.before.asset_id != self.candidate.asset_id
            or self.before.version == self.candidate.version
        ):
            raise ValueError("an impact compares distinct revisions of the same asset")
        return self


class ImpactReview(ImmutableModel):
    reviewer: Identifier
    rationale: Identifier
    decision: Literal["retain_exact_rule_locks"]
    impacts: list[BreakingImpact] = Field(min_length=1)

    @model_validator(mode="after")
    def unique_impacts(self) -> Self:
        if len(set(self.impacts)) != len(self.impacts):
            raise ValueError("duplicate reviewed impact")
        return self


def _field_change(
    old: OutputFieldDefinition | ToolOutputDefinition,
    new: OutputFieldDefinition | ToolOutputDefinition | None,
) -> ImpactReason | None:
    if new is None:
        return "field_removed"
    if canonical_json(old.data_type) != canonical_json(new.data_type):
        return "field_type_changed"
    if old.nullable != new.nullable:
        return "field_presence_changed"
    if isinstance(old, OutputFieldDefinition) and isinstance(
        new, OutputFieldDefinition
    ):
        if (old.required, old.unknown_allowed) != (new.required, new.unknown_allowed):
            return "field_presence_changed"
        # CanonicalType carries members and required bits, while declaration details
        # independently specify nullable and unknown_allowed for nested fields.
        if set(_nested_presence(old)) != set(_nested_presence(new)):
            return "field_presence_changed"
    return None


def _nested_presence(
    parent: OutputFieldDefinition,
    path: tuple[str, ...] = (),
) -> Iterator[tuple[tuple[str, ...], bool, bool]]:
    for field in parent.nested_fields:
        child = (*path, field.field_key)
        if field.nullable or not field.unknown_allowed:
            yield child, field.nullable, field.unknown_allowed
        yield from _nested_presence(field, child)


def breaking_change(
    old: SharedAsset,
    new: SharedAsset,
    rule: RuleDefinition,
    path: str,
    field_key: str | None,
) -> ImpactReason | None:
    if isinstance(old, QuestionDefinition) and isinstance(new, QuestionDefinition):
        prior = next((f for f in old.output_fields if f.field_key == field_key), None)
        if prior is None:
            return None
        after = next((f for f in new.output_fields if f.field_key == field_key), None)
        return _field_change(prior, after)
    if isinstance(old, SubjectDefinition) and isinstance(new, SubjectDefinition):
        if (old.subject_type, old.parent_subject_id) != (
            new.subject_type,
            new.parent_subject_id,
        ):
            return "subject_classification_changed"
    if isinstance(old, ToolCapabilityDefinition) and isinstance(
        new, ToolCapabilityDefinition
    ):
        if field_key is not None:
            fact = next((f for f in old.output_schema if f.fact_key == field_key), None)
            if fact is None:
                return None
            updated = next(
                (f for f in new.output_schema if f.fact_key == field_key), None
            )
            return _field_change(fact, updated)
        for step in rule.tool_plan_steps:
            if path != f"tool_plan_steps[{step.step_key}].tool_ref":
                continue
            needed = (
                {"GLOBAL"} if step.tool_scope == "GLOBAL" else set(rule.target_kinds)
            )
            if needed.intersection(old.supported_scopes) - set(new.supported_scopes):
                return "tool_scope_removed"
            if old.input_schema != new.input_schema:
                return "tool_input_schema_changed"
    return None
