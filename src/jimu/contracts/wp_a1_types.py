"""WP-A1 §1. Canonical field schemas and the invariant of a typed JSON value."""

from __future__ import annotations

import math
from typing import Annotated, Final, Literal, Self, TypeAlias, TypeGuard

from pydantic import (
    Field,
    JsonValue,
    StrictFloat,
    StrictInt,
    field_validator,
    model_validator,
)

from .base import NonNegativeInt, StrictModel, require_unique_keys

CanonicalKind: TypeAlias = Literal[
    "boolean", "integer", "number", "string", "enum", "geometry", "array", "object"
]


# Pydantic 2.7 counts the minus sign in its 4300-character JSON limit.
AUDIT_INTEGER_DIGITS: Final = 4299
AUDIT_INTEGER_LIMIT: Final = 10**AUDIT_INTEGER_DIGITS


def require_auditable_integer(value: int) -> int:
    if abs(value) >= AUDIT_INTEGER_LIMIT:
        raise ValueError(
            f"integer exceeds the {AUDIT_INTEGER_DIGITS}-digit audit domain"
        )
    return value


def _bounds(low: int | float | None, high: int | float | None) -> None:
    for bound in (low, high):
        if type(bound) is int:
            require_auditable_integer(bound)
    if low is not None and high is not None and low > high:
        raise ValueError("lower bound exceeds upper bound")


class BooleanType(StrictModel):
    kind: Literal["boolean"]


class IntegerType(StrictModel):
    kind: Literal["integer"]
    minimum: StrictInt | None = None
    maximum: StrictInt | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        _bounds(self.minimum, self.maximum)
        return self


class NumberType(StrictModel):
    kind: Literal["number"]
    minimum: StrictFloat | None = None
    maximum: StrictFloat | None = None

    @field_validator("minimum", "maximum", mode="before")
    @classmethod
    def lossless_numeric_bound(cls, value: object) -> object:
        if type(value) is int:
            try:
                promoted = float(value)
            except OverflowError as exc:
                raise ValueError("number bound exceeds finite binary64") from exc
            if int(promoted) != value:
                raise ValueError("number bound requires a lossless integer promotion")
            return promoted
        return value

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        _bounds(self.minimum, self.maximum)
        return self


class StringType(StrictModel):
    kind: Literal["string"]
    min_length: NonNegativeInt | None = None
    max_length: NonNegativeInt | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        _bounds(self.min_length, self.max_length)
        return self


class EnumType(StrictModel):
    kind: Literal["enum"]
    values: list[str] = Field(min_length=1)

    @field_validator("values")
    @classmethod
    def validate_values(cls, values: list[str]) -> list[str]:
        require_unique_keys(values, "enum value")
        return values


class GeometryType(StrictModel):
    kind: Literal["geometry"]
    geometry_kind: Literal["point", "bbox", "polygon", "line"]
    coordinate_system: Literal[
        "image_pixel", "normalized_0_1", "normalized_0_1000", "world"
    ]


class CanonicalTypeDefinition(StrictModel):
    field_key: str
    value_type: CanonicalType
    required: bool


class ArrayType(StrictModel):
    kind: Literal["array"]
    items: CanonicalType
    min_items: NonNegativeInt | None = None
    max_items: NonNegativeInt | None = None

    @model_validator(mode="after")
    def validate_bounds(self) -> Self:
        _bounds(self.min_items, self.max_items)
        return self


class ObjectType(StrictModel):
    kind: Literal["object"]
    fields: list[CanonicalTypeDefinition]

    @field_validator("fields")
    @classmethod
    def validate_fields(
        cls, fields: list[CanonicalTypeDefinition]
    ) -> list[CanonicalTypeDefinition]:
        require_unique_keys((f.field_key for f in fields), "object field")
        return fields


CanonicalType: TypeAlias = Annotated[
    BooleanType
    | IntegerType
    | NumberType
    | StringType
    | EnumType
    | GeometryType
    | ArrayType
    | ObjectType,
    Field(discriminator="kind"),
]
ArrayType.model_rebuild()
ObjectType.model_rebuild()
CanonicalTypeDefinition.model_rebuild()


def _within(
    value: int | float, low: int | float | None, high: int | float | None
) -> bool:
    return (low is None or low <= value) and (high is None or value <= high)


def _geometry_matches(t: GeometryType, value: JsonValue) -> bool:
    low = 0 if t.coordinate_system.startswith("normalized_") else None
    high = {"normalized_0_1": 1, "normalized_0_1000": 1000}.get(t.coordinate_system)

    def coordinates(v: JsonValue, size: int) -> TypeGuard[list[int | float]]:
        return (
            isinstance(v, list)
            and len(v) == size
            and all(
                isinstance(n, (float, int))
                and not isinstance(n, bool)
                and (type(n) is int or math.isfinite(n))
                and _within(n, low, high)
                for n in v
            )
        )

    if t.geometry_kind == "point":
        return coordinates(value, 2)
    if t.geometry_kind == "bbox":
        if not coordinates(value, 4):
            return False
        x1, y1, x2, y2 = value
        return x1 < x2 and y1 < y2
    minimum = 3 if t.geometry_kind == "polygon" else 2
    return (
        isinstance(value, list)
        and len(value) >= minimum
        and all(coordinates(point, 2) for point in value)
    )


def matches_canonical_value(t: CanonicalType, value: JsonValue) -> bool:
    """Check a non-null JSON value against its field schema without coercion."""
    if isinstance(t, BooleanType):
        return type(value) is bool
    if isinstance(t, IntegerType):
        return type(value) is int and _within(value, t.minimum, t.maximum)
    if isinstance(t, NumberType):
        return (
            type(value) is float
            and math.isfinite(value)
            and _within(value, t.minimum, t.maximum)
        )
    if isinstance(t, StringType):
        return isinstance(value, str) and _within(
            len(value), t.min_length, t.max_length
        )
    if isinstance(t, EnumType):
        return isinstance(value, str) and value in t.values
    if isinstance(t, GeometryType):
        return _geometry_matches(t, value)
    if isinstance(t, ArrayType):
        return (
            isinstance(value, list)
            and _within(len(value), t.min_items, t.max_items)
            and all(matches_canonical_value(t.items, item) for item in value)
        )
    if not isinstance(value, dict):
        return False
    fields = {f.field_key: f for f in t.fields}
    return (
        value.keys() <= fields.keys()
        and all(f.field_key in value for f in t.fields if f.required)
        and all(
            matches_canonical_value(fields[k].value_type, v) for k, v in value.items()
        )
    )
