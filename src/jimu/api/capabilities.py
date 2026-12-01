"""Thin workbench routes for the persistent capability library."""

import os
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, JsonValue, ValidationError, field_validator

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.base import require_unique_keys
from jimu.contracts.canonical import digest
from jimu.contracts.observation_question import (
    ModelObservationQuestion,
    ObservationQuestionV1,
)
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.control_plane.assets import (
    GroundingTermError,
    GroundingTerms,
    QuestionDefinition,
    RuleDefinition,
    SubjectDefinition,
    single_answer_question_fields,
)
from jimu.control_plane.hashing import seal_declaration
from jimu.control_plane.impact_gate import SharedAsset

from .prompt_previews import (
    ObservationPreview,
    ObservationPreviewInput,
    observation_preview,
)
from .scenes import scene_engineering
from .workbench import Library

router = APIRouter(prefix="/api/v1/capabilities")


class CapabilityChange(StrictModel):
    expected: SharedAsset
    action: Literal["save", "derive", "advance"]
    fields: dict[str, JsonValue] | None = None
    version: str | None = None
    observation: ObservationQuestionV1 | None = None


class CreateObservationQuestion(StrictModel):
    question_id: Identifier
    version: Identifier
    name: str = Field(min_length=1)
    description: str = ""
    observation: ObservationQuestionV1

    @field_validator("question_id", "version", "name")
    @classmethod
    def visible_text(cls, value: str) -> str:
        if not value.strip() or value != value.strip():
            raise ValueError(
                "value must contain visible text without surrounding whitespace"
            )
        return value


class CapabilityKey(StrictModel):
    kind: Literal["subject", "question", "tool"]
    ref: AssetVersionRef


class HistoricalGrounding(StrictModel):
    subject_ref: AssetVersionRef
    profile_digest: Digest
    terms: GroundingTerms


@router.get("", operation_id="listCapabilities")
def catalog(library: Library) -> list[SharedAsset | RuleDefinition]:
    return library.capability_catalog()


@router.post("/observation-questions", operation_id="createObservationQuestion")
def create_observation_question(
    body: CreateObservationQuestion, library: Library
) -> QuestionDefinition:
    asset = seal_declaration(
        QuestionDefinition,
        {
            "question_id": body.question_id,
            "version": body.version,
            "name": body.name,
            "description": body.description,
            "lifecycle_status": "draft",
            **single_answer_question_fields(body.observation),
        },
    )
    library.import_json(asset.model_dump_json())
    return asset


@router.post("/observation-preview", operation_id="previewObservation")
def preview_observation(
    body: ObservationPreviewInput, library: Library
) -> ObservationPreview:
    question = library.get_asset("question", body.ref)
    assert isinstance(question, QuestionDefinition)
    if (
        body.draft_fields is not None
        or body.draft_prompt is not None
        or body.draft_definition is not None
        or body.draft_observation is not None
    ) and question.lifecycle_status != "draft":
        raise HTTPException(409, "observation_preview_requires_draft")
    legacy_draft = any(
        field is not None
        for field in (body.draft_fields, body.draft_prompt, body.draft_definition)
    )
    if (question.single_answer is not None and legacy_draft) or (
        question.single_answer is None and body.draft_observation is not None
    ):
        raise HTTPException(422, "observation_preview_protocol_mismatch")
    if body.draft_fields is not None:
        try:
            require_unique_keys(
                (field.field_key for field in body.draft_fields), "question field"
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return observation_preview(
        question,
        body.draft_fields,
        body.draft_prompt,
        body.draft_definition,
        body.draft_observation,
    )


@router.post("/new-observation-preview", operation_id="previewNewObservation")
def preview_new_observation(body: ObservationQuestionV1) -> ModelObservationQuestion:
    return body.model_definition()


@router.get("/subject-grounding", operation_id="readSubjectGrounding")
def subject_grounding(
    asset_id: Identifier, version: Identifier, content_hash: Digest, library: Library
) -> HistoricalGrounding | None:
    ref = AssetVersionRef(asset_id=asset_id, version=version, content_hash=content_hash)
    subject = library.get_asset("subject", ref)
    assert isinstance(subject, SubjectDefinition)
    if subject.grounding_terms is not None or not os.getenv("JIMU_SCENE_ENGINEERING"):
        return None
    engineering = scene_engineering()
    graph = engineering.graph_settings
    if engineering.compiler_version != "M3.1/2" or graph is None:
        return None
    for profile in graph.grounding_profiles:
        if profile.subject_ref != ref or "terms" not in profile.profile:
            continue
        body = profile.profile
        if "subject_ref" in body and body["subject_ref"] != ref.model_dump():
            raise HTTPException(503, "grounding_profile_revision_mismatch")
        try:
            return HistoricalGrounding.model_validate(
                {
                    "subject_ref": ref,
                    "terms": body["terms"],
                    "profile_digest": digest(profile),
                }
            )
        except ValidationError as exc:
            raise HTTPException(503, "invalid_grounding_profile_terms") from exc
    return None


@router.post("/change", operation_id="changeCapability")
def change(body: CapabilityChange, library: Library) -> SharedAsset:
    try:
        return library.work_on_capability(
            body.expected,
            body.action,
            fields=body.fields,
            version=body.version,
            observation=body.observation,
        )
    except ValidationError as exc:
        issues = []
        for error in exc.errors(include_input=False):
            if not error["loc"] or error["loc"][0] != "grounding_terms":
                continue
            cause = error.get("ctx", {}).get("error")
            issues.append(
                {
                    "type": cause.code
                    if isinstance(cause, GroundingTermError)
                    else error["type"],
                    "loc": ["body", "fields", *error["loc"]],
                    "msg": str(cause)
                    if isinstance(cause, GroundingTermError)
                    else error["msg"],
                }
            )
        if issues:
            raise HTTPException(422, detail=issues) from exc
        raise


@router.post("/delete", operation_id="deleteCapability")
def delete(body: CapabilityKey, library: Library) -> None:
    library.delete(body.kind, body.ref)
