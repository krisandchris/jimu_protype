"""Run the issued parking scene with installed workers and the approved N04 service."""

import argparse
import asyncio
import base64
import json
import subprocess
from contextlib import ExitStack, nullcontext
from pathlib import Path

import jimu_host
from jimu.compiler import compile_bundle
from jimu.contracts import (
    AssetVersionRef,
    BundleEngineeringManifest,
    CompiledBundle,
    DeploymentBindFailure,
    GraphCompilationSettings,
    ImageExecutionInput,
    ImageQualityAssessment,
    N01TaskContext,
    NodeAdapterBinding,
    QualityReply,
)
from jimu.contracts.adapter_io import QualityInput
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.object_matching import MATCH_VERSION
from jimu.control_plane import (
    AssetLibrary,
    PromptMasterDefinition,
    ScenarioReleaseSpec,
    seal_declaration,
    validate_declarative_snapshot,
)
from jimu.runtime.adapters import AdapterRegistry, InstalledSlot
from jimu.runtime.archive import MemoryExecutionArchive
from jimu.runtime.bindings import bind_deployment
from jimu.runtime.conditions import ConditionEvaluator
from jimu.runtime.orchestrator import run_image
from jimu_host.deployment_registry import (
    BuildConfiguration,
    DeploymentApproval,
    DeploymentRegistry,
)
from jimu_host.execution_archive import PersistentExecutionArchive
from jimu_host.execution_tasks import ExecutionTasks
from jimu_host.grounding import GroundingCodec
from jimu_host.grounding_adapter import GroundAnythingAdapter, open_ground_worker
from jimu_host.installation import (
    AdvertisedModel,
    approved_observation_endpoint,
    install_live_observation,
)
from jimu_host.jev_trial import Stage1JointTrial, TrialRenderer
from jimu_host.n02_selection import (
    JointSelectionConfig,
    SelectionConfig,
    SelectionRenderer,
)
from jimu_host.n02_task import (
    SubjectLabel,
    TaskSelectionPolicy,
    TaskSelectionRenderer,
    TaskStage1Selection,
)
from jimu_host.native import NativeWorkerUnavailable, Stage1Process
from jimu_host.object_matching import (
    ObjectMatchRenderer,
    Stage1ObjectMatcher,
    Stage1ScoreProcess,
)
from jimu_host.observation_renderer import ChatSettings, ObservationRenderer
from jimu_host.physical import PhysicalArchive, byte_digest
from jimu_host.stage1_trigger import PARKING_APPROVAL, Stage1Trigger, TriggerRenderer

from .create_release import parking_release_v2, parking_selection
from .grounding_profile import parking_grounding


def pin(name, value):
    return AssetVersionRef(asset_id=name, version="1", content_hash=digest(value))


class PNGQuality:
    def __init__(self, python):
        self.command = [
            str(python),
            "-I",
            str(Path(__file__).with_name("png_quality.py")),
        ]
        identity = json.loads(subprocess.check_output([*self.command, "identity"]))
        self.revision = pin("parking-png-quality", identity)

    async def assess(self, request):
        payload = request.logical.payload
        if not isinstance(payload, QualityInput):
            raise ValueError("expected N01 quality policy")
        policy = payload.policy
        data = base64.b64decode(request.logical.image.content_base64, validate=True)
        measures = json.loads(
            await asyncio.to_thread(
                subprocess.check_output, self.command, input=data, timeout=45
            )
        )
        reasons = []
        if policy.minimum_resolution and (
            measures["width"] < policy.minimum_resolution[0]
            or measures["height"] < policy.minimum_resolution[1]
        ):
            reasons.append("low_resolution")
        if (
            policy.minimum_usable_area_ratio is not None
            and measures["usable_area_ratio"] < policy.minimum_usable_area_ratio
        ):
            reasons.append("insufficient_usable_area")
        if (
            policy.allowed_blur_range is not None
            or policy.allowed_occlusion_ratio is not None
        ):
            raise ValueError("unsupported parking quality policy")
        return QualityReply(
            key=request.key,
            quality=ImageQualityAssessment(
                **measures,
                status="degraded" if reasons else "accepted",
                reasons=reasons,
            ),
        )


