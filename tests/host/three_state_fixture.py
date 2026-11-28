"""Counted adapters and process interruption for the three-state acceptance command."""

import json
import os
from contextlib import contextmanager
from pathlib import Path

from examples.m3_2_parking.run_trial import (
    compile_observation_scene,
    issue_task_selection,
    observation_configuration,
    pin,
)
from examples.three_state.native import parameters, scene
from jimu.contracts import (
    AdapterFailure,
    ImageQualityAssessment,
    QualityReply,
    WireReply,
)
from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.object_matching import MATCH_VERSION
from jimu.runtime import object_matching
from jimu.runtime.adapters import AdapterRegistry, InstalledSlot
from jimu.runtime.conditions import ConditionEvaluator
from jimu_host.deployment_registry import DeploymentApproval
from jimu_host.n02_task import TaskStage1Selection
from jimu_host.object_matching import ObjectMatchRenderer, Stage1ObjectMatcher
from jimu_host.physical import PhysicalArchive
from tests.graph_samples import graph_bundle
from tests.host.test_execution_tasks import Counted, _install_fault
from tests.host.test_n02_selection import Propositions
from tests.host.test_parking_trigger import RecordedRoute
from tests.runtime.graph_host import Host


class Router(RecordedRoute):
    def __init__(self, label):
        super().__init__()
        gate = self.ready["gates"][label]
        assert not gate["fallback"]
        self.result["objects"] = [
            dict(
                target_type=label,
                presence_probability=1.0,
                route_enabled=True,
                selection_reason="threshold",
                questions=[],
            )
        ]


def sources(physical, bundle=None):
    settings = parameters()
    release, selection, scope, _, _, _ = scene(settings["scene"])
    router = Router(selection.bindings[0].label)
    fault = os.environ.get("JIMU_EXECUTION_TEST_FAULT")
    scorer = Propositions([0.8, 0.1, 0.1] if fault == "zero" else [0.8] * 3)
    release, renderer = issue_task_selection(release, selection, [scorer.ready, {}])
    matching = ObjectMatchRenderer()
    slots = graph_bundle().engineering_manifest.graph.bindings
    descriptors = [
        b.model_copy(
            update={
                "io_version": MATCH_VERSION,
                "renderer_ref": matching.revision,
                "implementation_ref": pin("three-state-counted-n06", MATCH_VERSION),
            }
        )
        if b.stage == "n06"
        else b
        for b in slots
        if b.stage not in ("n02", "n05", "hook")
    ]
    descriptors.append(TaskStage1Selection.descriptor(renderer, router.origin))
    condition = ConditionEvaluator()
    config = observation_configuration(release, descriptors, scope, condition)
    if bundle is None:
        bundle = compile_observation_scene(release, descriptors, scope, condition)
    n02 = TaskStage1Selection(
        bundle,
        renderer,
        router,
        scorer,
        physical,
        router_ready=router.ready,
        scorer_ready=scorer.ready,
        scoring_code={},
    ).slot()
    n06 = Stage1ObjectMatcher(Propositions([0.8] * 4), matching, physical)

    class Controlled(Host):
        def install(self):
            return AdapterRegistry(
                "three-state-counted",
                "1",
                [
                    n02
                    if row.stage == "n02"
                    else InstalledSlot(row, n06, matching)
                    if row.stage == "n06"
                    else InstalledSlot(row, condition)
                    if row.stage == "condition"
                    else InstalledSlot(row, self, self if row.renderer_ref else None)
                    for row in descriptors
                ],
            )

        @property
        def revision(self):
            return next(row.renderer_ref for row in descriptors if row.stage == "n04")

        async def observe(self, req):
            body = req.logical.payload
            questions = {
                row.question_index: row for row in body.question_catalog.entries
            }
            results = [
                dict(
                    target_index=t.target_index,
                    question_index=t.question_index,
                    fields=[
                        dict(field_key=f.field_key, status="known", value=True)
                        for f in questions[t.question_index].output_fields
                    ],
                )
                for t in body.tasks
            ]
            return WireReply(
                key=req.key,
                catalog_digest=body.question_catalog.catalog_digest,
                raw_text=json.dumps({"results": results}),
            )

    host = Controlled(bundle)
    if fault == "quality":
        host.override["n01"] = lambda req, _: QualityReply(
            key=req.key,
            quality=ImageQualityAssessment(
                status="rejected",
                reasons=["controlled_quality"],
                width=1,
                height=1,
                usable_area_ratio=0.0,
                blur=0.0,
                occlusion_ratio=0.0,
            ),
        )
    if fault == "failure":
        host.override["n03"] = lambda req, _: AdapterFailure(
            key=req.key,
            failure="unavailable",
            retryable=False,
        )
    registry = AdapterRegistry(
        host.registry.registry_id,
        host.registry.revision,
        [
            InstalledSlot(row.descriptor, Counted(row.adapter), row.renderer)
            if row.descriptor.stage != "condition"
            else row
            for row in host.registry.slots.values()
        ],
    )
    return release, config, bundle, registry


def prepare():
    root = Path(parameters()["output"])
    release, config, bundle, _ = sources(PhysicalArchive(root / "attestation"))
    approval = DeploymentApproval(
        expected_bundle_digest=bundle.bundle_digest, policy_lock=bundle.policy_lock
    )
    for name, value in (
        ("assets", release.assets),
        ("release", release.release),
        ("engineering", config),
        ("approval", approval),
    ):
        (root / (name + ".json")).write_bytes(canonical_bytes(value))


def registry():
    return sources(
        PhysicalArchive(Path(parameters()["output"]) / "binding-attestation")
    )[3]


@contextmanager
def installer(bundle, physical, image):
    if scene(parameters()["scene"])[4].get(image.image_input_digest) != image.image_ref:
        raise ValueError("execution image is outside the approved scene")
    _install_fault(os.environ.get("JIMU_EXECUTION_TEST_FAULT"))
    reconcile = object_matching.reconcile_scores

    def counted(*args, **kwargs):
        with Path(os.environ["JIMU_EXECUTION_TEST_COUNTS"] + ".internal").open(
            "a"
        ) as log:
            log.write("n06_reconcile\n")
        return reconcile(*args, **kwargs)

    object_matching.reconcile_scores = counted
    yield sources(physical, bundle)[3]


if __name__ == "__main__":
    prepare()
