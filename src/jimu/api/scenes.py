"""Scene authoring transport, delegating admission and compilation to their owners."""

import os
from collections import deque
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from pydantic import Field, TypeAdapter

from jimu.compiler import compile_bundle
from jimu.contracts import (
    AssetVersionRef,
    BundleCompileResult,
    BundleEngineeringManifest,
    CompiledBundle,
    GraphCompilationSettings,
    StrictModel,
)
from jimu.contracts.snapshot_values import AssetType, Digest, Identifier
from jimu.control_plane import (
    ReleaseRejected,
    SnapshotIssue,
    seal_declaration,
)
from jimu.control_plane.assets import RuleDefinition
from jimu.control_plane.evaluation_reports import ReleaseEvaluationLock
from jimu.control_plane.library import EvaluationAdmissionRejected, LibraryError
from jimu.control_plane.offline_gate import OfflineEvidence
from jimu.control_plane.scene_management import (
    ManagedSceneDraft,
    SceneDeviceAssociation,
    SceneRegistration,
)
from jimu.control_plane.snapshot import (
    AuthoringAsset,
    CategorySelection,
    DeclarativeSnapshot,
    ScenarioReleaseSpec,
)

from .observation_simulation import (
    ObservationSimulation,
    SimulationInput,
    simulate_observation,
)
from .prompt_previews import SceneObservationPreview, scene_observation_preview
from .workbench import (
    AdmissionConflict,
    GateConflict,
    Library,
    ReleaseGate,
    ReleaseGateRequest,
    Source,
    gate_result,
    offline_evidence,
    resolve_release_gate,
)

router = APIRouter(prefix="/api/v1/scenes")
_DIGEST = TypeAdapter(Digest)


class SceneListItem(StrictModel):
    ref: AssetVersionRef
    release: ScenarioReleaseSpec
    device_association: SceneDeviceAssociation | None = None


@router.get("", operation_id="listScenes")
def list_scenes(library: Library) -> list[SceneListItem]:
    return [
        SceneListItem(ref=release.asset_ref, release=release, device_association=device)
        for release, device in library.scene_releases()
    ]


@router.get("/drafts", operation_id="listSceneDrafts")
def list_scene_drafts(library: Library) -> list[ManagedSceneDraft]:
    return library.managed_scene_drafts()


@router.post("/drafts", status_code=201, operation_id="registerSceneDraft")
def register_scene_draft(
    body: SceneRegistration, library: Library
) -> ManagedSceneDraft:
    try:
        return library.register_scene(body)
    except LibraryError as exc:
        raise HTTPException(409, exc.code) from exc


class SceneSelection(StrictModel):
    scenario_id: Identifier
    version: Identifier
    name: str = Field(min_length=1, max_length=120)
    base_ref: AssetVersionRef
    categories: list[CategorySelection] = Field(min_length=1)
    active_category_ids: list[Identifier] = Field(min_length=1)
    omitted_questions: list[AssetVersionRef] = Field(default_factory=list)


class SceneCandidate(Source):
    snapshot: DeclarativeSnapshot
    template_ref: AssetVersionRef | None = None


