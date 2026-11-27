"""Shared immutable JSON containers and wire scalar constraints."""

from __future__ import annotations

import math
from typing import Annotated, Literal, Never, Self, TypeAlias

from pydantic import Field, model_validator

from .base import StrictModel
from .wp_a1_types import require_auditable_integer

Identifier: TypeAlias = Annotated[str, Field(min_length=1)]
Digest: TypeAlias = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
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


def _read_only(*args: object, **kwargs: object) -> Never:
    raise TypeError("snapshot collections are read-only")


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
    if isinstance(value, (_FrozenList, _FrozenDict, _ImmutableModel)):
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
        raise ValueError("snapshot numbers must be finite")
    if isinstance(value, str):
        value.encode("utf-8")
    return value


class _ImmutableModel(StrictModel):
    @model_validator(mode="after")
    def freeze_values(self) -> Self:
        for name in type(self).model_fields:
            object.__setattr__(self, name, _freeze(getattr(self, name)))
        return self