def observation_configuration(release, descriptors, profile, evaluator):
    profiles = profile if isinstance(profile, list) else [profile]
    issues = validate_declarative_snapshot(release.model_dump_json())
    if issues:
        raise ValueError(issues)
    quality = dict(
        policy_version="parking-opaque-png/1",
        degraded_action="reject",
        minimum_resolution=[320, 240],
        minimum_usable_area_ratio=0.4,
        allowed_blur_range=None,
        allowed_occlusion_ratio=None,
    )
    locks = BundleEngineeringManifest.model_validate(
        dict(
            model_binding_refs=list(
                dict.fromkeys(
                    b.model_binding_ref for b in descriptors if b.model_binding_ref
                )
            ),
            renderer_refs=list(
                dict.fromkeys(b.renderer_ref for b in descriptors if b.renderer_ref)
            ),
            adapter_refs=list(dict.fromkeys(b.adapter_ref for b in descriptors)),
            image_quality_policy=quality | {"content_hash": digest(quality)},
            scene_hooks=[],
        )
    )
    settings = GraphCompilationSettings.model_validate(
        dict(
            bindings=descriptors,
            grounding_profiles=[
                dict(subject_ref=p.subject_ref, profile=p.model_dump())
                for p in profiles
            ],
            hook_schedules=[],
            data_edges=[],
            evaluator_version_ref=evaluator.revision,
            execution_config=dict(
                n04_max_attempts=2,
                retry_partial=False,
                n04_capacity_bytes=32 * 1024**2,
                n06_capacity_bytes=32 * 1024**2,
                timeout_ms=180000,
                capacity_estimator="utf8_bytes/v1",
                grounding_profile_version=profiles[0].identity_version,
                condition_language="condition/v1",
                quality_measurement_version="parking-opaque-png/1",
                som_rendering_version="1",
            ),
        )
    )
    return BuildConfiguration(
        configuration_id=release.release.scenario_id + "-native",
        version="1-" + digest([locks, settings])[7:23],
        compiler_version="M3.1/2",
        engineering_manifest=locks,
        graph_settings=settings,
    )


def compile_observation_scene(release, descriptors, profile, evaluator):
    config = observation_configuration(release, descriptors, profile, evaluator)
    out = compile_bundle(
        release.model_dump_json(),
        compiler_version=config.compiler_version,
        engineering_manifest=config.engineering_manifest,
        graph_settings=config.graph_settings,
    )
    if out.bundle is None:
        raise ValueError(out.errors)
    bundle = CompiledBundle.model_validate_json(out.bundle.model_dump_json())
    if bundle.n05_plan.steps:
        raise ValueError("observation-only scene declared tool steps")
    return bundle


# Kept for callers of the original parking example.
compile_parking = compile_observation_scene


def simple_binding(stage, ref):
    return NodeAdapterBinding(
        stage=stage,
        slot_id=stage,
        io_version="M3.1/1",
        adapter_ref=ref,
        implementation_ref=ref,
        renderer_ref=None,
        model_binding_ref=None,
    )


async def run(args, stack):
    release = parking_release_v2()
    selection = parking_selection(release)
    scope = parking_grounding(selection.bindings[0].subject_ref)
    expected = json.loads(
        (Path(__file__).parent / "reference/parking_observations.json").read_bytes()
    )["image_sha256"]
    await run_scene(
        args,
        stack,
        release,
        selection,
        scope,
        PARKING_APPROVAL,
        approved_images={
            "sha256:" + expected: "test/parking.png",
            (
                "sha256:55408f6b06338a6b52119ddf3016e377175b9287736305f238f8177a44b123a9"
            ): "test/empty-sidewalk.png",
        },
        registry_id="parking-four-native",
        archive_prefix="parking-trial/",
    )


