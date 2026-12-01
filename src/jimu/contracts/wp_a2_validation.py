"""N06 request locks and target-level validation outcome contracts."""

from typing import Annotated, Literal, Self

from pydantic import BeforeValidator, Field, model_validator

from .base import AssetVersionRef, NonNegativeInt, StrictModel, require_unique
from .evaluation import RuleTargetEvaluation
from .wp_a2_runtime import (
    BundleCategoryCatalog,
    EvidenceRef,
    N06RankingPolicy,
    NonViolationMappingPolicy,
    ObservationFactEvidenceRef,
    RuntimeTargetReferenceCatalog,
    TargetJEVJudgment,
)
from .wp_a2_wire import N06_ERROR_LEVELS, N06ErrorCode


class IndexedEvidence(StrictModel):
    evidence_index: NonNegativeInt
    evidence_ref: EvidenceRef


class N06RequestContext(StrictModel):
    """Inputs supplied by the caller for validation, never fields on the LLM wire."""

    bundle_digest: str
    category_catalog: BundleCategoryCatalog
    target_catalog: RuntimeTargetReferenceCatalog
    active_evaluations: list[RuleTargetEvaluation]
    evidence_catalog: list[IndexedEvidence]
    question_refs: list[AssetVersionRef]
    tool_refs: list[AssetVersionRef]
    ranking_policy: N06RankingPolicy
    non_violation_mapping_policy: NonViolationMappingPolicy

    @model_validator(mode="after")
    def validate_bindings(self) -> Self:
        rules = {e.category_id: e.rule_ref for e in self.category_catalog.entries}
        kinds = {
            e.target_instance_id: e.target_kind for e in self.target_catalog.entries
        }
        require_unique(
            ((e.target_instance_id, e.category_id) for e in self.active_evaluations),
            "active evaluation",
        )
        for e in self.active_evaluations:
            if (
                rules.get(e.category_id) != e.rule_ref
                or kinds.get(e.target_instance_id) != e.target_kind
            ):
                raise ValueError("active evaluation does not match the catalog locks")
        require_unique((r.asset_id for r in self.question_refs), "question lock")
        require_unique((r.asset_id for r in self.tool_refs), "tool lock")
        issued_global = {
            row.evidence_ref.question_ref
            for row in self.evidence_catalog
            if isinstance(row.evidence_ref, ObservationFactEvidenceRef)
            and row.evidence_ref.target_instance_id is None
        }
        if issued_global and not isinstance(self, ScopedN06RequestContext):
            raise ValueError("global observations require exact N06 rule grants")
        return self


class GlobalObservationGrant(StrictModel):
    question_ref: AssetVersionRef
    rule_refs: list[AssetVersionRef] = Field(min_length=1)


class ScopedN06RequestContext(N06RequestContext):
    global_observation_grants: list[GlobalObservationGrant] = Field(min_length=1)

    @model_validator(mode="after")
    def exact_global_grants(self) -> Self:
        issued = {
            row.evidence_ref.question_ref
            for row in self.evidence_catalog
            if isinstance(row.evidence_ref, ObservationFactEvidenceRef)
            and row.evidence_ref.target_instance_id is None
        }
        refs = [grant.question_ref for grant in self.global_observation_grants]
        require_unique(refs, "global observation grant")
        if issued != set(refs) or not issued <= set(self.question_refs):
            raise ValueError(
                "global observation grants differ from the issued evidence"
            )
        rules = {row.rule_ref for row in self.active_evaluations}
        for grant in self.global_observation_grants:
            require_unique(grant.rule_refs, "global observation rule")
            if not set(grant.rule_refs) <= rules:
                raise ValueError("global observation grant exceeds active rules")
        return self


def _parse_error_code(value: object) -> object:
    # Support an already-decoded JSON string in Pydantic's strict Python mode.
    return N06ErrorCode(value) if type(value) is str else value


class TargetValidationOutcome(StrictModel):
    target_ref_index: NonNegativeInt
    status: Literal["SUCCEEDED", "JEV_FAILED", "JEV_MISSING_TARGET"]
    jev_judgment: TargetJEVJudgment | None
    error_codes: list[Annotated[N06ErrorCode, BeforeValidator(_parse_error_code)]]

    @model_validator(mode="after")
    def validate_status(self) -> Self:
        if self.status == "SUCCEEDED":
            if self.jev_judgment is None or self.error_codes:
                raise ValueError("successful target requires a judgment and no errors")
            return self
        if self.jev_judgment is not None or not self.error_codes:
            raise ValueError("failed or missing target requires errors and no judgment")
        require_unique(self.error_codes, "N06 error code")
        if any("TARGET" not in N06_ERROR_LEVELS[code] for code in self.error_codes):
            raise ValueError("error code does not describe a target-level failure")
        if self.status == "JEV_MISSING_TARGET":
            if self.error_codes != [N06ErrorCode.N06_TARGET_MISSING]:
                raise ValueError("a missing target must carry only the missing code")
        elif N06ErrorCode.N06_TARGET_MISSING in self.error_codes:
            raise ValueError("a missing target must have status JEV_MISSING_TARGET")
        return self
