"""Shared value constraints of authoring documents."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, ClassVar, Literal, TypeAlias

from pydantic import BeforeValidator, Field, JsonValue

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.snapshot_values import AssetType as AssetType
from jimu.contracts.snapshot_values import Digest as Digest
from jimu.contracts.snapshot_values import Identifier as Identifier
from jimu.contracts.snapshot_values import ImmutableModel

LifecycleStatus: TypeAlias = Literal[
    "draft", "candidate", "review", "approved", "published", "deprecated", "archived"
]
# D03 leaves the grammar of embedded prompt/parameter documents open. Physical
# identities and dependency products have dedicated owners in D05 §0.2.
_EXECUTION_FIELDS = frozenset(
    {
        "image_execution_id",
        "target_instance_id",
        "entry_id",
        "tool_run_id",
        "template_step_id",
        "compiled_bundle",
        "compiled_tool_plan_digest",
        "runtime_tool_plan_hash",
        "bundle_digest",
        "catalog_digest",
        "category_index",
        "question_index",
        "target_ref_index",
        "n04_final_attempt_id",
        "n05_execution_id",
        "required_fact_keys",
        "compiled_rule_field_dependencies",
        "compiled_rule_tool_dependencies",
        "raw_ranking",
        "active_ranking",
        "top_verdict",
        "comparison_status",
        "final_decision",
        "needs_hitl",
    }
)


def _check_json(value: object) -> object:
    if isinstance(value, dict):
        if {"asset_id", "version", "content_hash"} <= value.keys():
            raise ValueError("asset locks belong in typed declaration references")
        if not all(isinstance(key, str) for key in value):
            raise ValueError("declaration template keys must be strings")
        forbidden = sorted(_EXECUTION_FIELDS.intersection(value))
        if forbidden:
            names = ", ".join(repr(key) for key in forbidden)
            raise ValueError(f"invalid declaration template key: {names}")
        for key in sorted(value):
            key.encode("utf-8")
            _check_json(value[key])
    elif isinstance(value, list):
        for item in value:
            _check_json(item)
    elif type(value) not in (str, int, float, bool, type(None)):
        raise ValueError("template values must be JSON")
    return value


TemplateObject: TypeAlias = Annotated[
    dict[str, JsonValue], BeforeValidator(_check_json)
]


def declaration_input(value: object) -> object:
    """Validate nested model instances through their wire fields at trust boundaries."""
    if isinstance(value, StrictModel):
        return value.model_dump(mode="python", warnings=False)
    if isinstance(value, Mapping):
        return {key: declaration_input(item) for key, item in value.items()}
    if isinstance(value, list):
        return [declaration_input(item) for item in value]
    return value


class DeclarationModel(ImmutableModel):
    unordered_fields: ClassVar[frozenset[str]] = frozenset()


class VersionedDeclaration(DeclarationModel):
    id_field: ClassVar[str]
    asset_type: AssetType
    version: Identifier
    content_hash: Digest
    lifecycle_status: LifecycleStatus
    metadata: TemplateObject = Field(default_factory=dict)

    @property
    def asset_id(self) -> str:
        identifier: str = getattr(self, self.id_field)
        return identifier

    @property
    def asset_ref(self) -> AssetVersionRef:
        from .hashing import asset_version_ref

        return asset_version_ref(self)
