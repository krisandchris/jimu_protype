"""Base types shared by the frozen JIMU contracts."""

from collections import Counter
from collections.abc import Hashable, Iterable, Mapping
from typing import Annotated, Literal, TypeAlias, TypeVar

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
)


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        allow_inf_nan=False,
    )


NonNegativeInt: TypeAlias = Annotated[StrictInt, Field(ge=0)]
TargetKind: TypeAlias = Literal["OBJECT", "OBJECT_GROUP"]


def require_unique(values: Iterable[Hashable], field: str) -> None:
    seen: set[Hashable] = set()
    for value in values:
        if value in seen:
            raise ValueError(f"duplicate {field}: {value}")
        seen.add(value)


def require_unique_keys(keys: Iterable[str], field: str) -> None:
    """Report each duplicate in an unordered field at its own logical key."""
    duplicates = sorted(key for key, count in Counter(keys).items() if count > 1)
    if duplicates:
        raise ValidationError.from_exception_data(
            field,
            [
                {
                    "type": "value_error",
                    "loc": (key,),
                    "input": key,
                    "ctx": {"error": ValueError(f"duplicate {field}: {key}")},
                }
                for key in duplicates
            ],
        )


def _require_json_number(value: object) -> object:
    # StrictFloat also accepts Python objects with a __float__ method.
    if type(value) not in (float, int):
        raise ValueError("score must be a JSON number")
    return value


FiniteScore: TypeAlias = Annotated[
    Annotated[StrictFloat, Field(ge=0.0, le=1.0, allow_inf_nan=False)]
    | Annotated[StrictInt, Field(ge=0, le=1)],
    BeforeValidator(_require_json_number),
]


class AssetVersionRef(StrictModel):
    """A reference to one specific revision of an asset (WP-A1 §2.1)."""

    asset_id: StrictStr = Field(min_length=1)
    version: StrictStr = Field(min_length=1)
    content_hash: StrictStr = Field(min_length=1)


_Model = TypeVar("_Model", bound=BaseModel)


def field_data(value: object) -> object:
    """Detach untrusted containers and models, including model_copy extra fields."""

    def visit(item: object, parents: set[int]) -> object:
        if isinstance(item, BaseModel):
            item = vars(item) | item.model_extra if item.model_extra else vars(item)
        if not isinstance(item, (Mapping, list)):
            return item
        key = id(item)
        if key in parents or len(parents) >= 240:
            raise ValueError("cyclic or excessively deep model input")
        parents.add(key)
        try:
            if isinstance(item, Mapping):
                return {k: visit(v, parents) for k, v in item.items()}
            return [visit(v, parents) for v in item]
        finally:
            parents.remove(key)

    return visit(value, set())


def revalidate(model: type[_Model], value: object) -> _Model:
    return model.model_validate(field_data(value))
