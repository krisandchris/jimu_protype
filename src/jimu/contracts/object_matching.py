"""Versioned N06 object/rule score contracts. Indices address the issued rule array."""

from typing import Literal, Self, TypeAlias

from pydantic import Field, JsonValue, model_validator

from .base import (
    AssetVersionRef,
    FiniteScore,
    NonNegativeInt,
    TargetKind,
    require_unique,
)
from .canonical import digest
from .image_execution import member_union
from .observation_execution import RuleObservationEvidence
from .observation_visual import BBox, SoMMember
from .policy_hashing import policy_content_hash
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier
from .wp_a1_trace import FinalFactRecord, FinalToolOutcome
from .wp_a2_runtime import N06RankingPolicy

MatchVersion: TypeAlias = Literal["object-rule-match/v1"]
MATCH_VERSION: MatchVersion = "object-rule-match/v1"
ScoreWireArchiveCode: TypeAlias = Literal[
    "score_wire_archive_write_failed",
    "score_wire_archive_digest_mismatch",
]
MatchError: TypeAlias = (
    Literal[
        "response_invalid",
        "response_identity_mismatch",
        "unknown_object",
        "object_missing",
        "duplicate_object",
        "object_index_mismatch",
        "invalid_object",
        "missing_score",
        "duplicate_score",
        "unassigned_rule",
        "invalid_score",
        "input_unavailable",
        "dispatch_failed",
        "capacity_exceeded",
        "output_truncated",
    ]
    | ScoreWireArchiveCode
)


class ObjectMatchRule(Record):
    rule_index: NonNegativeInt
    rule_ref: AssetVersionRef
    category_id: Identifier
    candidate_definition: dict[str, JsonValue]


class MatchToolResult(Record):
    rule_set_index: list[NonNegativeInt] = Field(min_length=1)
    outcome: FinalToolOutcome
    facts: list[FinalFactRecord]

    @model_validator(mode="after")
    def check_run(self) -> Self:
        o = self.outcome
        if self.rule_set_index != sorted(set(self.rule_set_index)):
            raise ValueError("tool rule assignments must be ordered and unique")
        if self.facts and o.status != "succeeded":
            raise ValueError("failed tool execution cannot supply facts")
        for f in self.facts:
            if (
                f.entry_id,
                f.tool_run_id,
                f.execution_ref,
                f.fact_ref.tool_ref,
                f.fact_ref.image_execution_id,
                f.fact_ref.target_instance_id,
            ) != (
                o.entry_id,
                o.tool_run_id,
                o.n05_execution_id,
                o.tool_ref,
                o.image_execution_id,
                o.target_instance_id,
            ):
                raise ValueError("tool fact differs from its final run")
        return self


class ObjectMatchTask(Record):
    object_id: Identifier
    target_index: NonNegativeInt
    target_kind: TargetKind
    box: BBox
    visual_anchor: Identifier
    members: list[SoMMember]
    evidence: list[FinalFactRecord]
    tool_res: list[MatchToolResult]
    rule_set_index: list[NonNegativeInt] = Field(min_length=1)
    unavailable_rule_indices: list[NonNegativeInt]

    @model_validator(mode="after")
    def check_attribution(self) -> Self:
        x1, y1, x2, y2 = self.box
        if not (0 <= x1 < x2 and 0 <= y1 < y2):
            raise ValueError("invalid original image box")
        require_unique((m.target_instance_id for m in self.members), "group member")
        if (self.target_kind == "OBJECT_GROUP") != bool(self.members) or (
            self.members and member_union([m.bbox for m in self.members]) != self.box
        ):
            raise ValueError("object geometry differs from membership")
        indices = self.rule_set_index
        if indices != sorted(set(indices)) or self.unavailable_rule_indices != sorted(
            set(indices).intersection(self.unavailable_rule_indices)
        ):
            raise ValueError("invalid object rule assignments")
        require_unique((f.fact_id for f in self.evidence), "observation fact")
        for f in self.evidence:
            if (
                f.fact_ref.source != "observation"
                or f.fact_ref.target_instance_id != self.object_id
            ):
                raise ValueError("observation belongs to another object")
        require_unique((t.outcome.entry_id for t in self.tool_res), "final tool entry")
        if any(
            t.outcome.target_instance_id not in (None, self.object_id)
            or not set(t.rule_set_index) <= set(indices)
            for t in self.tool_res
        ):
            raise ValueError("tool result outside object assignments")
        if any(
            t.outcome.status in ("failed", "plan_error")
            and not set(t.rule_set_index) <= set(self.unavailable_rule_indices)
            for t in self.tool_res
        ):
            raise ValueError("failed tool execution requires undetermined rule inputs")
        return self