def issue_selection(release, selection, mode, score_installation, *, joint=False):
    config = SelectionConfig(
        approved_scope=selection,
        mode=mode,
        scoring_model_ref=pin("stage1-n02-noul", score_installation)
        if mode == "rule_probability"
        else None,
        rule_threshold=0.5 if mode == "rule_probability" else None,
        rule_calibration="uncalibrated" if mode == "rule_probability" else None,
    )
    if joint and mode == "rule_probability":
        config = JointSelectionConfig.model_validate(
            config.model_dump()
            | {
                "protocol": "stage1-n02-selection/3",
                "subject_threshold": 0.5,
                "subject_calibration": "uncalibrated",
            }
        )
    if joint and mode == "subject":
        config = SelectionConfig.model_validate(
            config.model_dump() | {"protocol": "stage1-n02-selection/3"}
        )
    (previous,) = release.release.prompt_master_refs
    master = seal_declaration(
        PromptMasterDefinition,
        dict(
            master_id=previous.asset_id,
            version=config.protocol.rsplit("/", 1)[1] + "-" + mode,
            component_refs=[],
            structured_prompt=config.declaration(),
        ),
    )
    issued = seal_declaration(
        ScenarioReleaseSpec,
        release.release.model_dump(exclude={"content_hash"})
        | dict(
            version=release.release.version
            + "-n02-"
            + config.protocol.rsplit("/", 1)[1]
            + "-"
            + mode,
            prompt_master_refs=[master.asset_ref],
        ),
    )
    snapshot = type(release)(
        release=issued,
        assets=[*(a for a in release.assets if a.asset_ref != previous), master],
    )
    return snapshot, SelectionRenderer(master.asset_ref, config)


def issue_task_selection(release, selection, score_installation):
    labels = {row.subject_ref: row.label for row in selection.bindings}
    policy = TaskSelectionPolicy(
        router_model_ref=selection.model_ref,
        router_policy_ref=selection.policy_ref,
        router_calibration_ref=selection.calibration_ref,
        scoring_model_ref=pin("stage1-n02-noul", score_installation),
        subject_labels=[
            SubjectLabel(subject_ref=ref, native_label=label)
            for ref, label in labels.items()
        ],
        router_reasons=selection.allowed_reasons,
        subject_threshold=0.5,
        rule_threshold=0.5,
    )
    (previous,) = release.release.prompt_master_refs
    master = seal_declaration(
        PromptMasterDefinition,
        dict(
            master_id=previous.asset_id,
            version="4-task",
            component_refs=[],
            structured_prompt=policy.declaration(),
        ),
    )
    issued = seal_declaration(
        ScenarioReleaseSpec,
        release.release.model_dump(exclude={"content_hash"})
        | dict(
            version=release.release.version + "-n02-task",
            prompt_master_refs=[master.asset_ref],
        ),
    )
    return type(release)(
        release=issued,
        assets=[*(a for a in release.assets if a.asset_ref != previous), master],
    ), TaskSelectionRenderer(master.asset_ref, policy)


