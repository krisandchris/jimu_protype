"""Read-only N04 input previews scoped to one exact question or an unsaved draft."""

from asyncio import to_thread
from datetime import UTC, datetime, timedelta
from json import loads
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import JsonValue

from jimu.contracts import (
    AssetVersionRef,
    CompiledQuestionEntry,
    CompiledQuestionField,
    StrictModel,
)
from jimu.contracts.canonical import digest
from jimu.contracts.graph_engineering import GraphEngineeringManifest
from jimu.contracts.observation_archive_view import ObservationArchive
from jimu.contracts.observation_question import ObservationQuestionV1
from jimu.contracts.observation_shards import (
    CompactObservationInput,
    ObservationOwner,
    ObservationQuestionOwner,
    ObservationShardPlan,
)
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.control_plane.assets import QuestionDefinition
from jimu.control_plane.publication_v1 import _field
from jimu.runtime.observation_shards import quantize

from .capabilities import preview_observation
from .feedback import (
    IndexedExecution,
    ObservationArchiveRequest,
    _load_index,
    _scope,
    read_runtime_observation,
)
from .host_cli import HostCommandError, read_install, read_registered_bundle
from .observation_simulation import preview_historical_question, preview_inputs
from .operations import PointScope, _configured, _point_records, list_operations
from .prompt_previews import ObservationPreviewInput
from .scenes import SceneCompiledIdentity, SceneIdentity, list_scene_bundles
from .workbench import Library

router = APIRouter(prefix="/api/v1/capabilities/n04")


class SceneChoice(SceneCompiledIdentity):
    pass


@router.post("/scenes", operation_id="listQuestionObservationScenes")
def question_scenes(body: SceneIdentity, library: Library) -> list[SceneChoice]:
    library.get_asset("question", body.ref)
    return [
        SceneChoice(
            release_ref=release.asset_ref,
            bundle_digest=bundle.bundle_hash,
        )
        for release, _ in library.scene_releases()
        if body.ref in release.question_refs
        for bundle in list_scene_bundles(library, release.asset_ref)
        if any(
            q.question_ref == body.ref for q in bundle.n04_plan.question_catalog.entries
        )
    ]


class SingleQuestionInput(StrictModel):
    ref: AssetVersionRef | None = None
    observation: ObservationQuestionV1 | None = None


class SingleQuestionPreview(StrictModel):
    source: Literal["unsaved_draft", "saved_question", "legacy_protocol"]
    request: dict[str, JsonValue] | None = None


LegacyVersion = Literal["1", "2"]


class HistoricalDraftInput(ObservationPreviewInput):
    wire_version: LegacyVersion | None = None


class HistoricalDraftPreview(StrictModel):
    wire_version: LegacyVersion
    compiled_versions: list[LegacyVersion]
    request: dict[str, JsonValue]


@router.post("/historical-draft", operation_id="previewHistoricalDraftInput")
def historical_draft(
    body: HistoricalDraftInput,
    library: Library,
) -> HistoricalDraftPreview:
    preview = preview_observation(body, library)
    contract = preview.contract
    if (
        preview.working_copy is None
        or contract.single_answer is not None
        or body.draft_observation is not None
    ):
        raise HTTPException(422, "legacy_observation_working_copy_required")

    versions: set[LegacyVersion] = set()
    for release, _ in library.scene_releases():
        if body.ref not in release.question_refs:
            continue
        for bundle in list_scene_bundles(library, release.asset_ref):
            if not any(
                q.question_ref == body.ref
                for q in bundle.n04_plan.question_catalog.entries
            ):
                continue
            manifest = bundle.engineering_manifest
            if not isinstance(manifest, GraphEngineeringManifest):
                continue
            for binding in manifest.graph.bindings:
                ref = binding.renderer_ref
                if (
                    binding.stage == "n04"
                    and ref
                    and ref.asset_id == "n04-vllm-double-png"
                    and ref.version in ("1", "2")
                ):
                    versions.add("1" if ref.version == "1" else "2")
    version = body.wire_version or ("1" if versions == {"1"} else "2")
    if versions and version not in versions:
        raise HTTPException(422, "historical_renderer_not_in_compiled_scope")
    if version == "2" and preview.snippet.diagnostics:
        raise HTTPException(422, "invalid_historical_v2_guidance")
    working = preview.working_copy
    definition = (
        contract.observation_definition
        if working.observation_definition is None
        else working.observation_definition
    )
    prompt = (
        contract.structured_prompt
        if working.structured_prompt is None
        else working.structured_prompt
    )
    fields = (
        contract.output_fields
        if working.output_fields is None
        else working.output_fields
    )
    question = CompiledQuestionEntry(
        question_index=0,
        question_ref=body.ref,
        observation_definition=definition,
        prompt_template=prompt,
        query_digest=digest([definition, prompt]),
        output_fields=[
            CompiledQuestionField.model_validate(_field(field).model_dump())
            for field in sorted(fields, key=lambda field: field.field_key)
        ],
        target_kinds=[],
    )
    return HistoricalDraftPreview(
        wire_version=version,
        compiled_versions=sorted(versions),
        request=preview_historical_question(
            question.model_dump_json().encode(), version
        ),
    )