class ObjectMatchRequest(Record):
    stage: Literal["n06"] = "n06"
    protocol_version: MatchVersion
    image_execution_id: Identifier
    image_digest: Digest
    bundle_digest: Digest
    plan_digest: Digest
    category_catalog_digest: Digest
    rule_set_digest: Digest
    ranking_policy: N06RankingPolicy
    n04_final_attempt_id: Identifier
    n05_execution_id: Identifier
    rule_set: list[ObjectMatchRule] = Field(min_length=1)
    objects: list[ObjectMatchTask] = Field(min_length=1)

    @model_validator(mode="after")
    def check_catalog(self) -> Self:
        if policy_content_hash(self.ranking_policy) != self.ranking_policy.content_hash:
            raise ValueError("threshold differs from the locked policy body")
        ids = [r.category_id for r in self.rule_set]
        if ids != sorted(set(ids)) or self.rule_set_digest != digest(self.rule_set):
            raise ValueError("invalid rule catalog or digest")
        require_unique((r.rule_ref.asset_id for r in self.rule_set), "rule identity")
        indices = list(range(len(self.rule_set)))
        if [r.rule_index for r in self.rule_set] != indices or {
            i for t in self.objects for i in t.rule_set_index
        } != set(indices):
            raise ValueError("rule indices differ from the dispatched union")
        require_unique((o.object_id for o in self.objects), "object identity")
        order = [o.target_index for o in self.objects]
        if order != sorted(set(order)):
            raise ValueError("target indices must be ordered and unique")
        for obj in self.objects:
            if any(
                (f.fact_ref.image_execution_id, f.execution_ref)
                != (self.image_execution_id, self.n04_final_attempt_id)
                for f in obj.evidence
            ) or any(
                (t.outcome.image_execution_id, t.outcome.n05_execution_id)
                != (self.image_execution_id, self.n05_execution_id)
                for t in obj.tool_res
            ):
                raise ValueError("evidence from a different image or execution")
        return self


class ObjectRuleScore(Record):
    rule_index: NonNegativeInt
    score: FiniteScore


class ScopedObjectMatchRequest(ObjectMatchRequest):
    evidence_protocol: Literal["n06-coordinate-object-match/1"] = (
        "n06-coordinate-object-match/1"
    )
    rule_observations: list[RuleObservationEvidence]

    @model_validator(mode="after")
    def check_scoped_observations(self) -> Self:
        actual = [(r.target_instance_id, r.rule_ref) for r in self.rule_observations]
        expected = {
            (obj.object_id, self.rule_set[index].rule_ref)
            for obj in self.objects
            for index in obj.rule_set_index
        }
        if (
            set(actual) != expected
            or len(actual) != len(expected)
            or any(obj.evidence for obj in self.objects)
            or any(
                (row.fact.fact_ref.image_execution_id, row.fact.execution_ref)
                != (self.image_execution_id, self.n04_final_attempt_id)
                for evidence in self.rule_observations
                for row in evidence.observations
            )
        ):
            raise ValueError("scoped scoring requires exact candidate observations")
        return self

    def observation_ids(self, target: str, rule: AssetVersionRef) -> set[str]:
        return {
            item.fact.fact_id
            for row in self.rule_observations
            if row.target_instance_id == target and row.rule_ref == rule
            for item in row.observations
        }


class ScopedObjectRuleScore(ObjectRuleScore):
    observation_fact_ids: list[Identifier] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_references(self) -> Self:
        require_unique(self.observation_fact_ids, "cited observation")
        return self


class ObjectRuleCitations(Record):
    target_instance_id: Identifier
    rule_index: NonNegativeInt
    observation_fact_ids: list[Identifier]

    @model_validator(mode="after")
    def check_references(self) -> Self:
        require_unique(self.observation_fact_ids, "cited observation")
        return self


class ObjectScoreRow(Record):
    object_id: Identifier
    target_index: NonNegativeInt
    scores: list[ObjectRuleScore]

    @model_validator(mode="after")
    def check_pairs(self) -> Self:
        require_unique((s.rule_index for s in self.scores), "object rule score")
        return self


class ObjectScoreWire(Record):
    protocol_version: MatchVersion
    image_execution_id: Identifier
    request_digest: Digest
    objects: list[ObjectScoreRow]

    @model_validator(mode="after")
    def check_objects(self) -> Self:
        require_unique((row.object_id for row in self.objects), "object score row")
        require_unique((row.target_index for row in self.objects), "target index")
        return self


class ObjectScoreWireFailure(Record):
    protocol_version: MatchVersion
    image_execution_id: Identifier
    request_digest: Digest
    error: Literal["response_invalid", "response_identity_mismatch"]


class ResolvedObjectRuleScore(ObjectRuleScore):
    rule_ref: AssetVersionRef
    category_id: Identifier


class ObjectMatchResult(Record):
    object_id: Identifier
    target_index: NonNegativeInt
    rule_set_index: list[NonNegativeInt]
    status: Literal["evaluated", "undetermined", "not_dispatched"]
    raw_scores: list[ResolvedObjectRuleScore]
    matched_rules: list[ResolvedObjectRuleScore] | None
    error_codes: list[MatchError]

    @model_validator(mode="after")
    def check_coverage(self) -> Self:
        assigned = self.rule_set_index
        scored = [r.rule_index for r in self.raw_scores]
        if (
            assigned != sorted(set(assigned))
            or scored != sorted(set(scored))
            or not set(scored) <= set(assigned)
        ):
            raise ValueError("scores outside the assigned pairs")
        if self.error_codes != sorted(set(self.error_codes)):
            raise ValueError("unordered or duplicate matching errors")
        if self.status == "not_dispatched":
            if (
                assigned
                or self.raw_scores
                or self.matched_rules is not None
                or self.error_codes
            ):
                raise ValueError("unissued objects have no dispatch outcome")
        elif not assigned:
            raise ValueError("a dispatched object requires assigned rules")
        elif self.status == "undetermined":
            if not self.error_codes or self.matched_rules is not None:
                raise ValueError(
                    "undetermined objects require an issue and no match set"
                )
        elif self.error_codes or self.matched_rules is None or scored != assigned:
            raise ValueError("a match set requires exactly one score per assigned rule")
        else:
            matched_indices = {r.rule_index for r in self.matched_rules}
            if self.matched_rules != sorted(
                (r for r in self.raw_scores if r.rule_index in matched_indices),
                key=lambda r: (-r.score, r.category_id),
            ):
                raise ValueError("matches must be ordered unique issued scores")
        return self
