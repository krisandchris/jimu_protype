"""Image inputs, grounding identity, physical edge projection and stable diagnostics."""

import base64
import binascii
import hashlib
from typing import Annotated, Literal, Self, TypeAlias

from pydantic import Field, PositiveInt, field_validator, model_validator

from .base import (
    AssetVersionRef,
    FiniteScore,
    NonNegativeInt,
    TargetKind,
    require_unique,
)
from .canonical import canonical_bytes, digest
from .graph_engineering import DependencyRead, RuleSelectionSemantics
from .image_plan import BundleImagePlan, ImageTargetCatalog
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier
from .wp_a2_runtime import TargetReferenceEntry

Stage: TypeAlias = Literal[
    "bind",
    "preflight",
    "n01",
    "n02",
    "n03",
    "planner",
    "n04",
    "n05",
    "ast",
    "n06",
    "archive_ast",
    "comparator",
    "scene_hook",
    "delivery",
]
STAGES = (
    "bind",
    "preflight",
    "n01",
    "n02",
    "n03",
    "planner",
    "n04",
    "n05",
    "ast",
    "n06",
    "archive_ast",
    "comparator",
    "scene_hook",
    "delivery",
)


class ArchiveConflictDetail(Record):
    image_execution_id: Identifier
    target_instance_id: Identifier
    expected_digest: Digest
    stored_digest: Digest


class ExecutionIssue(Record):
    stage: Stage
    code: Identifier
    target_instance_id: Identifier | None = None
    entry_id: Identifier | None = None
    path: str = ""
    attempt_index: NonNegativeInt | None = None
    source_ref: Identifier
    severity: Literal["error", "warning"] = "error"
    details: list[str] | ArchiveConflictDetail = Field(default_factory=list)

    @model_validator(mode="after")
    def check_detail_kind(self) -> Self:
        if isinstance(self.details, ArchiveConflictDetail) and (
            self.code != "ARCHIVE_CONFLICT"
            or self.target_instance_id != self.details.target_instance_id
        ):
            raise ValueError("archive conflict details belong to another issue")
        return self

    @property
    def sort_key(self) -> tuple[int, str, str, str, str, int, str, str, bytes]:
        return (
            STAGES.index(self.stage),
            self.code,
            self.target_instance_id or "",
            self.entry_id or "",
            self.path,
            -1 if self.attempt_index is None else self.attempt_index,
            self.source_ref,
            digest(self),
            canonical_bytes(self),
        )