def install_scene(
    args,
    stack,
    release,
    selection,
    scope,
    approval,
    *,
    approved_images,
    registry_id,
    store,
    bundle=None,
):
    endpoint = approved_observation_endpoint(args.endpoint)
    (master,) = release.release.prompt_master_refs
    approval.check(master, selection.bindings)
    new_mode = getattr(args, "n02_mode", "legacy")
    source = args.ground_source
    prompt_version = getattr(args, "n03_prompt_version", "1")
    print("Loading native GroundAnything", flush=True)
    try:
        ground = stack.enter_context(
            open_ground_worker(
                args.ground_python,
                Path(__file__).with_name("ground_worker.py"),
                source,
                args.ground_base,
                args.ground_weights,
                prompt_version=prompt_version,
            )
        )
        n03 = GroundAnythingAdapter(
            GroundingCodec(
                scope,
                source / "grounding_anything/protocol.py",
                prompt_version=prompt_version,
            ),
            ground,
            store,
        ).slot()
        lock_bytes = (
            Path(__file__).parent / "reference/n03_load_manifest.json"
        ).read_bytes()
        if store.put(lock_bytes) != ground.ready["load_manifest_digest"]:
            raise NativeWorkerUnavailable("ground manifest changed during installation")
        store.put(canonical_bytes(ground.ready))
    except NativeWorkerUnavailable as exc:
        (args.output / "installation-failure.json").write_bytes(
            canonical_bytes(
                {"stage": "n03", "failure": exc.failure, "detail": str(exc)}
            )
        )
        raise
    stage = args.stage1
    artifacts = stage / "router/artifacts"
    base = artifacts / "models/base"
    calibration = artifacts / "consensus_training/trained/calibration.json"
    python = stage / "router/.venv/bin/python"
    print("Loading Stage1 N02 and N06", flush=True)
    router = stack.enter_context(
        Stage1Process(
            python,
            stage,
            "n02",
            artifacts / "consensus_training/attempt_1794067641121855970/best",
            base,
            calibration,
        )
    )
    matched = args.n06_protocol == MATCH_VERSION
    native_lock = (
        json.loads(
            (Path(__file__).parent / "reference/n06_score_code.json").read_bytes()
        )
        if matched or new_mode != "legacy"
        else {}
    )
    checkpoint = artifacts / "models/adapter"
    jev = stack.enter_context(
        Stage1ScoreProcess(
            python,
            stage,
            checkpoint,
            base,
            calibration,
            args.output / "system_one.jsonl",
            native_lock,
        )
        if matched or new_mode != "legacy"
        else Stage1Process(python, stage, "n06", checkpoint, base, calibration)
    )
    obs = ObservationRenderer(
        ChatSettings(
            model="Qwen3_5-9B",
            max_tokens=768,
            allowed_image_digests=sorted(approved_images),
        ),
        store,
        raster_python=args.raster_python,
        wire_version=getattr(args, "n04_wire_version", "2"),
    )
    expected_model = AdvertisedModel(
        service_version="0.29.0",
        model_id="Qwen3_5-9B",
        model_root="/Qwen/Qwen3.5-9B-AWQ",
        context_tokens=16384,
    )
    n04 = install_live_observation(obs, endpoint, expected_model=expected_model.ref)
    locked = json.loads(
        (Path(__file__).parent / "reference/n06_installation.json").read_bytes()
    )
    if jev.ready != locked:
        raise ValueError("installed Stage1 N06 files or native package versions differ")
    model = pin("parking-stage1-omnijev", locked)
    if matched:
        n06renderer = ObjectMatchRenderer()
        n06adapter_impl = Stage1ObjectMatcher(jev, n06renderer, store)
        model = pin("stage1-object-rule-scorer", [locked, native_lock])
    else:
        n06renderer = TrialRenderer()
        n06adapter_impl = Stage1JointTrial(jev, n06renderer, store)
    files = ["native.py", "stage1_worker.py", "jev_trial.py"]
    if matched:
        files += [
            "object_matching.py",
            "score_worker.py",
            "grounding.py",
            "physical.py",
        ]
    n06adapter = pin(
        "stage1-object-rule-adapter" if matched else "parking-jev-trial-adapter",
        [
            byte_digest((Path(jimu_host.__file__).parent / name).read_bytes())
            for name in files
        ],
    )
    n06 = InstalledSlot(
        NodeAdapterBinding(
            stage="n06",
            slot_id="n06",
            io_version=args.n06_protocol,
            adapter_ref=n06adapter,
            model_binding_ref=model,
            renderer_ref=n06renderer.revision,
            implementation_ref=pin(
                "stage1-joint-live", [model, n06adapter, n06renderer.revision]
            ),
        ),
        n06adapter_impl,
        n06renderer,
    )
    q = PNGQuality(args.raster_python)
    cond = ConditionEvaluator()
    other = [
        InstalledSlot(simple_binding("n01", q.revision), q),
        n03,
        n04,
        n06,
        InstalledSlot(simple_binding("condition", cond.revision), cond),
    ]
    if new_mode == "legacy":
        n02desc = Stage1Trigger.descriptor(
            TriggerRenderer(master, selection), router.origin
        )
    else:
        release, selection_renderer = issue_task_selection(
            release, selection, [locked, native_lock]
        )
        n02desc = TaskStage1Selection.descriptor(selection_renderer, router.origin)
    descriptors = [n02desc, *[s.descriptor for s in other]]
    config = observation_configuration(release, descriptors, scope, cond)
    if bundle is None:
        bundle = compile_observation_scene(release, descriptors, scope, cond)
    elif bundle.source_snapshot_ref != release.release.asset_ref:
        raise ValueError("installed scene release differs from requested Bundle")
    if new_mode == "legacy":
        n02 = Stage1Trigger(
            bundle, master, router, calibration.read_bytes(), store, approval=approval
        ).slot()
    else:
        cal = json.loads(calibration.read_bytes())
        expected_ready = dict(
            model_id=selection.model_ref.content_hash[7:],
            checkpoint_version=selection.model_ref.version,
            policy_hash=selection.policy_ref.content_hash[7:],
            policy_version=selection.policy_ref.version,
            calibration_digest=byte_digest(calibration.read_bytes()),
            margin=cal["margin"],
            gates={
                k.removeprefix("presence."): v
                for k, v in cal["gates"].items()
                if k.startswith("presence.")
            },
        )
        store.put(calibration.read_bytes())
        n02 = TaskStage1Selection(
            bundle,
            selection_renderer,
            router,
            jev,
            store,
            router_ready=expected_ready,
            scorer_ready=locked,
            scoring_code=native_lock,
        ).slot()
    registry = AdapterRegistry(registry_id, "1", [n02, *other])
    return release, config, bundle, registry