@router.post("/candidate", operation_id="prepareScene")
def prepare_scene(body: SceneSelection, library: Library) -> SceneCandidate:
    base = library.read_release(body.base_ref).snapshot
    assert base is not None
    selected: dict[tuple[AssetType, str], AssetVersionRef] = {
        (asset.asset_type, asset.asset_id): asset.asset_ref for asset in base.assets
    }
    queue = deque[tuple[AssetType, AssetVersionRef]](
        [
            ("ranking_policy", base.release.ranking_policy_ref),
            ("mapping_policy", base.release.mapping_policy_ref),
            *(("prompt_master", ref) for ref in base.release.prompt_master_refs),
            *(("rule", category.rule_ref) for category in body.categories),
        ]
    )
    assets: dict[tuple[AssetType, AssetVersionRef], AuthoringAsset] = {}
    visited: set[tuple[AssetType, AssetVersionRef]] = set()
    while queue:
        kind, ref = queue.popleft()
        if (kind, ref) in visited:
            continue
        visited.add((kind, ref))
        try:
            asset = library.get_asset(kind, ref)
        except LibraryError as exc:
            if exc.code != "missing_revision":
                raise
            # Preserve the lock. The publication gate identifies every broken edge.
            continue
        assets[kind, ref] = asset
        for edge in library.references(kind, ref):
            target = (
                selected.get((edge.target_type, edge.target))
                if isinstance(edge.target, str)
                else edge.target
            )
            if target is not None:
                queue.append((edge.target_type, target))

    def locks(kind: AssetType) -> list[AssetVersionRef]:
        refs = {ref for asset_type, ref in visited if asset_type == kind}
        return sorted(refs, key=lambda r: (r.asset_id, r.version, r.content_hash))

    release = seal_declaration(
        ScenarioReleaseSpec,
        {
            "scenario_id": body.scenario_id,
            "version": body.version,
            "metadata": {"name": body.name},
            "categories": body.categories,
            "active_category_ids": body.active_category_ids,
            "ranking_policy_ref": base.release.ranking_policy_ref,
            "mapping_policy_ref": base.release.mapping_policy_ref,
            "prompt_master_refs": locks("prompt_master"),
            "component_refs": locks("shared_component"),
            "subject_refs": locks("subject"),
            "question_refs": locks("question"),
            "tool_refs": locks("tool"),
        },
    )
    omitted = set(body.omitted_questions)
    snapshot = DeclarativeSnapshot(
        release=release,
        assets=[
            asset
            for (kind, ref), asset in assets.items()
            if kind != "question" or ref not in omitted
        ],
    )
    return SceneCandidate(
        snapshot=snapshot,
        snapshot_json=snapshot.model_dump_json(),
        template_ref=body.base_ref,
    )


class SceneIdentity(StrictModel):
    ref: AssetVersionRef


class PublishedScene(SceneCandidate):
    ref: AssetVersionRef
    bundles: list[CompiledBundle]
    observation_previews: list[SceneObservationPreview]
    evaluation_lock: ReleaseEvaluationLock | None = None
    device_association: SceneDeviceAssociation | None = None


class SceneCompiledIdentity(StrictModel):
    release_ref: AssetVersionRef
    bundle_digest: Digest


class SceneCompiledPreview(StrictModel):
    release_ref: AssetVersionRef
    bundle: CompiledBundle
    observation: SceneObservationPreview


class SceneSimulationInput(SceneCompiledIdentity):
    assumptions: SimulationInput
    include_input: bool = False


class SceneGateRequest(ReleaseGateRequest):
    template_ref: AssetVersionRef | None = None


class SceneGateRejection(StrictModel):
    kind: Literal["gate_rejected"]
    gate: ReleaseGate


class SceneSnapshotRejection(StrictModel):
    kind: Literal["snapshot_rejected"]
    issues: list[SnapshotIssue]


class SceneLibraryConflict(StrictModel):
    kind: Literal["library_conflict"]
    code: str


class ScenePublishConflict(StrictModel):
    detail: Annotated[
        SceneGateRejection | SceneSnapshotRejection | SceneLibraryConflict,
        Field(discriminator="kind"),
    ]


@router.post("/gate", operation_id="checkSceneGate")
def check_scene_gate(body: SceneGateRequest, library: Library) -> ReleaseGate:
    return resolve_scene_gate(body, library)[0]


