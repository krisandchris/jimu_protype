"""Wire invariants shared by the sealed plans and their entries."""

import json
from collections.abc import Iterable
from graphlib import CycleError, TopologicalSorter
from typing import Any, Final, TypeVar

from ._canonical import canonical_bytes
from ._snapshot import _ImmutableModel
from .base import TargetKind
from .wp_a1_ast import ObservationScope

PROTOCOL: Final = "M2.2/1"
_Key = TypeVar("_Key", str, tuple[str, ...])


def ordered(keys: Iterable[_Key], label: str) -> None:
    items = list(keys)
    if items != sorted(set(items)):
        raise ValueError(f"{label} must have unique keys in ascending order")


def target_kinds(scope: ObservationScope) -> list[TargetKind]:
    return ["OBJECT", "OBJECT_GROUP"] if scope == "BOTH" else [scope]


def validate_dag(edges: dict[str, list[str]]) -> None:
    for node, parents in edges.items():
        if any(parent not in edges for parent in parents):
            raise ValueError(f"dangling step dependency at {node}")
    try:
        TopologicalSorter(edges).prepare()
    except CycleError as exc:
        raise ValueError("TOOL_PLAN_CYCLE") from exc


class _BundleModel(_ImmutableModel):
    def model_dump_json(
        self, *, indent: int | None = None, ensure_ascii: bool = False, **options: Any
    ) -> str:
        # pydantic-core versions differ on exponent signs. Pin the wire codec.
        wire = canonical_bytes(self.model_dump(mode="json", **options))
        if indent is None and not ensure_ascii:
            return wire.decode("utf-8")
        return json.dumps(
            json.loads(wire),
            indent=indent,
            ensure_ascii=ensure_ascii,
            separators=(",", ":") if indent is None else None,
            allow_nan=False,
        )