async def run_scene(
    args,
    stack,
    release,
    selection,
    scope,
    approval,
    *,
    approved_images,
    registry_id,
    archive_prefix,
):
    approved_observation_endpoint(args.endpoint)
    raw = args.image.read_bytes()
    source_digest = byte_digest(raw)
    if source_digest not in approved_images:
        raise ValueError("source image is outside the registered test scene")
    if getattr(args, "n02_mode", "legacy") != "legacy" and any(
        byte_digest(path.read_bytes()) not in approved_images
        for path in args.local_control
    ):
        raise ValueError("control image is outside the registered test scene")
    args.output.mkdir(parents=True, exist_ok=False)
    durable = args.execution_archive
    if durable and (args.local_control or args.n02_followup):
        raise ValueError("submit each persistent execution under its own execution ID")
    store = (
        PersistentExecutionArchive(durable, args.execution_id).physical
        if durable
        else PhysicalArchive(args.output / "physical")
    )
    image = ImageExecutionInput(
        image_execution_id=args.execution_id,
        image_ref=approved_images[source_digest],
        image_input_digest=store.put(raw),
        content_base64=base64.b64encode(raw).decode(),
        scene_ref=release.release.scenario_id,
    )
    release, config, bundle, registry = install_scene(
        args,
        stack,
        release,
        selection,
        scope,
        approval,
        approved_images=approved_images,
        registry_id=registry_id,
        store=store,
    )
    new_mode = getattr(args, "n02_mode", "legacy")
    params = dict(
        bundle=bundle,
        expected_bundle_digest=bundle.bundle_hash,
        policy_lock=bundle.policy_lock,
        registry=registry,
    )
    bound = bind_deployment(**params)
    if isinstance(bound, DeploymentBindFailure):
        raise ValueError(bound)
    for name, value in (
        ("release", release),
        ("bundle", bundle),
        ("deployment", bound),
    ):
        (args.output / (name + ".json")).write_bytes(canonical_bytes(value))
    if durable:
        library = AssetLibrary(args.output / "library.sqlite")
        library.import_json(canonical_bytes(release.assets))
        release_ref = library.publish_json(canonical_bytes(release.release))
        ledger = DeploymentRegistry(args.output / "deployments.sqlite")
        build = ledger.build(library, release_ref, config)
        registered = ledger.bind(
            build.build_digest,
            DeploymentApproval(
                expected_bundle_digest=bundle.bundle_digest,
                policy_lock=bundle.policy_lock,
            ),
            registry,
        )
        if registered.outcome != bound:
            raise ValueError("registered deployment differs from verified installation")
        (args.output / "binding.json").write_bytes(canonical_bytes(registered))
        result = await ExecutionTasks(durable).run(
            ledger,
            lambda *_: nullcontext(registry),
            deployment_digest=bound.deployment_digest,
            execution_id=args.execution_id,
            image=raw,
            image_ref=image.image_ref,
            context=N01TaskContext(n02_mode=new_mode) if new_mode != "legacy" else None,
            build_digest=build.build_digest,
        )
        (args.output / "image-result.json").write_bytes(canonical_bytes(result))
        return
    playback = getattr(args, "n02_followup", [])
    if new_mode == "legacy" and playback:
        raise ValueError("legacy deployments are fixed mode")
    archive = MemoryExecutionArchive(archive_prefix + args.execution_id)
    await execute_one(
        image,
        bound,
        params,
        store,
        args.output,
        archive_prefix,
        mode=new_mode,
        archive=archive,
    )
    for index, mode in enumerate(playback, start=1):
        followup = image.model_copy(
            update={"image_execution_id": f"{args.execution_id}/mode/{index}"}
        )
        dest = args.output / f"mode-{index}"
        dest.mkdir()
        await execute_one(
            followup,
            bound,
            params,
            store,
            dest,
            archive_prefix,
            mode=mode,
            archive=archive,
        )
    for path in args.local_control:
        data = path.read_bytes()
        ref = store.put(data)
        control = ImageExecutionInput(
            image_execution_id=args.execution_id + "/control/" + ref[7:23],
            image_ref=approved_images.get(ref, "local-control/" + path.name),
            image_input_digest=ref,
            content_base64=base64.b64encode(data).decode(),
            scene_ref=release.release.scenario_id,
        )
        dest = args.output / ("control-" + ref[7:23])
        dest.mkdir()
        await execute_one(
            control,
            bound,
            params,
            store,
            dest,
            archive_prefix,
            mode=new_mode,
            archive=archive,
        )


