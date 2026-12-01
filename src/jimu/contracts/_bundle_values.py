"""Wire invariants shared by the sealed plans and their entries."""

from collections.abc import Iterable
from graphlib import CycleError, TopologicalSorter
from typing import Final, Literal, TypeVar

from .base import TargetKind
from .observation_question import QuestionScope
from .snapshot_values import CanonicalSnapshotModel as _BundleModel
from .wp_a1_ast import ObservationScope

__all__ = ["PROTOCOL", "_BundleModel", "ordered", "target_kinds", "validate_dag"]

PROTOCOL: Final = "M2.2/1"
_Key = TypeVar("_Key", str, tuple[str, ...])


def ordered(keys: Iterable[_Key], label: str) -> None:
    items = list(keys)
    if items != sorted(set(items)):
        raise ValueError(f"{label} must have unique keys in ascending order")


def target_kinds(scope: ObservationScope) -> list[TargetKind]:
    return ["OBJECT", "OBJECT_GROUP"] if scope == "BOTH" else [scope]


def question_target_kinds(scope: QuestionScope) -> list[TargetKind | Literal["GLOBAL"]]:
    return ["OBJECT", "OBJECT_GROUP"] if scope == "BOTH" else [scope]


def validate_dag(edges: dict[str, list[str]]) -> None:
    for node, parents in edges.items():
        if any(parent not in edges for parent in parents):
            raise ValueError(f"dangling step dependency at {node}")
    try:
        TopologicalSorter(edges).prepare()
    except CycleError as exc:
        raise ValueError("TOOL_PLAN_CYCLE") from exc
