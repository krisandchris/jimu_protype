"""Canonical JSON value representation used by version and snapshot invariants."""

import hashlib
import json
from collections.abc import Callable
from typing import TypeAlias

from pydantic import TypeAdapter

from .base import StrictModel
from .wp_a1_types import require_auditable_integer

Layout: TypeAlias = Callable[[StrictModel], tuple[frozenset[str], frozenset[str]]]
_INTEGER = TypeAdapter(int)


def canonical_bytes(value: object, layout: Layout | None = None) -> bytes:
    if isinstance(value, StrictModel):
        unordered, omitted = layout(value) if layout else (frozenset(), frozenset())
        parts = []
        for key in sorted(type(value).model_fields):
            if key in omitted:
                continue
            field = getattr(value, key)
            if key in unordered:
                encoded = (
                    b"["
                    + b",".join(sorted(canonical_bytes(v, layout) for v in field))
                    + b"]"
                )
            else:
                encoded = canonical_bytes(field, layout)
            parts.append(canonical_bytes(key) + b":" + encoded)
        return b"{" + b",".join(parts) + b"}"
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("canonical JSON requires string keys")
        return (
            b"{"
            + b",".join(
                canonical_bytes(k) + b":" + canonical_bytes(value[k], layout)
                for k in sorted(value)
            )
            + b"}"
        )
    if isinstance(value, list):
        return b"[" + b",".join(canonical_bytes(v, layout) for v in value) + b"]"
    if type(value) is int:
        return _INTEGER.dump_json(require_auditable_integer(value))
    if isinstance(value, float) and value == 0.0:
        value = 0.0
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")


def digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(value)).hexdigest()