async def execute_one(
    image,
    bound,
    params,
    store,
    destination,
    archive_prefix,
    *,
    mode="legacy",
    archive=None,
):
    bundle = params["bundle"]
    if archive is None:
        archive = MemoryExecutionArchive(archive_prefix + image.image_execution_id)
    print("Running bound deployment", bundle.bundle_hash, flush=True)
    context = {"n02_mode": mode} if mode == "rule_probability" else None
    result = await run_image(
        image, bound=bound, archive=archive, n01_context=context, **params
    )
    (destination / "image-result.json").write_bytes(canonical_bytes(result))
    for ref, data in archive.wires.items():
        if ref != store.put(data):
            raise ValueError("logical wire hash mismatch")
    for r in await archive.confirmed_receipts(image.image_execution_id):
        receipt, artifact = await archive.get_ast(
            (image.image_execution_id, r.target_instance_id)
        )
        if store.put(canonical_bytes(artifact)) != receipt.content_digest:
            raise ValueError("AST receipt mismatch")
    for obj in (
        await archive.load_delivery_seal(image.image_execution_id),
        await archive.publication(image.image_execution_id),
    ):
        if obj:
            store.put(canonical_bytes(obj))
    print(
        {
            key: getattr(result, key, None)
            for key in (
                "status",
                "failure_code",
                "failure_reason",
                "target_count",
                "rule_evaluation_count",
            )
        },
        flush=True,
    )


def parse_args(description):
    parser = argparse.ArgumentParser(description=description)
    for name in (
        "image",
        "output",
        "stage1",
        "ground-source",
        "ground-weights",
        "ground-base",
        "ground-python",
    ):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--execution-id", required=True)
    parser.add_argument("--n03-prompt-version", choices=["1", "2"], default="1")
    parser.add_argument("--n04-wire-version", choices=["1", "2"], default="2")
    parser.add_argument("--execution-archive", type=Path)
    parser.add_argument(
        "--n06-protocol", choices=["M3.1/1", MATCH_VERSION], default="M3.1/1"
    )
    parser.add_argument(
        "--n02-mode",
        choices=["legacy", "subject", "rule_probability"],
        default="subject",
    )
    parser.add_argument(
        "--n02-followup",
        choices=["subject", "rule_probability"],
        action="append",
        default=[],
    )
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--raster-python", default=Path("/usr/bin/python3"), type=Path)
    parser.add_argument("--local-control", type=Path, action="append", default=[])
    return parser.parse_args()


def main():
    args = parse_args(__doc__)
    with ExitStack() as stack:
        asyncio.run(run(args, stack))


if __name__ == "__main__":
    main()
