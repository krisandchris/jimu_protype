"""WP-A2's versioned policy fields with declaration lifecycle and identity."""

from typing import Literal

from jimu.contracts import N06RankingPolicy, NonViolationMappingPolicy

from ._values import VersionedDeclaration


class RankingPolicyAsset(VersionedDeclaration, N06RankingPolicy):
    id_field = "policy_id"
    asset_type: Literal["ranking_policy"] = "ranking_policy"


class MappingPolicyAsset(VersionedDeclaration, NonViolationMappingPolicy):
    id_field = "policy_id"
    asset_type: Literal["mapping_policy"] = "mapping_policy"
