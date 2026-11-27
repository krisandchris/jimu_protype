"""Frozen WP-A1/1.1 operator registry, including directional membership signatures."""

from itertools import product
from types import MappingProxyType
from typing import Final, Literal, get_args

from jimu.contracts.wp_a1_ast import (
    OperandConstraint,
    OperatorSignature,
    OperatorSpec,
    RegistryVersion,
)
from jimu.contracts.wp_a1_types import CanonicalKind

_ALL: list[CanonicalKind] = list(get_args(CanonicalKind))
_BOOL: list[CanonicalKind] = ["boolean"]
_NUMERIC: list[CanonicalKind] = ["integer", "number"]


def _signature(
    name: str,
    left: list[CanonicalKind],
    right: list[CanonicalKind] | None = None,
    relation: Literal["independent", "same_as_left", "array_of_left"] = "independent",
    output: CanonicalKind = "boolean",
) -> OperatorSignature:
    return OperatorSignature(
        signature_id=name,
        left=OperandConstraint(allowed_kinds=left, relation="independent"),
        right=OperandConstraint(allowed_kinds=right, relation=relation)
        if right
        else None,
        output_kind=output,
    )


def _registry() -> dict[str, OperatorSpec]:
    groups = [
        (("not",), [_signature("boolean", _BOOL)]),
        (("is_null", "is_not_null", "is_not_applicable"), [_signature("state", _ALL)]),
        (("and", "or"), [_signature("booleans", _BOOL, _BOOL)]),
        (("eq", "ne"), [_signature("same_type", _ALL, _ALL, "same_as_left")]),
        (
            ("gt", "gte", "lt", "lte"),
            [_signature("ordered_numeric", _NUMERIC, _NUMERIC)],
        ),
        (("in",), [_signature("member_of", _ALL, ["array"], "array_of_left")]),
        (
            ("contains",),
            [
                _signature("substring", ["string"], ["string"]),
                _signature("array_member", ["array"], _ALL),
            ],
        ),
    ]
    for op in ("add", "subtract", "multiply", "divide"):
        groups.append(
            (
                (op,),
                [
                    _signature(
                        f"{a}_{b}",
                        [a],
                        [b],
                        output=(
                            "integer"
                            if op != "divide" and a == b == "integer"
                            else "number"
                        ),
                    )
                    for a, b in product(_NUMERIC, repeat=2)
                ],
            )
        )
    return {
        op: OperatorSpec(
            operator_id=op,
            arity=1 if specs[0].right is None else 2,
            signatures=specs,
            accepts_unknown=True,
            accepts_null=True,
            accepts_not_applicable=True,
            deterministic=True,
        )
        for ops, specs in groups
        for op in ops
    }


# Compiled rules carry the version of this closed registry.
OPERATOR_REGISTRY_VERSION: Final[RegistryVersion] = "WP-A1/1.1"
_OPERATOR_REGISTRY: Final = MappingProxyType(_registry())


def operator_spec(operator_id: str) -> OperatorSpec:
    """Return a detached view of the locked signature and its JSON lists."""
    return _OPERATOR_REGISTRY[operator_id].model_copy(deep=True)