def resolve_scene_gate(
    body: SceneGateRequest, library: Library
) -> tuple[ReleaseGate, OfflineEvidence]:
    gate, evidence = resolve_release_gate(body, library, all_legacy_rules=True)
    snapshot = gate.structural.snapshot
    if snapshot is None:
        return gate, evidence
    problem = None
    try:
        if library.check_scene_template(snapshot.release, body.template_ref):
            active = set(snapshot.release.active_category_ids)
            active_rules = [
                asset
                for asset in snapshot.assets
                if isinstance(asset, RuleDefinition) and asset.category_id in active
            ]
            needs_global = any(
                dep.target_scope == "GLOBAL"
                for rule in active_rules
                for dep in rule.question_dependencies
            )
            needs_tools = any(rule.tool_plan_steps for rule in active_rules)
            if needs_global or needs_tools:
                engineering = scene_engineering()
                graph = engineering.graph_settings
                if graph is None:
                    problem = "scene_requires_graph_for_global_or_tool_dependencies"
                else:
                    compiled = compile_bundle(
                        body.snapshot_json,
                        compiler_version=engineering.compiler_version,
                        engineering_manifest=engineering.engineering_manifest,
                        graph_settings=graph,
                    )
                    if compiled.bundle is None:
                        problem = "; ".join(
                            f"{issue.path}: {issue.detail}" for issue in compiled.errors
                        )
    except LibraryError as exc:
        problem = exc.code
    except HTTPException as exc:
        problem = str(exc.detail)
    if problem:
        structural = gate.structural.model_copy(
            update={
                "snapshot": None,
                "issues": [
                    *gate.structural.issues,
                    SnapshotIssue(
                        code="invalid_declaration",
                        path="scene_admission",
                        detail=problem,
                    ),
                ],
            }
        )
        gate = gate_result(
            structural,
            gate.offline,
            evaluation_reports=gate.evaluation_reports,
            evaluation_issues=gate.evaluation_issues,
        )
    return gate, evidence


def bundle_directory(library: Library, ref: AssetVersionRef) -> Path:
    digest = _DIGEST.validate_python(ref.content_hash)
    return library.path.with_name(library.path.name + ".bundles") / digest.removeprefix(
        "sha256:"
    )


def read_bundle(path: Path, ref: AssetVersionRef) -> CompiledBundle:
    bundle = CompiledBundle.model_validate_json(path.read_bytes())
    if bundle.source_snapshot_ref != ref or path.stem != bundle.bundle_hash[7:]:
        raise ValueError("compiled artifact does not match its release or digest")
    return bundle


def list_scene_bundles(library: Library, ref: AssetVersionRef) -> list[CompiledBundle]:
    return [
        read_bundle(path, ref)
        for path in sorted(bundle_directory(library, ref).glob("*.json"))
    ]


@router.post(
    "/read", operation_id="readScene", responses={409: {"model": AdmissionConflict}}
)
def read_scene(body: SceneIdentity, library: Library) -> PublishedScene:
    raw = library.export_snapshot(body.ref)
    snapshot = DeclarativeSnapshot.model_validate_json(raw)
    bundles = list_scene_bundles(library, body.ref)
    return PublishedScene(
        ref=body.ref,
        snapshot=snapshot,
        snapshot_json=raw.decode(),
        template_ref=library.scene_template(body.ref),
        bundles=bundles,
        observation_previews=[
            scene_observation_preview(snapshot, bundle) for bundle in bundles
        ],
        evaluation_lock=library.release_evaluation_lock(body.ref),
        device_association=library.scene_device(body.ref),
    )


@router.post("/compiled-preview", operation_id="readSceneCompiledPreview")
def read_compiled_preview(
    body: SceneCompiledIdentity, library: Library
) -> SceneCompiledPreview:
    snapshot = DeclarativeSnapshot.model_validate_json(
        library.export_snapshot(body.release_ref)
    )
    bundle = _exact_scene_bundle(body, library)
    return SceneCompiledPreview(
        release_ref=body.release_ref,
        bundle=bundle,
        observation=scene_observation_preview(snapshot, bundle),
    )


def _exact_scene_bundle(
    body: SceneCompiledIdentity, library: Library
) -> CompiledBundle:
    filename = body.bundle_digest.removeprefix("sha256:") + ".json"
    path = bundle_directory(library, body.release_ref) / filename
    try:
        return read_bundle(path, body.release_ref)
    except FileNotFoundError as exc:
        raise HTTPException(404, "compiled_bundle_not_found_for_release") from exc


