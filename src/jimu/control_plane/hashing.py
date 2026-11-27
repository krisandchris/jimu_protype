"""Canonical semantic bytes and D03 §5.1 revision locks."""

import hashlib
import json
from collections.abc import Mapping
from typing import TypeVar

from pydantic import JsonValue, TypeAdapter

from jimu.contracts import AssetVersionRef, EnumType, ObjectType, StrictModel
from jimu.contracts.wp_a1_types import require_auditable_integer

from ._values import DeclarationModel, VersionedDeclaration, declaration_input

_OMIT = frozenset(
    {
        "content_hash",
        "lifecycle_status",
        "metadata",
        "name",
        "description",
        "policy_description",
    }
)
_INTEGER = TypeAdapter(int)
_Declaration = TypeVar("_Declaration", bound=VersionedDeclaration)


def _encode(value: object) -> bytes:
    if isinstance(value, StrictModel):
        unordered = frozenset[str]()
        if isinstance(value, DeclarationModel):
            unordered = value.unordered_fields
        elif isinstance(value, EnumType):
            unordered = frozenset({"values"})
        elif isinstance(value, ObjectType):
            unordered = frozenset({"fields"})
        parts = []
        for key in sorted(type(value).model_fields):
            if isinstance(value, VersionedDeclaration) and key in _OMIT:
                continue
            field = getattr(value, key)
            if key in unordered:
                encoded = b"[" + b",".join(sorted(_encode(v) for v in field)) + b"]"
            else:
                encoded = _encode(field)
            parts.append(_encode(key) + b":" + encoded)
        return b"{" + b",".join(parts) + b"}"
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("canonical JSON requires string keys")
        return (
            b"{"
            + b",".join(_encode(k) + b":" + _encode(value[k]) for k in sorted(value))
            + b"}"
        )
    if isinstance(value, list):
        return b"[" + b",".join(_encode(v) for v in value) + b"]"
    if type(value) is int:
        return _INTEGER.dump_json(require_auditable_integer(value))
    if isinstance(value, float) and value == 0.0:
        value = 0.0
    return json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")


def canonical_json(value: StrictModel | JsonValue) -> bytes:
    """Canonical semantic UTF-8 JSON for a declaration, field schema or template."""
    return _encode(value)


def compute_content_hash(asset: VersionedDeclaration) -> str:
    verified = type(asset).model_validate(declaration_input(asset))
    return "sha256:" + hashlib.sha256(canonical_json(verified)).hexdigest()


def asset_version_ref(asset: VersionedDeclaration) -> AssetVersionRef:
    """Issue a reference only when the stored revision matches its body."""
    actual = compute_content_hash(asset)
    if actual != asset.content_hash:
        raise ValueError(f"content hash mismatch for {asset.asset_id}@{asset.version}")
    return AssetVersionRef(
        asset_id=asset.asset_id, version=asset.version, content_hash=actual
    )


def verify_asset_ref(asset: VersionedDeclaration, ref: AssetVersionRef) -> bool:
    try:
        return asset_version_ref(asset) == ref
    except ValueError:
        return False


def seal_declaration(
    model: type[_Declaration], payload: Mapping[str, object]
) -> _Declaration:
    """Build a new revision, or verify a supplied digest without replacing it."""
    body = dict(payload)
    # The self-digest is required on the wire and excluded from semantic bytes.
    if "content_hash" not in body:
        body["content_hash"] = "sha256:" + "0" * 64
        body.setdefault("lifecycle_status", "published")
    asset = model.model_validate(declaration_input(body))
    actual = compute_content_hash(asset)
    if "content_hash" in payload and asset.content_hash != actual:
        raise ValueError(f"content hash mismatch for {asset.asset_id}@{asset.version}")
    return asset.model_copy(update={"content_hash": actual})
