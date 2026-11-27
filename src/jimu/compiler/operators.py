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
from jimu.contracts.wp_a1_types import (
    ArrayType,
    CanonicalKind,
    CanonicalType,
    EnumType,
    GeometryType,
    ObjectType,
)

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
    """Inspect frozen metadata. Use match_operator_signature to check operands."""
    return _OPERATOR_REGISTRY[operator_id].model_copy(deep=True)


def same_canonical_type(a: CanonicalType, b: CanonicalType) -> bool:
    if isinstance(a, EnumType) and isinstance(b, EnumType):
        return set(a.values) == set(b.values)
    if isinstance(a, GeometryType):
        return a == b
    if isinstance(a, ArrayType) and isinstance(b, ArrayType):
        return same_canonical_type(a.items, b.items)
    if isinstance(a, ObjectType) and isinstance(b, ObjectType):
        right = {f.field_key: f for f in b.fields}
        return len(a.fields) == len(right) and all(
            (other := right.get(f.field_key)) is not None
            and f.required == other.required
            and same_canonical_type(f.value_type, other.value_type)
            for f in a.fields
        )
    return a.kind == b.kind


def match_operator_signature(
    operator_id: str,
    left: CanonicalType,
    right: CanonicalType | None = None,
    *,
    nullable: bool = False,
    fact_operand: bool = False,
) -> OperatorSignature | None:
    """Resolve the frozen signatures with their canonical type and state refinements."""
    spec = _OPERATOR_REGISTRY.get(operator_id)
    if spec is None or (right is None) != (spec.arity == 1):
        return None
    if operator_id in ("is_null", "is_not_null") and not nullable:
        return None
    if operator_id == "is_not_applicable" and not fact_operand:
        return None
    for sig in spec.signatures:
        if left.kind not in sig.left.allowed_kinds:
            continue
        rhs = sig.right
        if rhs is not None and right is not None:
            if right.kind not in rhs.allowed_kinds:
                continue
            if rhs.relation == "same_as_left" and not same_canonical_type(left, right):
                continue
            if rhs.relation == "array_of_left" and not (
                isinstance(right, ArrayType) and same_canonical_type(left, right.items)
            ):
                continue
            # §7.2's reverse membership relation is part of this registered signature.
            if sig.signature_id == "array_member" and not (
                isinstance(left, ArrayType) and same_canonical_type(left.items, right)
            ):
                continue
        return sig.model_copy(deep=True)
    return None