@router.post("/single", operation_id="previewSingleQuestionInput")
def single_question(
    body: SingleQuestionInput, library: Library
) -> SingleQuestionPreview:
    observation: ObservationQuestionV1 | None
    if body.ref is not None:
        question = library.get_asset("question", body.ref)
        assert isinstance(question, QuestionDefinition)
        if body.observation is not None and question.lifecycle_status != "draft":
            raise HTTPException(409, "observation_preview_requires_draft")
        if question.single_answer is None:
            if body.observation is not None:
                raise HTTPException(422, "observation_preview_protocol_mismatch")
            return SingleQuestionPreview(source="legacy_protocol")
        observation = body.observation or question.single_answer
    else:
        observation = body.observation
    if observation is None:
        raise HTTPException(422, "observation_definition_required")

    # This identity is private to the synthetic one-question plan.
    ref = AssetVersionRef(
        asset_id="simulation", version="1", content_hash=digest(observation)
    )
    key = "Q000000"
    catalog = {
        key: ObservationQuestionOwner(
            ref=ref, definition=observation, field_key="answer"
        )
    }
    plan = ObservationShardPlan(
        ordinal=0,
        owners=[
            ObservationOwner(
                i=1,
                target_instance_id="assumed-object",
                target_kind="OBJECT",
                box=quantize([100, 100, 500, 700], 1000, 800),
                q=(key,),
            ),
        ],
    )
    logical = CompactObservationInput(
        plan_digest=digest(plan),
        catalog_digest=digest(catalog),
        catalog=catalog,
        shard=plan,
    )
    return SingleQuestionPreview(
        source="unsaved_draft" if body.observation is not None else "saved_question",
        request=preview_inputs([logical])[0],
    )


class QuestionArchiveScope(PointScope):
    question_ref: AssetVersionRef
    binding_attempt: Digest


class QuestionArchiveRead(QuestionArchiveScope):
    execution_id: Identifier
    attempt: Digest | None = None


class QuestionFrames(StrictModel):
    status: Literal["available", "source_missing"]
    frames: list[IndexedExecution]


class QuestionArchive(StrictModel):
    archive: ObservationArchive
    short_key: str | None
    question_index: int
    legacy_target_indices: list[int] | None = None


class QuestionArchiveSource(QuestionArchiveScope):
    release_ref: AssetVersionRef
    bundle_digest: Digest


class QuestionArchiveSources(StrictModel):
    configured: bool
    sources: list[QuestionArchiveSource]


@router.post("/archive-sources", operation_id="listQuestionArchiveSources")
def question_archive_sources(
    body: SceneIdentity, library: Library
) -> QuestionArchiveSources:
    library.get_asset("question", body.ref)
    releases = {
        release.asset_ref
        for release, _ in library.scene_releases()
        if body.ref in release.question_refs
    }
    catalog = list_operations()
    ledger = _configured("JIMU_DEPLOYMENT_DB")
    if ledger is None or not catalog.feedback_index_configured:
        return QuestionArchiveSources(configured=False, sources=[])
    sources: dict[tuple[str, str, str], QuestionArchiveSource] = {}
    checked: set[str] = set()
    for row in catalog.attempts:
        build, binding = row.trace.build, row.trace.binding
        if (
            build.release_ref not in releases
            or binding.deployment_digest is None
            or binding.deployment_digest in checked
            or not build.bundle_digest
        ):
            continue
        matching = [
            point
            for point in catalog.points
            if point.deployment_digest == binding.deployment_digest
        ]
        if not matching:
            continue
        try:
            bundle = read_registered_bundle(ledger, build.build_digest)
        except (HostCommandError, OSError, ValueError) as exc:
            raise HTTPException(503, "question_deployment_unavailable") from exc
        if bundle.bundle_hash != build.bundle_digest:
            raise HTTPException(503, "question_deployment_bundle_mismatch")
        checked.add(binding.deployment_digest)
        if not any(
            q.question_ref == body.ref for q in bundle.n04_plan.question_catalog.entries
        ):
            continue
        for point in matching:
            sources[_scope(point)] = QuestionArchiveSource(
                question_ref=body.ref,
                binding_attempt=binding.attempt_digest,
                release_ref=build.release_ref,
                bundle_digest=build.bundle_digest,
                deployment_digest=point.deployment_digest,
                project=point.project,
                point=point.point,
            )
    return QuestionArchiveSources(
        configured=True, sources=[sources[key] for key in sorted(sources)]
    )


