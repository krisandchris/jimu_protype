"""Shared value constraints of authoring documents."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Annotated, ClassVar, Literal, Never, Self, TypeAlias

from pydantic import BeforeValidator, Field, JsonValue, model_validator

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.wp_a1_types import require_auditable_integer

Identifier: TypeAlias = Annotated[str, Field(min_length=1)]
Digest: TypeAlias = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
LifecycleStatus: TypeAlias = Literal[
    "draft", "candidate", "review", "approved", "published", "deprecated", "archived"
]
AssetType: TypeAlias = Literal[
    "subject",
    "question",
    "rule",
    "tool",
    "ranking_policy",
    "mapping_policy",
    "prompt_master",
    "shared_component",
    "scenario",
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
        for key, item in value.items():
            if not isinstance(key, str) or key in _EXECUTION_FIELDS:
                raise ValueError(f"invalid declaration template key: {key!r}")
            key.encode("utf-8")
            _check_json(item)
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


def _read_only(*args: object, **kwargs: object) -> Never:
    raise TypeError("declaration collections are read-only")


class _FrozenList(list[object]):
    __setitem__ = __delitem__ = __iadd__ = __imul__ = _read_only
    append = clear = extend = insert = pop = remove = reverse = sort = _read_only

    def __deepcopy__(self, memo: dict[int, object]) -> Self:
        return self


class _FrozenDict(dict[str, object]):
    __setitem__ = __delitem__ = __ior__ = _read_only
    clear = pop = popitem = setdefault = update = _read_only

    def __deepcopy__(self, memo: dict[int, object]) -> Self:
        return self


def _freeze(value: object) -> object:
    if isinstance(value, (_FrozenList, _FrozenDict, DeclarationModel)):
        return value
    if isinstance(value, list):
        return _FrozenList(_freeze(item) for item in value)
    if isinstance(value, dict):
        return _FrozenDict((key, _freeze(item)) for key, item in value.items())
    if isinstance(value, StrictModel):
        # Shared AST and CanonicalType instances can contain caller-owned lists.
        return value.model_copy(
            update={
                key: _freeze(getattr(value, key)) for key in type(value).model_fields
            }
        )
    if type(value) is int:
        require_auditable_integer(value)
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("declaration numbers must be finite")
    if isinstance(value, str):
        value.encode("utf-8")
    return value


class DeclarationModel(StrictModel):
    unordered_fields: ClassVar[frozenset[str]] = frozenset()

    @model_validator(mode="after")
    def freeze_values(self) -> Self:
        for name in type(self).model_fields:
            object.__setattr__(self, name, _freeze(getattr(self, name)))
        return self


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