@router.post("/observation-simulation", operation_id="simulateSceneObservation")
def scene_observation_simulation(
    body: SceneSimulationInput, library: Library
) -> ObservationSimulation:
    library.export_snapshot(body.release_ref)
    bundle = _exact_scene_bundle(body, library)
    try:
        return simulate_observation(
            bundle, body.assumptions, include_input=body.include_input
        )
    except ValueError as exc:
        raise HTTPException(422, "invalid_assumed_targets") from exc


@router.post(
    "/publish",
    operation_id="publishScene",
    responses={409: {"model": ScenePublishConflict}},
)
def publish_scene(body: SceneGateRequest, library: Library) -> PublishedScene:
    gate = check_scene_gate(body, library)
    snapshot = gate.structural.snapshot
    if gate.evaluation_issues and all(
        issue.code == "release_evaluation_conflict" for issue in gate.evaluation_issues
    ):
        raise HTTPException(
            409,
            detail=SceneLibraryConflict(
                kind="library_conflict",
                code="release_evaluation_conflict",
            ).model_dump(mode="json"),
        )
    if not gate.ready or snapshot is None:
        raise HTTPException(
            409,
            detail=SceneGateRejection(kind="gate_rejected", gate=gate).model_dump(
                mode="json"
            ),
        )
    try:
        ref = library.publish_json(
            snapshot.release.model_dump_json(),
            evaluation_reports=body.evaluation_reports,
            template_ref=body.template_ref,
            legacy_evidence=offline_evidence,
        )
    except EvaluationAdmissionRejected as exc:
        rejected = gate_result(
            gate.structural, gate.offline, evaluation_issues=exc.issues
        )
        raise HTTPException(
            409,
            detail=SceneGateRejection(
                kind="gate_rejected",
                gate=rejected,
            ).model_dump(mode="json"),
        ) from exc
    except ReleaseRejected as exc:
        raise HTTPException(
            409,
            detail=SceneSnapshotRejection(
                kind="snapshot_rejected", issues=exc.issues
            ).model_dump(mode="json"),
        ) from exc
    except LibraryError as exc:
        if exc.code == "asset_library_initialization_required":
            raise HTTPException(503, exc.code) from exc
        raise HTTPException(
            409,
            detail=SceneLibraryConflict(
                kind="library_conflict", code=exc.code
            ).model_dump(mode="json"),
        ) from exc
    return read_scene(SceneIdentity(ref=ref), library)


class SceneEngineering(StrictModel):
    compiler_version: Literal["M2.2/1", "M3.1/2"]
    engineering_manifest: BundleEngineeringManifest
    graph_settings: GraphCompilationSettings | None = None


def scene_engineering() -> SceneEngineering:
    config = os.getenv("JIMU_SCENE_ENGINEERING")
    if not config:
        raise HTTPException(503, "scene_engineering_unavailable")
    try:
        return SceneEngineering.model_validate_json(Path(config).read_bytes())
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "scene_engineering_unavailable") from exc


@router.post(
    "/compile", operation_id="compileScene", responses={409: {"model": GateConflict}}
)
def compile_scene(body: SceneIdentity, library: Library) -> BundleCompileResult:
    snapshot_json = library.export_snapshot(body.ref).decode()
    gate, _ = resolve_scene_gate(SceneGateRequest(snapshot_json=snapshot_json), library)
    if not gate.ready:
        raise HTTPException(409, detail=gate.model_dump(mode="json"))
    engineering = scene_engineering()
    result = compile_bundle(
        snapshot_json,
        compiler_version=engineering.compiler_version,
        engineering_manifest=engineering.engineering_manifest,
        graph_settings=engineering.graph_settings,
    )
    if result.bundle is not None:
        directory = bundle_directory(library, body.ref)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (result.bundle.bundle_hash[7:] + ".json")
        with NamedTemporaryFile(dir=directory) as spool:
            spool.write(result.bundle.model_dump_json().encode())
            spool.flush()
            try:
                os.link(spool.name, path)
            except FileExistsError:
                if read_bundle(path, body.ref) != result.bundle:
                    raise ValueError(
                        "stored compiled artifact disagrees with compiler output"
                    )
    return result