def _question_index(body: QuestionArchiveScope) -> int:
    ledger = _configured("JIMU_DEPLOYMENT_DB")
    if ledger is None or not ledger.is_file():
        raise HTTPException(503, "deployment_registry_unavailable")
    try:
        trace = read_install(ledger, body.binding_attempt)
        if trace.binding.deployment_digest != body.deployment_digest:
            raise HTTPException(404, "question_deployment_not_found")
        bundle = read_registered_bundle(ledger, trace.build.build_digest)
    except (HostCommandError, OSError, ValueError) as exc:
        raise HTTPException(503, "question_deployment_unavailable") from exc
    if bundle.bundle_hash != trace.build.bundle_digest:
        raise HTTPException(503, "question_deployment_bundle_mismatch")
    if not any(
        _scope(point) == _scope(body)
        for point in _point_records(_configured("JIMU_OPERATIONS_DB"))
    ):
        raise HTTPException(404, "question_point_not_found")
    for row in bundle.n04_plan.question_catalog.entries:
        if row.question_ref == body.question_ref:
            return row.question_index
    raise HTTPException(404, "question_not_in_deployment")


@router.post("/frames", operation_id="listQuestionObservationFrames")
def question_frames(body: QuestionArchiveScope) -> QuestionFrames:
    _question_index(body)
    root = _configured("JIMU_EXECUTION_ARCHIVE")
    source = _configured("JIMU_EXECUTION_INDEX")
    index = _load_index(source, root) if source and root else None
    if index is None:
        return QuestionFrames(status="source_missing", frames=[])
    end = datetime.now(UTC)
    frames = sorted(
        (
            row
            for row in index.events
            if _scope(row) == _scope(body)
            and end - timedelta(days=7) <= row.occurred_at < end
        ),
        key=lambda row: (row.occurred_at, row.execution_id),
        reverse=True,
    )
    return QuestionFrames(status="available", frames=frames)


@router.post("/archive", operation_id="readQuestionObservationArchive")
async def question_archive(body: QuestionArchiveRead) -> QuestionArchive:
    index = await to_thread(_question_index, body)
    archive = await read_runtime_observation(
        ObservationArchiveRequest.model_validate(
            body.model_dump(exclude={"question_ref", "binding_attempt"})
        )
    )
    return QuestionArchive(
        archive=archive,
        short_key=next(
            (
                key
                for key, owner in archive.detail.questions.items()
                if owner.ref == body.question_ref
            ),
            None,
        )
        if archive.detail
        else None,
        question_index=index,
        legacy_target_indices=_legacy_positions(archive, index),
    )


def _legacy_positions(
    archive: ObservationArchive, question_index: int
) -> list[int] | None:
    if (
        archive.status != "legacy_protocol"
        or not archive.detail
        or not archive.detail.request
    ):
        return None
    # Historical v1/v2 put the canonical task projection after the instruction line.
    try:
        messages = archive.detail.request["messages"]
        assert isinstance(messages, list)
        message = messages[0]
        assert isinstance(message, dict)
        parts = message["content"]
        assert isinstance(parts, list)
        for part in parts:
            if isinstance(part, dict) and part.get("type") == "text":
                text = part["text"]
                assert isinstance(text, str)
                body = loads(text.split("\n", 1)[1])
                return [
                    int(row["target_index"])
                    for row in body["tasks"]
                    if row["question_index"] == question_index
                ]
    except (AssertionError, IndexError, KeyError, TypeError, ValueError):
        return None
    return None
