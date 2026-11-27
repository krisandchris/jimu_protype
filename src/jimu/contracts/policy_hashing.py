"""Semantic revision of a WP-A2 policy in authoring and compiled snapshots."""

from .canonical import digest
from .wp_a2_runtime import N06RankingPolicy, NonViolationMappingPolicy


def policy_semantic_payload(
    policy: N06RankingPolicy | NonViolationMappingPolicy,
) -> dict[str, object]:
    if isinstance(policy, N06RankingPolicy):
        kind, fields = "ranking_policy", N06RankingPolicy.model_fields
    else:
        kind, fields = "mapping_policy", NonViolationMappingPolicy.model_fields
    # Select the frozen policy fields even when the caller is an authoring subclass.
    semantic = fields.keys() - {"content_hash", "policy_description"}
    return {"asset_type": kind, **policy.model_dump(include=semantic)}


def policy_content_hash(policy: N06RankingPolicy | NonViolationMappingPolicy) -> str:
    return digest(policy_semantic_payload(policy))
