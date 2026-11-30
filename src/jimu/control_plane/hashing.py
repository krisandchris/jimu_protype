"""Canonical semantic bytes and D03 §5.1 revision locks."""

import hashlib
from collections.abc import Mapping
from typing import TypeVar

from pydantic import JsonValue

from jimu.contracts import (
    AssetVersionRef,
    EnumType,
    N06RankingPolicy,
    NonViolationMappingPolicy,
    ObjectType,
    StrictModel,
    policy_content_hash,
    policy_semantic_payload,
)
from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.source_revisions import (
    RuleRevisionBody,
    ToolRevisionBody,
    source_revision_bytes,
    source_revision_hash,
)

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
_Declaration = TypeVar("_Declaration", bound=VersionedDeclaration)


def _legacy_omissions(value: StrictModel) -> frozenset[str]:
    # Legacy Subject declarations had no terms key in either signed or stored bytes.
    if (
        isinstance(value, VersionedDeclaration)
        and value.asset_type == "subject"
        and getattr(value, "grounding_terms", None) is None
    ):
        return frozenset({"grounding_terms"})
    return frozenset()


def _layout(value: StrictModel) -> tuple[frozenset[str], frozenset[str]]:
    unordered = frozenset[str]()
    if isinstance(value, DeclarationModel):
        unordered = value.unordered_fields
    elif isinstance(value, EnumType):
        unordered = frozenset({"values"})
    elif isinstance(value, ObjectType):
        unordered = frozenset({"fields"})
    omit = _legacy_omissions(value)
    return unordered, omit | _OMIT if isinstance(value, VersionedDeclaration) else omit


def _revision_body(
    asset: VersionedDeclaration,
) -> RuleRevisionBody | ToolRevisionBody | None:
    if asset.asset_type == "rule":
        return RuleRevisionBody.model_validate(
            asset.model_dump(include=set(RuleRevisionBody.model_fields))
        )
    if asset.asset_type == "tool":
        return ToolRevisionBody.model_validate(
            asset.model_dump(include=set(ToolRevisionBody.model_fields))
        )
    return None


def canonical_json(value: StrictModel | JsonValue) -> bytes:
    """Canonical semantic UTF-8 JSON for a declaration, field schema or template."""
    if isinstance(value, (N06RankingPolicy, NonViolationMappingPolicy)):
        return canonical_bytes(policy_semantic_payload(value))
    if (
        isinstance(value, VersionedDeclaration)
        and (body := _revision_body(value)) is not None
    ):
        return source_revision_bytes(body)
    return canonical_bytes(value, _layout)


def _declaration_wire(value: StrictModel) -> bytes:
    """Canonical transport bytes including the digest, lifecycle and metadata."""

    def layout(model: StrictModel) -> tuple[frozenset[str], frozenset[str]]:
        unordered, _ = _layout(model)
        return unordered, _legacy_omissions(model)

    return canonical_bytes(value, layout)


def compute_content_hash(asset: VersionedDeclaration) -> str:
    verified = type(asset).model_validate(declaration_input(asset))
    if isinstance(verified, (N06RankingPolicy, NonViolationMappingPolicy)):
        return policy_content_hash(verified)
    if (body := _revision_body(verified)) is not None:
        return source_revision_hash(body)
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