class ImageExecutionInput(Record):
    image_execution_id: Identifier
    image_ref: Identifier
    content_base64: str
    image_input_digest: Digest
    scene_ref: Identifier | None = None

    @model_validator(mode="after")
    def verify_image(self) -> Self:
        try:
            content = base64.b64decode(self.content_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("invalid base64 image") from exc
        if (
            not content
            or "sha256:" + hashlib.sha256(content).hexdigest()
            != self.image_input_digest
        ):
            raise ValueError("image input digest mismatch")
        return self


N02TaskMode: TypeAlias = Literal["subject", "rule_probability"]


class N01TaskContext(Record):
    n02_mode: N02TaskMode = "subject"

    def n01_attempt(self, image: str, deployment: str, request_digest: str) -> str:
        return "n01:" + digest(
            ["M3.2/N01-task/1", image, deployment, request_digest, self]
        )


class TaskImageExecutionInput(ImageExecutionInput):
    n01_context: N01TaskContext


class ImageQualityAssessment(Record):
    status: Literal["accepted", "degraded", "rejected"]
    width: PositiveInt
    height: PositiveInt
    usable_area_ratio: FiniteScore
    blur: float
    occlusion_ratio: FiniteScore
    reasons: list[Identifier]


class RuleMatch(Record):
    rule_ref: AssetVersionRef
    subject_refs: list[AssetVersionRef] = Field(min_length=1)

    @field_validator("subject_refs")
    @classmethod
    def subjects(cls, refs: list[AssetVersionRef]) -> list[AssetVersionRef]:
        require_unique(refs, "matched subject")
        return sorted(refs, key=lambda r: r.asset_id)


class MatchedRuleSet(Record):
    matches: list[RuleMatch]

    @field_validator("matches")
    @classmethod
    def match_order(cls, rows: list[RuleMatch]) -> list[RuleMatch]:
        require_unique((m.rule_ref for m in rows), "matched rule")
        return sorted(rows, key=lambda m: m.rule_ref.asset_id)


class N02SubjectScore(Record):
    subject_ref: AssetVersionRef
    question_id: Digest
    score: FiniteScore


class N02RuleScore(Record):
    rule_ref: AssetVersionRef
    applicable_subject_refs: list[AssetVersionRef] = Field(min_length=1)
    question_id: Digest
    score: FiniteScore


class N02SubjectSelection(MatchedRuleSet):
    protocol: Literal["stage1-n02-selection/3"]
    mode: Literal["subject"]
    request_ref: Digest
    response_ref: Digest
    detected_subjects: list[AssetVersionRef]

    @model_validator(mode="after")
    def check_subjects(self) -> Self:
        require_unique(self.detected_subjects, "detected N02 subject")
        if any(
            ref not in self.detected_subjects
            for match in self.matches
            for ref in match.subject_refs
        ):
            raise ValueError("N02 dispatched a subject absent from Router detections")
        return self


class N02JointSelection(MatchedRuleSet):
    mode: Literal["rule_probability"]
    protocol: Literal["stage1-n02-selection/3"]
    subject_threshold: FiniteScore
    rule_threshold: FiniteScore
    subject_calibration: Literal["uncalibrated"]
    rule_calibration: Literal["uncalibrated"]
    request_ref: Digest
    response_ref: Digest
    subject_scores: list[N02SubjectScore]
    rule_scores: list[N02RuleScore]
    detected_subjects: list[AssetVersionRef]
    rules_without_detected_subject: list[AssetVersionRef]

    @model_validator(mode="after")
    def verify_joint_selection(self) -> Self:
        require_unique(
            (row.subject_ref for row in self.subject_scores), "N02 subject score"
        )
        require_unique((row.rule_ref for row in self.rule_scores), "N02 rule score")
        detected = {
            row.subject_ref
            for row in self.subject_scores
            if row.score >= self.subject_threshold
        }
        if self.detected_subjects != sorted(detected, key=lambda ref: ref.asset_id):
            raise ValueError("N02 detection differs from the subject scores")
        if not self.rule_scores or {
            ref for row in self.rule_scores for ref in row.applicable_subject_refs
        } != {row.subject_ref for row in self.subject_scores}:
            raise ValueError("N02 subject scores do not cover the issued rules")
        for subject_score in self.subject_scores:
            if subject_score.question_id != digest(
                ["subject", subject_score.subject_ref]
            ):
                raise ValueError("invalid N02 subject question")
        matches = []
        unassigned = []
        for row in sorted(self.rule_scores, key=lambda row: row.rule_ref.asset_id):
            if row.question_id != digest(
                ["rule", row.rule_ref, row.applicable_subject_refs]
            ):
                raise ValueError("invalid N02 rule question")
            if row.score >= self.rule_threshold:
                applicable = [
                    ref for ref in row.applicable_subject_refs if ref in detected
                ]
                if applicable:
                    matches.append(
                        RuleMatch(rule_ref=row.rule_ref, subject_refs=applicable)
                    )
                else:
                    unassigned.append(row.rule_ref)
        if self.matches != matches or self.rules_without_detected_subject != unassigned:
            raise ValueError("N02 dispatch differs from the joint scores")
        return self


class N02TaskSubjectSelection(N02SubjectSelection):
    # The caller's scene catalog is materialized by the platform, never the Router.
    scene_rules: list[RuleSelectionSemantics]
    rules_without_detected_subject: list[AssetVersionRef]

    @model_validator(mode="after")
    def verify_scene_projection(self) -> Self:
        require_unique((r.rule_ref for r in self.scene_rules), "scene rule")
        expected = [
            RuleMatch(rule_ref=r.rule_ref, subject_refs=eligible)
            for r in self.scene_rules
            if (
                eligible := [
                    ref
                    for ref in r.applicable_subject_refs
                    if ref in self.detected_subjects
                ]
            )
        ]
        assigned = {match.rule_ref for match in expected}
        unavailable = sorted(
            (r.rule_ref for r in self.scene_rules if r.rule_ref not in assigned),
            key=lambda ref: ref.asset_id,
        )
        if (
            self.matches != MatchedRuleSet(matches=expected).matches
            or self.rules_without_detected_subject != unavailable
        ):
            raise ValueError(
                "subject dispatch differs from the complete scene rule catalog"
            )
        return self


class GroundingCandidateRow(Record):
    target_ref_index: NonNegativeInt | None = None
    target_instance_id: Identifier
    target_kind: TargetKind
    subject_ref: AssetVersionRef
    bbox: Annotated[list[int | float], Field(min_length=4, max_length=4)] | None
    member_target_ids: list[Identifier]
    visual_anchor: Identifier
    source_ref: Identifier

    @model_validator(mode="after")
    def check_geometry(self) -> Self:
        if self.bbox is not None:
            x1, y1, x2, y2 = self.bbox
            if not (0 <= x1 < x2 and 0 <= y1 < y2):
                raise ValueError("invalid original-image bbox")
        if self.target_kind == "OBJECT" and (
            self.bbox is None or self.member_target_ids
        ):
            raise ValueError("object needs a bbox and no members")
        if self.target_kind == "OBJECT_GROUP" and not self.member_target_ids:
            raise ValueError("group needs object members")
        require_unique(self.member_target_ids, "group member")
        return self

    @field_validator("member_target_ids")
    @classmethod
    def member_order(cls, ids: list[str]) -> list[str]:
        return sorted(ids)


class GroundingCandidates(Record):
    image_execution_id: Identifier
    rows: list[GroundingCandidateRow]


class GroundingRow(GroundingCandidateRow):
    target_ref_index: NonNegativeInt = Field(...)


def member_union(boxes: list[list[int | float]]) -> list[int | float]:
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


class GroundingResult(Record):
    image_execution_id: Identifier
    rows: list[GroundingRow]

    @field_validator("rows")
    @classmethod
    def verify_targets(cls, rows: list[GroundingRow]) -> list[GroundingRow]:
        require_unique((r.target_instance_id for r in rows), "grounding target")
        require_unique((r.target_ref_index for r in rows), "grounding index")
        require_unique((r.visual_anchor for r in rows), "visual anchor")
        objects = {r.target_instance_id for r in rows if r.target_kind == "OBJECT"}
        if any(set(r.member_target_ids) - objects for r in rows):
            raise ValueError("dangling grounding group member")
        boxes = {
            r.target_instance_id: r.bbox
            for r in rows
            if r.target_kind == "OBJECT" and r.bbox is not None
        }
        if any(
            r.member_target_ids
            and r.bbox is not None
            and r.bbox != member_union([boxes[k] for k in r.member_target_ids])
            for r in rows
        ):
            raise ValueError("group bbox differs from member union")
        return sorted(rows, key=lambda r: r.target_ref_index)

    @property
    def catalog_digest(self) -> str:
        return digest(["M3.1/grounding/1", self.image_execution_id, self.rows])


class CatalogIndexMapping(Record):
    target_instance_id: Identifier
    grounding_index: NonNegativeInt
    n06_index: NonNegativeInt | None


class PhysicalDependencyEdge(Record):
    predecessor_entry_id: Identifier
    successor_entry_id: Identifier
    kind: Literal["data", "order_only"]
    reads: list[DependencyRead]

    @model_validator(mode="after")
    def validate_kind(self) -> Self:
        if (self.kind == "data") != bool(self.reads):
            raise ValueError("data edges require reads and order edges have none")
        return self


class GraphImagePlan(Record):
    deployment_digest: Digest
    image_input_digest: Digest
    base: BundleImagePlan
    grounding_catalog: GroundingResult
    n06_request_catalog: ImageTargetCatalog
    index_mapping: list[CatalogIndexMapping]
    mapping_digest: Digest
    edges: list[PhysicalDependencyEdge]
    edge_digest: Digest
    plan_digest: Digest

    @model_validator(mode="after")
    def verify_seals(self) -> Self:
        g = self.grounding_catalog
        image = g.image_execution_id
        cat = self.base.target_catalog
        issued = self.n06_request_catalog

        def identity(t: TargetReferenceEntry | GroundingRow) -> tuple[int, str, str]:
            return t.target_ref_index, t.target_instance_id, t.target_kind

        if (
            cat.image_execution_id != image
            or cat.catalog_digest != g.catalog_digest
            or ([identity(r) for r in cat.entries] != [identity(r) for r in g.rows])
        ):
            raise ValueError("grounding catalog mismatch")
        subjects = {r.target_instance_id: r.subject_ref for r in g.rows}
        active = {e.target_instance_id for e in self.base.active_evaluations}
        if any(
            subjects.get(e.target_instance_id) != e.applicable_subject_ref
            for e in self.base.active_evaluations
        ):
            raise ValueError("evaluation subject differs from original grounding")
        selected = [r for r in cat.entries if r.target_instance_id in active]
        if (
            issued.entries != selected
            or issued.image_execution_id != image
            or issued.catalog_digest != digest(["M3.1/n06-targets/1", image, selected])
        ):
            raise ValueError("N06 request catalog mismatch")
        expected = [
            (
                r.target_instance_id,
                r.target_ref_index,
                r.target_ref_index if r.target_instance_id in active else None,
            )
            for r in cat.entries
        ]
        if [
            (m.target_instance_id, m.grounding_index, m.n06_index)
            for m in self.index_mapping
        ] != expected or self.mapping_digest != digest(
            ["M3.1/catalog-map/1", image, self.index_mapping]
        ):
            raise ValueError("catalog mapping mismatch")
        edges = [(e.successor_entry_id, e.predecessor_entry_id) for e in self.edges]
        if edges != sorted(
            (e.entry_id, p)
            for e in self.base.tool_plan.entries
            for p in e.dependency_entry_ids
        ):
            raise ValueError("physical edge coverage mismatch")
        if self.edge_digest != digest(["M3.1/physical-edges/1", self.edges]) or (
            self.plan_digest
            != digest(
                [
                    "M3.1/image-plan/1",
                    image,
                    self.deployment_digest,
                    self.base.bundle_digest,
                    self.image_input_digest,
                    self.base.target_planning_snapshot_hash,
                    g.catalog_digest,
                    issued.catalog_digest,
                    self.mapping_digest,
                    self.edge_digest,
                ]
            )
        ):
            raise ValueError("graph plan digest mismatch")
        return self
