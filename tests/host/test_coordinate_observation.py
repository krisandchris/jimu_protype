"""Exercise guided N04 over HTTP through the normal bound execution graph."""

import asyncio
import base64
import json
from collections import Counter
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Lock, Thread

import pytest

from examples.m3_2_mask.scene import mask_release
from examples.n04_coordinate import mask_coordinate_release, parking_coordinate_release
from jimu.api.feedback import Coverage, ExecutionIndex, IndexedExecution
from jimu.api.operations import PointSettings, PointUpdate, save_point
from jimu.api.prompt_previews import scene_observation_preview
from jimu.api.scenes import bundle_directory
from jimu.compiler import compile_bundle
from jimu.contracts import CompiledBundle, GroundingRow, ImageExecutionInput, WireReply
from jimu.contracts.execution_archive import ImageExecutionArchive
from jimu.contracts.observation_execution import CompactN04RetrySummary
from jimu.contracts.observation_question import COMPACT_OBSERVATION_PROTOCOL
from jimu.control_plane import (
    AssetLibrary,
    DeclarativeSnapshot,
    QuestionDefinition,
    RuleDefinition,
    ScenarioReleaseSpec,
    seal_declaration,
)
from jimu.runtime.adapters import AdapterRegistry, InstalledSlot
from jimu.runtime.disposition import DeploymentPolicies
from jimu_host.coordinate_observation import (
    CoordinateObservationAdapter,
    CoordinateObservationRenderer,
    install_coordinate_observation,
)
from jimu_host.deployment_registry import (
    BuildConfiguration,
    DeploymentApproval,
    DeploymentRegistry,
)
from jimu_host.execution_archive import PersistentExecutionArchive
from jimu_host.execution_tasks import ExecutionTasks
from jimu_host.installation import AdvertisedModel
from jimu_host.observation_renderer import ChatSettings
from jimu_host.physical import PhysicalArchive, PhysicalExchange, byte_digest
from jimu_host.scoped_judgment import ScopedJEVRenderer, ScopedObjectMatchRenderer
from jimu_host.vllm_observation import ChatEndpoint
from tests.api.test_workbench import request as call_workbench
from tests.bundle_samples import engineering_locks
from tests.graph_samples import graph_settings
from tests.host.test_parking_observation import png
from tests.runtime.graph_host import Host, Recorder
from tests.runtime.graph_scenarios import no_observations

MODEL = AdvertisedModel(
    service_version="0.12.1",
    model_id="controlled-vlm",
    model_root="controlled-vlm",
    context_tokens=16384,
)

PROVIDER_DIAGNOSTIC = {
    "error": {
        "code": "review_upstream_busy",
        "message": (
            "Authorization: Bearer sample-secret http://private.invalid /srv/private"
        ),
    },
    "authorization": "sample-secret",
}


class Receiver:
    def __init__(self):
        self.sent = []
        self.completion_order = []
        self.outcomes = Counter()
        self.lock = Lock()
        self.first_waiting = Event()
        self.second_returned = Event()
        self.reverse = False
        self.defect = None
        self.transient = False
        self.http_error = False

    def answer(self, request):
        content = request["messages"][1]["content"]
        tasks = json.loads(content[1]["text"])
        schema = request["structured_outputs"]["json"]["properties"]["results"]
        rows = []
        for definition in schema["prefixItems"]:
            properties = definition["properties"]
            i = properties["i"]["const"]
            rows.append(
                {
                    "i": i,
                    "q": properties["q"]["const"],
                    "evidence": f"visible-pixels-{i}",
                    "answer": "unknown"
                    if i == 6
                    else properties["answer"]["enum"][i % 2],
                }
            )
        first = tasks[0]["i"]
        with self.lock:
            self.sent.append(request)
            self.outcomes[first] += 1
            attempt = self.outcomes[first]
        if self.reverse and first == 1:
            self.first_waiting.set()
            assert self.second_returned.wait(2), "first shard was not overlapped"
        if self.reverse and first == 6:
            assert self.first_waiting.wait(2), "second shard did not overlap first"
        if self.defect and first == 6 and (attempt == 1 or not self.transient):
            self.defect(rows)
        with self.lock:
            self.completion_order.append(first)
        if first == 6:
            self.second_returned.set()
        return {
            "id": f"controlled-{first}-{attempt}",
            "model": MODEL.model_id,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {"content": json.dumps({"results": rows})},
                }
            ],
        }


@pytest.fixture
def receiver():
    receiver = Receiver()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, value, status=200):
            wire = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(wire)))
            self.end_headers()
            self.wfile.write(wire)

        def do_GET(self):
            self.reply(
                {"version": MODEL.service_version}
                if self.path == "/version"
                else {
                    "data": [
                        {
                            "id": MODEL.model_id,
                            "object": "model",
                            "root": MODEL.model_root,
                            "max_model_len": MODEL.context_tokens,
                        }
                    ]
                }
            )

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            answer = receiver.answer(body)
            content = answer["choices"][0]["message"]["content"]
            if receiver.http_error and "controlled-frame-A:4:1" in content:
                self.reply(PROVIDER_DIAGNOSTIC, 503)
            else:
                self.reply(answer)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            yield (
                receiver,
                ChatEndpoint(
                    f"http://127.0.0.1:{server.server_port}/v1/chat/completions",
                    3,
                ),
            )
        finally:
            server.shutdown()
            worker.join()


def coordinate_host(
    tmp_path,
    endpoint,
    *,
    release=None,
    count=6,
    config=None,
    persisted=False,
    object_match=False,
):
    archive = PhysicalArchive(tmp_path / "physical")
    renderer = CoordinateObservationRenderer(
        ChatSettings(model=MODEL.model_id, max_tokens=2048),
        archive,
    )
    slot = install_coordinate_observation(renderer, endpoint, expected_model=MODEL.ref)
    if release is None:
        release, _ = mask_coordinate_release()
    locks = engineering_locks()
    graph = graph_settings(release, manifest=locks).model_dump()
    scorer = ScopedObjectMatchRenderer() if object_match else ScopedJEVRenderer()
    for i, binding in enumerate(graph["bindings"]):
        if binding["stage"] == "n04":
            graph["bindings"][i] = slot.descriptor.model_dump()
        elif binding["stage"] == "n06":
            binding["io_version"] = scorer.io_version
            binding["renderer_ref"] = scorer.revision.model_dump()
    graph["execution_config"].update(
        n04_protocol=COMPACT_OBSERVATION_PROTOCOL,
        **(config or {}),
    )
    lock_data = locks.model_dump()
    for name, key in [
        ("adapter_refs", "adapter_ref"),
        ("renderer_refs", "renderer_ref"),
        ("model_binding_refs", "model_binding_ref"),
    ]:
        refs = {tuple(b[key].values()): b[key] for b in graph["bindings"] if b[key]}
        lock_data[name] = list(refs.values())
    compiled = compile_bundle(
        release.model_dump_json(),
        compiler_version="M3.1/2",
        engineering_manifest=lock_data,
        graph_settings=graph,
    )
    assert compiled.bundle, compiled.errors
    bundle = CompiledBundle.model_validate_json(compiled.bundle.model_dump_json())

    class CoordinateHost(Host):
        io_version = scorer.io_version

        async def invoke(self, req):
            if not object_match:
                return await super().invoke(req)
            body = req.logical.payload
            raw = {
                "protocol_version": body.protocol_version,
                "image_execution_id": body.image_execution_id,
                "request_digest": req.key.logical_request_digest,
                "objects": [
                    {
                        "object_id": obj.object_id,
                        "target_index": obj.target_index,
                        "scores": [
                            {"rule_index": i, "score": 0.91} for i in obj.rule_set_index
                        ],
                    }
                    for obj in body.objects
                ],
            }
            return await self._reply(
                req, WireReply(key=req.key, raw_text=json.dumps(raw))
            )

        @property
        def revision(self):
            return locks.renderer_refs[0]

        def install(self):
            return AdapterRegistry(
                "coordinate-test",
                "1",
                [
                    slot
                    if row.descriptor.stage == "n04"
                    else InstalledSlot(row.descriptor, self, scorer)
                    if row.descriptor.stage == "n06"
                    else row
                    for row in super().install().slots.values()
                ],
            )

    host = CoordinateHost(bundle)
    if persisted:
        library = AssetLibrary(tmp_path / "capabilities.sqlite")
        library.import_json(
            json.dumps([a.model_dump(mode="json") for a in release.assets])
        )
        release_ref = library.publish_json(release.release.model_dump_json())
        ledger = DeploymentRegistry(tmp_path / "deployments.sqlite")
        configuration = BuildConfiguration.model_validate(
            {
                "configuration_id": "coordinate-vlm",
                "version": "1",
                "compiler_version": "M3.1/2",
                "engineering_manifest": lock_data,
                "graph_settings": graph,
            }
        )
        build = ledger.build(library, release_ref, configuration)
        assert build.bundle_digest == bundle.bundle_digest
        receipt = ledger.bind(
            build.build_digest,
            DeploymentApproval(
                expected_bundle_digest=bundle.bundle_digest,
                policy_lock=bundle.policy_lock,
            ),
            host.registry,
            library=library,
        )
        assert receipt.outcome == host.bound
        host.bound = receipt.outcome
        host.bundle = CompiledBundle.model_validate_json(
            ledger.export_bundle(build.build_digest)
        )
    original = png()
    host.image = ImageExecutionInput(
        image_execution_id="coordinate-frame-1",
        image_ref="controlled-original",
        content_base64=base64.b64encode(original).decode(),
        image_input_digest=byte_digest(original),
    )

    def multiple_objects(request, reply):
        subject = request.logical.payload.matched.matches[0].subject_refs[0]
        rows = [
            GroundingRow(
                target_ref_index=index * 7,
                target_instance_id=f"O{index}",
                target_kind="OBJECT",
                subject_ref=subject,
                bbox=[max(0, index - 1), 0, 20 + max(0, index - 1), 10],
                member_target_ids=[],
                visual_anchor=f"target-{index}",
                source_ref=f"source-{index}",
            )
            for index in reversed(range(count))
        ]
        return reply.model_copy(
            update={"grounding": reply.grounding.model_copy(update={"rows": rows})}
        )

    host.override["n03"] = multiple_objects
    return host, release, archive


def combined_coordinate_release():
    mask, _ = mask_coordinate_release()
    parking, _ = parking_coordinate_release()
    mask_rule = next(row for row in mask.assets if isinstance(row, RuleDefinition))
    duplicate = seal_declaration(
        RuleDefinition,
        mask_rule.model_dump(exclude={"content_hash"})
        | {"rule_id": "mask_overlap", "category_id": "mask_overlap"},
    )
    categories = [
        *mask.release.categories,
        *parking.release.categories,
        {"category_id": duplicate.category_id, "rule_ref": duplicate.asset_ref},
    ]
    release = seal_declaration(
        ScenarioReleaseSpec,
        mask.release.model_dump(exclude={"content_hash"})
        | {
            "scenario_id": "mask_parking_coordinate_demo",
            "subject_refs": [*mask.release.subject_refs, *parking.release.subject_refs],
            "question_refs": [
                *mask.release.question_refs,
                *parking.release.question_refs,
            ],
            "categories": categories,
            "active_category_ids": [
                *mask.release.active_category_ids,
                *parking.release.active_category_ids,
                duplicate.category_id,
            ],
        },
    )
    return DeclarativeSnapshot(
        release=release,
        assets=[
            *mask.assets,
            *(
                asset
                for asset in parking.assets
                if asset.asset_ref
                in {
                    *parking.release.subject_refs,
                    *parking.release.question_refs,
                    *(row.rule_ref for row in parking.release.categories),
                }
            ),
            duplicate,
        ],
    )


def test_compiled_simulation_assigns_exact_questions_and_orders_ties(
    tmp_path, receiver, monkeypatch
):
    server, endpoint = receiver
    host, release, _ = coordinate_host(
        tmp_path,
        endpoint,
        release=combined_coordinate_release(),
        persisted=True,
        config={"max_targets_per_shard": 3},
    )
    db_path = tmp_path / "capabilities.sqlite"
    monkeypatch.setenv("JIMU_ASSET_DB", str(db_path))
    directory = bundle_directory(AssetLibrary(db_path), release.release.asset_ref)
    directory.mkdir(parents=True)
    (directory / (host.bundle.bundle_digest[7:] + ".json")).write_text(
        host.bundle.model_dump_json(),
        encoding="utf-8",
    )
    subjects = {ref.asset_id: ref.model_dump() for ref in release.release.subject_refs}
    inputs = [
        ("b-person", "person", [40, 20, 50, 30]),
        ("a-person", "person", [40, 20, 50, 30]),
        ("c-person", "person", [0, 20, 10, 30]),
        ("vehicle", "non_motor_vehicle", [60, 0, 80, 10]),
    ]
    scope = {
        "release_ref": release.release.asset_ref.model_dump(),
        "bundle_digest": host.bundle.bundle_digest,
    }
    assumed = [
        {"target_instance_id": id_, "subject_ref": subjects[subject], "bbox": bbox}
        for id_, subject, bbox in inputs
    ]

    def simulate(targets):
        return call_workbench(
            "scenes/observation-simulation",
            scope | {"assumptions": {"width": 100, "height": 100, "targets": targets}},
        )

    response = simulate(assumed)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["source"] == "assumed_targets" and result["status"] == "planned"
    assert result["bundle_digest"] == host.bundle.bundle_digest
    assert result["max_targets_per_shard"] == 3
    questions = host.bundle.n04_plan.question_catalog.coordinate_questions()
    assigned = []
    for shard in result["shards"]:
        wire = json.loads(shard["task_text"])
        assert all(list(row) == ["i", "box", "q"] for row in wire)
        for owner, task in zip(shard["mapping"]["owners"], wire, strict=True):
            assert task["q"] == owner["q"] and task["i"] == owner["i"]
            assigned.append(
                (
                    owner["target_instance_id"],
                    owner["i"],
                    owner["box"],
                    [questions[key].ref.asset_id for key in owner["q"]],
                )
            )
    mask = [
        "person_mask_observation_face_assessable",
        "person_mask_observation_mask_absent",
    ]
    assert assigned == [
        (
            "vehicle",
            1,
            [600, 0, 800, 100],
            [
                "parked_bicycle_geometry_outside_marked_bay",
                "parked_bicycle_geometry_wheel_on_tactile_paving",
            ],
        ),
        ("c-person", 2, [0, 200, 100, 300], mask),
        ("a-person", 3, [400, 200, 500, 300], mask),
        ("b-person", 4, [400, 200, 500, 300], mask),
    ]
    assert [len(shard["mapping"]["owners"]) for shard in result["shards"]] == [3, 1]
    assert simulate([]).json()["status"] == "zero_tasks"
    assert simulate([assumed[0] | {"bbox": [0, 0, 101, 100]}]).status_code == 422
    assert not server.sent and not (tmp_path / "executions").exists()


@pytest.mark.parametrize(
    ("compiler_version", "expected"),
    [("M2.2/1", "configuration_missing"), ("M3.1/2", "legacy_protocol")],
)
def test_compiled_simulation_requires_coordinate_configuration(
    tmp_path, monkeypatch, compiler_version, expected
):
    release, _ = mask_release()
    db_path = tmp_path / "capabilities.sqlite"
    monkeypatch.setenv("JIMU_ASSET_DB", str(db_path))
    library = AssetLibrary(db_path)
    library.import_json(json.dumps([a.model_dump(mode="json") for a in release.assets]))
    ref = library.publish_json(release.release.model_dump_json())
    locks = engineering_locks()
    bundle = compile_bundle(
        release.model_dump_json(),
        compiler_version=compiler_version,
        engineering_manifest=locks,
        graph_settings=graph_settings(release, manifest=locks)
        if compiler_version == "M3.1/2"
        else None,
    ).bundle
    assert bundle is not None
    directory = bundle_directory(library, ref)
    directory.mkdir(parents=True)
    (directory / (bundle.bundle_digest[7:] + ".json")).write_text(
        bundle.model_dump_json(),
        encoding="utf-8",
    )
    response = call_workbench(
        "scenes/observation-simulation",
        {
            "release_ref": ref.model_dump(),
            "bundle_digest": bundle.bundle_digest,
            "assumptions": {"width": 100, "height": 100, "targets": []},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == expected
    assert response.json()["shards"] == []


def public_coordinate_demo(root, server, endpoint, *, distinct_routes=False):
    host, release, _ = coordinate_host(
        root,
        endpoint,
        release=combined_coordinate_release(),
        persisted=True,
        config={"max_targets_per_shard": 3},
    )
    registry = host.registry
    slot = registry.slots["n04", "n04"]
    subjects = {ref.asset_id: ref for ref in release.release.subject_refs}
    deployment = host.bound.deployment_digest
    images = {"A": png(), "B": png(641, 480)}
    image_a = base64.b64encode(images["A"]).decode()
    started_a = Event()
    finished_b = Event()
    order = []
    requests = {}
    prior = server.answer

    def answer(request):
        attachment, tasks = request["messages"][1]["content"]
        frame = "A" if attachment["image_url"]["url"].endswith(image_a) else "B"
        first = json.loads(tasks["text"])[0]["i"]
        with server.lock:
            count = len(requests.setdefault((frame, first), [])) + 1
            requests[frame, first].append(request)
        result = prior(request)
        if (frame, first) == ("A", 1):
            started_a.set()
            assert finished_b.wait(5), "frame B did not finish before the first A shard"
        if (frame, first) == ("B", 1):
            assert started_a.wait(5), "frame A did not overlap frame B"
        content = json.loads(result["choices"][0]["message"]["content"])
        schema = request["structured_outputs"]["json"]["properties"]["results"]
        for row, shape in zip(content["results"], schema["prefixItems"], strict=True):
            row["evidence"] = f"controlled-frame-{frame}:{first}:{count}"
            if frame == "B":
                row["answer"] = shape["properties"]["answer"]["enum"][1 - row["i"] % 2]
        if (frame, first, count) == ("A", 4, 1):
            content["results"].reverse()
        result["choices"][0]["message"]["content"] = json.dumps(content)
        order.append((frame, first, count))
        if (frame, first) == ("B", 1):
            finished_b.set()
        return result

    def ground(req, reply):
        frame = req.key.image_execution_id[-1]
        rows = [
            GroundingRow(
                target_ref_index=index,
                target_instance_id=f"{name}-{frame}",
                target_kind="OBJECT",
                subject_ref=subjects[subject],
                bbox=box,
                member_target_ids=[],
                visual_anchor=f"controlled-{name}",
                source_ref=f"controlled-{name}",
            )
            for index, (name, subject, box) in enumerate(
                [
                    ("vehicle", "non_motor_vehicle", [140, 290, 400, 420]),
                    ("person-3", "person", [440, 60, 500, 170]),
                    ("person-2", "person", [240, 60, 305, 170]),
                    ("person-1", "person", [20, 60, 85, 170]),
                ]
            )
        ]
        return reply.model_copy(
            update={"grounding": reply.grounding.model_copy(update={"rows": rows})}
        )

    server.answer = answer
    host.override["n03"] = ground
    if distinct_routes:

        def select(req, reply):
            matches = reply.matched.matches
            ordered = sorted(matches, key=lambda row: row.rule_ref.asset_id)
            person = [row for row in ordered if subjects["person"] in row.subject_refs]
            vehicle = [
                row
                for row in ordered
                if subjects["non_motor_vehicle"] in row.subject_refs
            ]
            index = 0 if req.key.image_execution_id.endswith("A") else 1
            return reply.model_copy(
                update={
                    "matched": type(reply.matched)(
                        matches=[person[index], vehicle[index]],
                    )
                }
            )

        host.override["n02"] = select
    tasks = ExecutionTasks(root / "executions")
    ledger = DeploymentRegistry(root / "deployments.sqlite")

    @contextmanager
    def install(_bundle, archive, _image):
        renderer = CoordinateObservationRenderer(slot.renderer.settings, archive)
        adapter = CoordinateObservationAdapter(renderer, endpoint)
        yield AdapterRegistry(
            registry.registry_id,
            registry.revision,
            [
                replace(slot, adapter=adapter, renderer=renderer)
                if row is slot
                else row
                for row in registry.slots.values()
            ],
        )
        adapter._pool.shutdown()

    async def run(frame):
        return await tasks.run(
            ledger,
            install,
            deployment_digest=deployment,
            execution_id=f"controlled-{frame}",
            image=images[frame],
            image_ref=f"controlled-{frame}",
        )

    async def both():
        return await asyncio.gather(run("A"), run("B"))

    results = asyncio.run(both())
    directory = bundle_directory(
        AssetLibrary(root / "capabilities.sqlite"), release.release.asset_ref
    )
    directory.mkdir(parents=True, exist_ok=True)
    (directory / (host.bundle.bundle_digest[7:] + ".json")).write_text(
        host.bundle.model_dump_json(),
        encoding="utf-8",
    )
    return host, release, tasks, images, requests, order, results


def test_feedback_distinguishes_same_count_routing_across_real_frames(
    tmp_path,
    receiver,
    monkeypatch,
):
    host, _, tasks, _, requests, _, (a, b) = public_coordinate_demo(
        tmp_path, *receiver, distinct_routes=True
    )
    point = configure_coordinate_feedback(tmp_path, host, tasks, monkeypatch)
    response = call_workbench(
        "operations/feedback", {"deployment_digest": point["deployment_digest"]}
    )
    assert response.status_code == 200, response.text
    row = response.json()["points"][0]
    assert row["status"] == "partial"
    assert row["unverifiable_ids"] == ["missing"]
    frames = {frame["execution_id"]: frame["routing"] for frame in row["records"]}
    first, second = (frames[f"controlled-{frame}"] for frame in "AB")
    assert first["matched_rules"] == second["matched_rules"] == 2
    assert (
        first["routed_subject_assignments"] == second["routed_subject_assignments"] == 2
    )
    for view, result in ((first, a), (second, b)):
        assert (
            view["matches"] == result.archive.matched.model_dump(mode="json")["matches"]
        )
    assert first["matches"] != second["matches"]
    assert (
        requests["A", 4][-1]["messages"][1]["content"][1]
        != (requests["B", 4][-1]["messages"][1]["content"][1])
    )


def configure_coordinate_feedback(tmp_path, host, tasks, monkeypatch):
    deployment = host.bound.deployment_digest
    monkeypatch.setenv("JIMU_DEPLOYMENT_DB", str(tmp_path / "deployments.sqlite"))
    monkeypatch.setenv("JIMU_ASSET_DB", str(tmp_path / "capabilities.sqlite"))
    policy_db = tmp_path / "policy.sqlite"
    policy = DeploymentPolicies(policy_db).register(
        host.bound, host.bundle, "manual_review"
    )
    monkeypatch.setenv("JIMU_POLICY_DB", str(policy_db))
    monkeypatch.setenv("JIMU_OPERATIONS_DB", str(tmp_path / "points.sqlite"))
    monkeypatch.setenv("JIMU_EXECUTION_ARCHIVE", str(tasks.root))
    point = {"deployment_digest": deployment, "project": "controlled", "point": "n04"}
    save_point(
        PointUpdate(
            expected_revision=0,
            settings=PointSettings(
                **point,
                policy_digest=policy.policy_digest,
                schedule="UTC all day",
                alert_level="low",
                desired_unknown_policy="manual_review",
            ),
        )
    )
    index_path = tmp_path / "index.json"
    now = datetime.now(UTC)
    index_path.write_text(
        ExecutionIndex(
            source="controlled HTTP",
            origin="controlled",
            coverage=[
                Coverage(
                    **point, start=now - timedelta(days=8), end=now + timedelta(days=1)
                )
            ],
            events=[
                IndexedExecution(**point, execution_id=name, occurred_at=now)
                for name in ("controlled-A", "controlled-B", "missing")
            ],
        ).model_dump_json()
    )
    monkeypatch.setenv("JIMU_EXECUTION_INDEX", str(index_path))

    return point


@pytest.mark.parametrize("http_error", [False, True], ids=["bad-wire", "http503"])
def test_public_coordinate_frames_and_scoped_physical_readback(
    tmp_path, receiver, monkeypatch, http_error
):
    receiver[0].http_error = http_error
    host, release, tasks, images, requests, order, results = public_coordinate_demo(
        tmp_path, *receiver
    )
    assert order.index(("B", 1, 1)) < order.index(("A", 1, 1))
    assert results[0].execution_outcome == results[1].execution_outcome == "evaluated"
    assert len(requests["A", 4]) == 2
    prefix = scene_observation_preview(release, host.bundle).text
    assert all(
        row["messages"][0]["content"].encode() == prefix.encode()
        for rows in requests.values()
        for row in rows
    )
    assert (
        requests["A", 1][0]["messages"][1]["content"][1]
        == requests["B", 1][0]["messages"][1]["content"][1]
    )
    point = configure_coordinate_feedback(tmp_path, host, tasks, monkeypatch)
    question_ref = host.bundle.n04_plan.question_catalog.entries[0].question_ref
    question_sources = call_workbench(
        "capabilities/n04/archive-sources", {"ref": question_ref.model_dump()}
    )
    assert question_sources.status_code == 200, question_sources.text
    source = question_sources.json()["sources"][0]
    scope = point | {
        "question_ref": question_ref.model_dump(),
        "binding_attempt": source["binding_attempt"],
    }
    frames = call_workbench("capabilities/n04/frames", scope)
    assert frames.status_code == 200, frames.text
    assert {row["execution_id"] for row in frames.json()["frames"]} == {
        "controlled-A",
        "controlled-B",
        "missing",
    }
    routing = call_workbench(
        "operations/feedback", {"deployment_digest": scope["deployment_digest"]}
    )
    assert routing.status_code == 200, routing.text
    assert {
        row["execution_id"]: row["routing"]["matched_rules"]
        for row in routing.json()["points"][0]["records"]
    } == {
        f"controlled-{frame}": len(result.archive.matched.matches)
        for frame, result in zip("AB", results, strict=True)
    }
    a, b = (result.archive.n04 for result in results)
    assert isinstance(a, CompactN04RetrySummary) and isinstance(
        b, CompactN04RetrySummary
    )
    assert a.final_attempt_id != b.final_attempt_id
    assert all(
        f1.fact_ref.question_ref == f2.fact_ref.question_ref
        and f1.value != f2.value
        and f1.fact_id != f2.fact_id
        for f1, f2 in zip(a.final_facts, b.final_facts, strict=True)
    )

    def scoped(frame, **changes):
        return call_workbench(
            "operations/feedback/n04",
            (point | {"execution_id": f"controlled-{frame}"} | changes),
        )

    first_archive = None
    failed_archive = None
    success_retry = None
    other_frame_retry = None
    for frame, result in zip("AB", results, strict=True):
        summary = result.archive.n04
        assert isinstance(summary, CompactN04RetrySummary)
        plan, quality = result.archive.plan, result.archive.quality
        simulated = call_workbench(
            "scenes/observation-simulation",
            {
                "release_ref": release.release.asset_ref.model_dump(),
                "bundle_digest": host.bundle.bundle_digest,
                "include_input": True,
                "assumptions": {
                    "width": quality.width,
                    "height": quality.height,
                    "targets": [
                        row.model_dump(
                            include={
                                "target_instance_id",
                                "subject_ref",
                                "target_kind",
                                "bbox",
                            }
                        )
                        for row in plan.grounding_catalog.rows
                    ],
                },
            },
        )
        assert simulated.status_code == 200, simulated.text
        assert [row["task_text"] for row in simulated.json()["shards"]] == [
            requests[frame, i][-1]["messages"][1]["content"][1]["text"] for i in (1, 4)
        ]
        for shard, first in zip(simulated.json()["shards"], (1, 4), strict=True):
            actual = requests[frame, first][-1]
            simulated_input = shard["model_input"]
            assert simulated_input["structured_outputs"] == actual["structured_outputs"]
            assert simulated_input["messages"][0] == actual["messages"][0]
            assert [row["role"] for row in simulated_input["messages"]] == [
                "system",
                "user",
            ]
            assert simulated_input["messages"][1]["content"] == [
                {"type": "image_url", "image_url": {"url": None}},
                actual["messages"][1]["content"][1],
            ]
        assert len(summary.final_facts) == 8
        assert all(
            f.fact_ref.image_execution_id == f"controlled-{frame}"
            for f in summary.final_facts
        )
        assert {f.fact_ref.target_instance_id for f in summary.final_facts} == {
            f"{key}-{frame}" for key in ("person-1", "person-2", "person-3", "vehicle")
        }
        view = scoped(frame)
        assert view.status_code == 200, view.text
        rows = view.json()["attempts"]
        expected = (
            [
                (0, 1, None),
                (1, 1, "request_failed" if http_error else "INVALID_OBSERVATION_WIRE"),
                (1, 2, None),
            ]
            if frame == "A"
            else [(0, 1, None), (1, 1, None)]
        )
        assert [
            (row["shard"], row["attempt"], row["issue"]) for row in rows
        ] == expected
        for row in rows:
            detail = scoped(frame, attempt=row["archive_id"]).json()["detail"]
            question_reply = call_workbench(
                "capabilities/n04/archive",
                scope
                | {
                    "execution_id": f"controlled-{frame}",
                    "attempt": row["archive_id"],
                },
            )
            assert question_reply.status_code == 200, question_reply.text
            selected = question_reply.json()
            assert selected["archive"]["detail"] == detail
            assert (
                detail["questions"][selected["short_key"]]["ref"]
                == scope["question_ref"]
            )
            assert detail["image_digest"] == byte_digest(images[frame])
            assert base64.b64decode(detail["image"].split(",", 1)[1]) == images[frame]
            assert (
                detail["fixed_instructions"] + "\n" + detail["question_catalog"]
                == prefix
            )
            first = 1 if row["shard"] == 0 else 4
            sent = requests[frame, first][row["attempt"] - 1]
            archived = detail["request"]
            assert archived["structured_outputs"] == sent["structured_outputs"]
            assert archived["messages"][0] == sent["messages"][0]
            assert archived["messages"][1]["role"] == sent["messages"][1]["role"]
            assert archived["messages"][1]["content"] == [
                {"attachment_digest": byte_digest(images[frame]), "type": "image_url"},
                sent["messages"][1]["content"][1],
            ]
            assert (
                base64.b64decode(
                    sent["messages"][1]["content"][0]["image_url"]["url"].split(",", 1)[
                        1
                    ]
                )
                == images[frame]
            )
            assert (
                detail["shard_tasks"]
                == requests[frame, first][row["attempt"] - 1]["messages"][1]["content"][
                    1
                ]["text"]
            )
            assert detail["response_status"] == "displayable"
            if row["issue"] == "request_failed":
                assert row["http_status"] == 503
                assert row["invocation_status"] == "request_failed"
                assert row["reconciliation_status"] == "unavailable"
                assert detail["response_text"] is None
                assert detail["response_error_code"] == "review_upstream_busy"
                assert detail["response_error_description"]
                for hidden in ("sample-secret", "private.invalid", "/srv/private"):
                    assert hidden not in json.dumps(detail)
                failed_archive = row
            else:
                assert row["http_status"] == 200
                status = (
                    ("parse_failed", "reconciliation_failed")
                    if row["issue"]
                    else ("succeeded", "completed")
                )
                assert (
                    row["invocation_status"],
                    row["reconciliation_status"],
                ) == status
                assert (
                    f"controlled-frame-{frame}:{first}:{row['attempt']}"
                    in detail["response_text"]
                )
            assert all(
                owner["target_instance_id"].endswith(frame)
                for owner in detail["targets"]
            )
        if frame == "A":
            first_archive = rows[0]
            success_retry = rows[-1]
        else:
            other_frame_retry = rows[-1]
            assert scoped(frame, attempt=first_archive["archive_id"]).status_code == 404
            rejected = call_workbench(
                "capabilities/n04/archive",
                scope
                | {
                    "execution_id": "controlled-B",
                    "attempt": first_archive["archive_id"],
                },
            )
            assert rejected.status_code == 404
    rejected = call_workbench(
        "capabilities/n04/archive",
        scope
        | {
            "execution_id": "controlled-A",
            "question_ref": scope["question_ref"] | {"version": "other-version"},
        },
    )
    assert rejected.status_code == 404
    assert scoped("A", point="other-point").status_code == 404
    assert scoped("A", execution_id="not-indexed").status_code == 404
    assert scoped("A", execution_id="missing").json()["status"] == "missing"
    storage = PersistentExecutionArchive(tasks.root, "controlled-A")
    (storage.physical.root / "blobs" / first_archive["request_digest"][7:]).unlink()
    partial = scoped("A", attempt=first_archive["archive_id"]).json()["detail"]
    assert partial["unavailable"] == ["request"]
    assert partial["request"] is None and partial["response_text"] and partial["image"]
    if http_error:
        assert failed_archive is not None
        assert success_retry is not None and other_frame_retry is not None
        retry_id = success_retry["archive_id"]
        complete = scoped("A", attempt=retry_id).json()
        intact = complete["detail"]
        original = storage.physical.root / "blobs" / intact["image_digest"][7:]
        source_image = original.read_bytes()
        original.unlink()
        try:
            isolated = scoped("A", attempt=retry_id)
            assert isolated.status_code == 200, isolated.text
            assert isolated.json() == complete | {
                "detail": intact | {"image": None, "unavailable": ["image"]}
            }
            with pytest.raises(FileNotFoundError):
                asyncio.run(tasks.show("controlled-A"))
            with pytest.raises(FileNotFoundError):
                asyncio.run(
                    tasks.run(
                        tmp_path / "deployments.sqlite",
                        lambda *_: pytest.fail(
                            "completed execution must not be dispatched"
                        ),
                        deployment_digest=point["deployment_digest"],
                        execution_id="controlled-A",
                        image=source_image,
                        image_ref="controlled-A",
                    )
                )
        finally:
            original.write_bytes(source_image)

        reply_path = (
            storage.physical.root / "blobs" / success_retry["response_digest"][7:]
        )
        reply_bytes = reply_path.read_bytes()
        reply_path.unlink()
        try:
            for status in ("missing", "unverifiable"):
                partial_retry = scoped("A", attempt=retry_id).json()
                assert partial_retry["attempts"] == complete["attempts"]
                assert partial_retry["detail"] == intact | {
                    "response_text": None,
                    "response_status": status,
                    "unavailable": ["response"],
                }
                reply_path.write_bytes(b'{"error":{"code":"service_unavailable"}}')
        finally:
            reply_path.write_bytes(reply_bytes)

        # Even when a substituted physical response has a valid blob digest,
        # its model reply must match the exact attempt in the sealed summary.
        other = PersistentExecutionArchive(tasks.root, "controlled-B")
        dispatch = storage.physical.root / "dispatches" / retry_id[7:]
        recorded = dispatch.read_bytes()
        foreign_ref = other_frame_retry["response_digest"]
        assert storage.physical.put(other.physical.read(foreign_ref)) == foreign_ref
        try:
            for swapped_ref in (failed_archive["response_digest"], foreign_ref):
                dispatch.write_text(
                    json.dumps(json.loads(recorded) | {"response_digest": swapped_ref})
                )
                foreign = scoped("A", attempt=retry_id).json()["detail"]
                assert foreign["response_status"] == "unverifiable"
                assert foreign["response_text"] is None
        finally:
            dispatch.write_bytes(recorded)

        # A correctly hashed completion from another frame cannot prove A.
        with other.transaction() as db:
            wrong_completion = other.read_row(db, "complete")
        assert wrong_completion is not None
        with storage.transaction(write=True) as db:
            original_completion = storage.read_row(db, "complete")
            db.execute(
                "UPDATE records SET body=? WHERE kind='complete'", (wrong_completion,)
            )
        try:
            assert scoped("A", attempt=retry_id).status_code == 503
        finally:
            with storage.transaction(write=True) as db:
                db.execute(
                    "UPDATE records SET body=? WHERE kind='complete'",
                    (original_completion,),
                )

        ref = failed_archive["response_digest"]
        assert json.loads(storage.physical.read(ref)) == PROVIDER_DIAGNOSTIC
        path = storage.physical.root / "blobs" / ref[7:]
        path.unlink()
        missing = scoped("A", attempt=failed_archive["archive_id"]).json()["detail"]
        assert missing["response_status"] == "missing"
        assert missing["response_error_code"] is None and missing["image"]
        path.write_bytes(b'{"error":{"code":"service_unavailable"}}')
        corrupt = scoped("A", attempt=failed_archive["archive_id"]).json()["detail"]
        assert corrupt["response_status"] == "unverifiable"
        assert corrupt["response_error_code"] is None and corrupt["image"]


def test_real_http_shards_out_of_order_and_prefix_across_frames(
    tmp_path, receiver, monkeypatch
):
    server, endpoint = receiver
    server.reverse = True
    host, release, archive = coordinate_host(tmp_path, endpoint, persisted=True)
    host.archive = PersistentExecutionArchive(
        tmp_path / "executions", host.image.image_execution_id
    )
    result = asyncio.run(host.run())
    assert result.execution_outcome == "evaluated", result
    assert server.completion_order == [6, 1]
    assert host.calls["n06"] == 1 and len(result.comparisons) == 6
    summary = result.archive.n04
    assert isinstance(summary, CompactN04RetrySummary)
    assert [
        [owner.target_instance_id for owner in shard.shard.owners]
        for shard in summary.shards
    ] == [
        ["O0", "O1", "O2", "O3", "O4"],
        ["O5"],
    ]
    assert len(summary.final_facts) == 12
    assert [f.status for f in summary.final_facts[-2:]] == ["UNKNOWN", "UNKNOWN"]
    assert all(f.fact_ref.target_instance_id == "O5" for f in summary.final_facts[-2:])
    assert all(f.execution_ref == summary.final_attempt_id for f in summary.final_facts)
    req = next(req.logical.payload for req in host.requests if req.key.stage == "n06")
    assert {f.fact_id: f for f in req.facts} == {
        f.fact_id: f for f in summary.final_facts
    }
    assert asyncio.run(host.archive.delivered(host.image.image_execution_id)) == result
    assert len(list((archive.root / "dispatches").iterdir())) == 2
    db_path = tmp_path / "capabilities.sqlite"
    monkeypatch.setenv("JIMU_ASSET_DB", str(db_path))
    directory = bundle_directory(AssetLibrary(db_path), release.release.asset_ref)
    directory.mkdir(parents=True)
    (directory / (host.bundle.bundle_digest[7:] + ".json")).write_text(
        host.bundle.model_dump_json(),
        encoding="utf-8",
    )
    preview = call_workbench(
        "scenes/compiled-preview",
        {
            "release_ref": release.release.asset_ref.model_dump(),
            "bundle_digest": host.bundle.bundle_digest,
        },
    )
    assert preview.status_code == 200, preview.text
    projected = preview.json()["observation"]
    assert [row["question_ref"] for row in projected["question_groups"]] == [
        row.question_ref.model_dump()
        for row in host.bundle.n04_plan.question_catalog.entries
    ]
    prefix = projected["text"]
    assert prefix == scene_observation_preview(release, host.bundle).text
    for wire in server.sent:
        assert list(wire) == [
            "model",
            "max_tokens",
            "temperature",
            "chat_template_kwargs",
            "messages",
            "structured_outputs",
        ]
        assert wire["messages"][0] == {"role": "system", "content": prefix}
        task_text = wire["messages"][1]["content"]
        attachment, text = task_text
        assert (
            base64.b64decode(attachment["image_url"]["url"].split(",", 1)[1]) == png()
        )
        tasks = json.loads(text["text"])
        assert all(
            list(task) == ["i", "box", "q"] and len(task["q"]) == 2 for task in tasks
        )
        result_schema = wire["structured_outputs"]["json"]["properties"]["results"]
        assert result_schema["minItems"] == result_schema["maxItems"] == 2 * len(tasks)
        assert result_schema["items"] is False
        assert [
            (r["properties"]["i"]["const"], r["properties"]["q"]["const"])
            for r in result_schema["prefixItems"]
        ] == [(task["i"], q) for task in tasks for q in task["q"]]
        assert all(not r["additionalProperties"] for r in result_schema["prefixItems"])
        directory = json.loads(prefix.split("\n", 1)[1])
        assert list(directory) == sorted(directory)
        assert all(
            list(question) == ["target", "output"] for question in directory.values()
        )
        assert not any(q.asset_ref.asset_id in prefix for q in release.assets)

    server.reverse = False
    host.image = host.image.model_copy(
        update={"image_execution_id": "coordinate-frame-2"}
    )
    host.archive = PersistentExecutionArchive(
        tmp_path / "executions", host.image.image_execution_id
    )
    other = asyncio.run(host.run()).archive.n04
    assert other.final_attempt_id != summary.final_attempt_id
    assert {f.fact_id for f in other.final_facts}.isdisjoint(
        f.fact_id for f in summary.final_facts
    )
    assert all(
        wire["messages"][0]["content"].encode() == prefix.encode()
        for wire in server.sent
    )
    exchanges = [
        PhysicalExchange.model_validate_json(path.read_bytes())
        for path in (archive.root / "dispatches").iterdir()
    ]
    assert len(exchanges) == 4
    assert {row.key.image_execution_id for row in exchanges} == {
        "coordinate-frame-1",
        "coordinate-frame-2",
    }
    assert all(row.attachment_digests == [byte_digest(png())] for row in exchanges)


@pytest.mark.parametrize("transient", [True, False])
@pytest.mark.parametrize("defect", ["missing", "invisible"])
def test_invalid_shard_retries_or_blocks_entire_frame(
    tmp_path, receiver, transient, defect
):
    server, endpoint = receiver
    server.transient = transient
    if defect == "invisible":

        def hide_evidence(rows):
            rows[0]["evidence"] = "\u200b"

        server.defect = hide_evidence
    else:
        server.defect = lambda rows: rows.pop()
    host, _, _ = coordinate_host(tmp_path, endpoint, persisted=True)
    result = asyncio.run(host.run())
    summary = result.archive.n04
    assert isinstance(summary, CompactN04RetrySummary)
    assert server.outcomes == {1: 1, 6: 2}
    one, two = summary.shards[1].attempts
    assert one.issue == "INVALID_OBSERVATION_WIRE" and one.raw_response_ref
    assert summary.shards[0].attempts[0].issue is None
    if defect == "invisible":
        raw = json.loads(host.archive.get_wire(one.raw_response_ref))
        assert raw["results"][0]["evidence"] == "\u200b"
    assert one.attempt_id != two.attempt_id
    assert one.logical_request_digest == two.logical_request_digest
    if transient:
        assert result.execution_outcome == "evaluated" and host.calls["n06"] == 1
        assert two.issue is None and len(summary.final_facts) == 12
    else:
        assert two.issue == "INVALID_OBSERVATION_WIRE"
        assert result.failure_code == "n04_reconciliation_failed"
        assert result.retry_exhausted and summary.final_facts == []
        assert (
            result.archive.n06 is None
            and not host.calls["n06"]
            and not host.archive.staged
        )


def test_scene_directory_includes_inactive_frame_questions_and_replays(
    tmp_path, receiver
):
    server, endpoint = receiver
    release, _ = parking_coordinate_release()
    host, _, live_archive = coordinate_host(
        tmp_path,
        endpoint,
        release=release,
        count=5,
        config={"max_targets_per_shard": 2},
    )
    host.override["n02"] = lambda _, reply: reply.model_copy(
        update={
            "matched": reply.matched.model_copy(
                update={"matches": [reply.matched.matches[0]]}
            ),
        }
    )
    live = asyncio.run(host.run())
    assert live.execution_outcome == "evaluated", live
    assert dict(server.outcomes) == {1: 1, 3: 1, 5: 1}
    for request in server.sent:
        catalog = json.loads(request["messages"][0]["content"].split("\n", 1)[1])
        tasks = json.loads(request["messages"][1]["content"][1]["text"])
        assert len(catalog) == 2 and all(len(row["q"]) == 1 for row in tasks)
    prior = host.registry.slots["n04", "n04"]
    replay_archive = PhysicalArchive(tmp_path / "replay")
    renderer = CoordinateObservationRenderer(prior.renderer.settings, replay_archive)
    replay_slot = InstalledSlot(
        prior.descriptor,
        CoordinateObservationAdapter(renderer, live_archive),
        renderer,
    )
    host.registry = AdapterRegistry(
        "coordinate-test",
        "1",
        [
            replay_slot if row.descriptor.stage == "n04" else row
            for row in host.registry.slots.values()
        ],
    )
    host.archive = Recorder()
    replay = asyncio.run(host.run())
    assert replay.archive.n04 == live.archive.n04
    assert len(server.sent) == 3
    for path in (replay_archive.root / "dispatches").iterdir():
        row = PhysicalExchange.model_validate_json(path.read_bytes())
        assert row.origin == "replay"
        assert replay_archive.read(row.request_digest) == live_archive.read(
            live_archive.lookup(row.key).request_digest
        )


def with_global_release(*, only_global):
    original, _ = mask_coordinate_release()
    before = next(
        asset for asset in original.assets if isinstance(asset, RuleDefinition)
    )
    rule = seal_declaration(
        RuleDefinition,
        before.model_dump(exclude={"content_hash"})
        | {
            "target_kinds": ["OBJECT", "OBJECT_GROUP"],
            "question_dependencies": [
                dep.model_dump()
                | {
                    "target_scope": "GLOBAL"
                    if only_global
                    or dep.question_ref.asset_id.endswith("face_assessable")
                    else "BOTH",
                }
                for dep in before.question_dependencies
            ],
        },
    )
    release = seal_declaration(
        ScenarioReleaseSpec,
        original.release.model_dump(exclude={"content_hash"})
        | {
            "categories": [
                {"category_id": rule.category_id, "rule_ref": rule.asset_ref}
            ],
        },
    )
    return DeclarativeSnapshot(
        release=release,
        assets=[rule if asset is before else asset for asset in original.assets],
    )


@pytest.mark.parametrize("only_global", [False, True])
def test_global_is_one_fact_per_question_and_group_uses_one_union_box(
    tmp_path,
    receiver,
    only_global,
):
    server, endpoint = receiver
    host, _, _ = coordinate_host(
        tmp_path,
        endpoint,
        release=with_global_release(only_global=only_global),
        count=2,
    )
    base_ground = host.override["n03"]

    def group(request, reply):
        grounded = base_ground(request, reply)
        rows = grounded.grounding.rows
        group = GroundingRow(
            target_ref_index=19,
            target_instance_id="G",
            target_kind="OBJECT_GROUP",
            subject_ref=rows[0].subject_ref,
            bbox=None,
            member_target_ids=["O0", "O1"],
            visual_anchor="region:G",
            source_ref="ground:group",
        )
        return grounded.model_copy(
            update={
                "grounding": grounded.grounding.model_copy(
                    update={"rows": [*rows, group]},
                )
            }
        )

    host.override["n03"] = group

    def cite_global(request, reply):
        context = request.logical.payload.context
        wire = json.loads(reply.raw_text)
        for row in wire["results"]:
            target = next(
                t.target_instance_id
                for t in context.target_catalog.entries
                if t.target_ref_index == row["target_ref_index"]
            )
            index = next(
                ref.evidence_index
                for ref in context.evidence_catalog
                if getattr(ref.evidence_ref, "field_key", None) == "face_assessable"
                and ref.evidence_ref.target_instance_id == target
            )
            for candidate in row["ranked_categories"]:
                candidate["evidence"]["observation_evidence_indices"] = [index]
        return reply.model_copy(update={"raw_text": json.dumps(wire)})

    host.override["n06"] = cite_global
    result = asyncio.run(host.run())
    assert result.execution_outcome == "evaluated", result
    assert host.calls["n06"] == 1 and len(result.comparisons) == 3
    (wire,) = server.sent
    projection = json.loads(wire["messages"][1]["content"][1]["text"])
    assert projection[0]["i"] == 0 and projection[0]["box"] is None
    assert len(projection) == (1 if only_global else 4)
    final = result.archive.n04.final_facts
    archived = type(result.archive).model_validate_json(
        result.archive.model_dump_json()
    )
    assert archived.n04 == result.archive.n04
    broken = result.archive.model_dump()
    broken["n04"]["global_bundle"] = None
    with pytest.raises(ValueError):
        type(result.archive).model_validate(broken)
    broken = result.archive.model_dump()
    grant = next(iter(broken["n04"]["global_rules"].values()))
    grant[0]["version"] = "caller-asserted"
    with pytest.raises(ValueError):
        type(result.archive).model_validate(broken)
    shared = [f for f in final if f.fact_ref.scope == "GLOBAL"]
    assert len(shared) == (2 if only_global else 1)
    assert all(f.fact_ref.target_instance_id is None for f in shared)
    if not only_global:
        group_owner = next(
            row
            for row in result.archive.n04.shards[0].shard.owners
            if row.target_instance_id == "G"
        )
        assert projection[group_owner.i] == {
            "i": group_owner.i,
            "box": [0, 0, 32, 21],
            "q": list(group_owner.q),
        }
        assert len(final) == 4
    assert all(
        row.ast_summary.aggregation_status == "ALL_SUCCEEDED"
        for row in result.comparisons
    )
    assert all(
        row.jev_judgment is not None
        and row.jev_judgment.raw_ranking[0].evidence_refs[0].target_instance_id
        == row.target_instance_id
        and row.jev_judgment.raw_ranking[0].evidence_refs[0].fact_id
        not in {f.fact_id for f in shared}
        for row in result.comparisons
    )


@pytest.mark.parametrize("object_match", [False, True], ids=["jev", "object-match"])
@pytest.mark.parametrize(
    "wrong_scope",
    [None, "GLOBAL", "OBJECT"],
    ids=["correct", "global-borrows-object", "object-borrows-global"],
)
def test_global_observation_is_rule_specific_even_when_target_question_is_reused(
    tmp_path,
    receiver,
    object_match,
    wrong_scope,
):
    server, endpoint = receiver
    original = with_global_release(only_global=True)
    shared = next(a for a in original.assets if isinstance(a, RuleDefinition))
    branch = {
        "when": "越过标线",
        "exceptions": [{"region": "临时引导区", "result": "放行"}],
    }
    local = seal_declaration(
        RuleDefinition,
        shared.model_dump(exclude={"content_hash"})
        | {
            "rule_id": "local-mask",
            "category_id": "local_mask",
            "candidate_definition": branch,
            "target_kinds": ["OBJECT"],
            "question_dependencies": [
                item.model_dump() | {"target_scope": "OBJECT"}
                for item in shared.question_dependencies
            ],
        },
    )
    release = seal_declaration(
        ScenarioReleaseSpec,
        original.release.model_dump(exclude={"content_hash"})
        | {
            "categories": [
                *original.release.categories,
                {"category_id": local.category_id, "rule_ref": local.asset_ref},
            ],
            "active_category_ids": [
                *original.release.active_category_ids,
                local.category_id,
            ],
        },
    )
    host, _, _ = coordinate_host(
        tmp_path,
        endpoint,
        release=DeclarativeSnapshot(
            release=release,
            assets=[*original.assets, local],
        ),
        count=1,
        persisted=True,
        object_match=object_match,
    )
    registry = host.registry
    slot = registry.slots["n04", "n04"]

    @contextmanager
    def install(bundle, archive, request):
        renderer = CoordinateObservationRenderer(slot.renderer.settings, archive)
        new = replace(
            slot,
            renderer=renderer,
            adapter=CoordinateObservationAdapter(renderer, endpoint),
        )
        yield AdapterRegistry(
            registry.registry_id,
            registry.revision,
            [new if row is slot else row for row in registry.slots.values()],
        )

    def cite(req, default):
        body = req.logical.payload
        values = json.loads(default.raw_text)
        by_rule = {row.rule_ref: row.observations for row in body.rule_observations}
        assert set(by_rule) == {shared.asset_ref, local.asset_ref}
        expected = {
            shared.asset_ref: ("GLOBAL", {"可判", "未戴"}),
            local.asset_ref: ("OBJECT", {"不可判", "完整覆盖"}),
        }
        for rule, facts in by_rule.items():
            scope, answers = expected[rule]
            assert {f.observation_scope for f in facts} == {scope}
            assert {f.fact.value for f in facts} == answers
        physical = json.loads(req.rendered.text)
        picked = {
            rule: [f.fact.fact_id for f in facts] for rule, facts in by_rule.items()
        }
        if object_match:
            assert not body.objects[0].evidence
            for score in values["objects"][0]["scores"]:
                rule = body.rule_set[score["rule_index"]].rule_ref
                prompt = next(
                    value["instructions"]
                    for key, value in physical["questions"].items()
                    if json.loads(key)[-1] == score["rule_index"]
                )
                if rule == local.asset_ref:
                    assert json.loads(prompt.split("Rule criterion: ", 1)[1]) == branch
                own = picked[rule]
                other = next(
                    ids for alternative, ids in picked.items() if alternative != rule
                )
                assert all(ref in prompt for ref in own)
                assert all(ref not in prompt for ref in other)
                score["observation_fact_ids"] = (
                    other if expected[rule][0] == wrong_scope else own
                )
        else:
            context = body.context
            indexes = {
                e.evidence_ref.fact_id: e.evidence_index
                for e in context.evidence_catalog
                if e.evidence_ref.source == "observation"
            }
            for candidate in values["results"][0]["ranked_categories"]:
                idx = candidate["category_index"]
                rule = context.category_catalog.entries[idx].rule_ref
                rendered = next(
                    row
                    for row in physical["candidates"]
                    if row["category_index"] == idx
                )
                if rule == local.asset_ref:
                    assert rendered["criterion"] == branch
                own = picked[rule]
                other = next(
                    ids for alternative, ids in picked.items() if alternative != rule
                )
                assert [f["id"] for f in rendered["observations"]] == own
                candidate["evidence"]["observation_evidence_indices"] = [
                    indexes[ref]
                    for ref in (other if expected[rule][0] == wrong_scope else own)
                ]
        return default.model_copy(update={"raw_text": json.dumps(values)})

    host.override["n06"] = cite
    manager = ExecutionTasks(tmp_path / "executions")

    async def run():
        result = await manager.run(
            DeploymentRegistry(tmp_path / "deployments.sqlite"),
            install,
            deployment_digest=host.bound.deployment_digest,
            execution_id="mixed-01",
            image=png(),
            image_ref="mixed-01",
        )
        return result, await manager.show("mixed-01")

    result, view = asyncio.run(run())
    assert view.result == result
    assert view.state == "completed" and host.calls["n06"] == 1
    assert len(server.sent) == len(view.physical) == len(view.ast) == 1
    summary = result.archive.n04
    assert len(summary.final_facts) == 4
    body = next(row.logical.payload for row in host.requests if row.key.stage == "n06")
    source = {f.fact_id: f for f in summary.final_facts}
    for row in body.rule_observations:
        for item in row.observations:
            original_fact = source[item.source_fact_id]
            assert (original_fact.value, original_fact.fact_ref.question_ref) == (
                item.fact.value,
                item.fact.fact_ref.question_ref,
            )
            assert original_fact.fact_ref.scope == (
                "GLOBAL" if row.rule_ref == shared.asset_ref else "TARGET"
            )
    (artifact,) = view.ast
    assert artifact.summary.triggered_categories == [shared.category_id]
    assert artifact.summary.uncertain_categories == [local.category_id]
    for entry in artifact.rule_results:
        facts = {
            f.record.fact_id
            for f in entry.trace.facts
            if f.record and f.record.fact_ref.source == "observation"
        }
        scoped = next(
            row
            for row in body.rule_observations
            if row.rule_ref == entry.judgment.rule_ref
        )
        assert facts == {item.fact.fact_id for item in scoped.observations}
    n06_call = next(row for row in host.requests if row.key.stage == "n06")
    print(
        "EXACT WIRE",
        n06_call.key.logical_request_digest,
        result.archive.n06.raw_response_ref,
    )
    assert n06_call.key == result.archive.n06.key
    if object_match:
        assert result.execution_outcome == "object_rule_matching"
        (matched,) = result.objects
        citations = result.archive.n06.citations
        if wrong_scope:
            assert matched.status == "undetermined"
            assert matched.matched_rules is None and matched.error_codes == [
                "invalid_score"
            ]
            (valid_score,) = matched.raw_scores
            assert valid_score.rule_ref == (
                local.asset_ref if wrong_scope == "GLOBAL" else shared.asset_ref
            )
            (valid_citation,) = citations
            assert valid_citation.rule_index == valid_score.rule_index
        else:
            assert matched.status == "evaluated" and len(matched.matched_rules) == 2
            for record in citations:
                assert set(record.observation_fact_ids) == body.observation_ids(
                    record.target_instance_id,
                    body.rule_set[record.rule_index].rule_ref,
                )
    else:
        assert result.execution_outcome == "evaluated"
        (compared,) = result.comparisons
        if wrong_scope:
            (outcome,) = result.archive.n06.outcomes
            assert outcome.error_codes == ["n06_evidence_reference_invalid"]
            assert (
                compared.jev_availability == "FAILED" and compared.jev_judgment is None
            )
            assert compared.topk_metrics is None
        else:
            assert compared.jev_availability == "AVAILABLE"
            for candidate in compared.jev_judgment.raw_ranking:
                row = next(
                    row
                    for row in body.rule_observations
                    if row.rule_ref == candidate.rule_ref
                )
                assert [f.fact_id for f in candidate.evidence_refs] == [
                    item.fact.fact_id for item in row.observations
                ]
    assert view.physical[0].http_status == 200
    print(
        "HTTP",
        view.physical[0].http_status,
        "N04",
        len(server.sent),
        "N06",
        host.calls["n06"],
        "Fact",
        len(summary.final_facts),
        "AST",
        len(view.ast),
        "READBACK",
        view.state,
    )
    print(
        "DISPOSITION",
        result.execution_outcome,
        result.objects[0].status
        if object_match
        else result.comparisons[0].jev_availability,
    )
    for row in body.rule_observations:
        print(
            "RULE",
            row.target_instance_id,
            row.rule_ref.model_dump(),
            [
                (
                    f.observation_scope,
                    f.fact.fact_ref.field_key,
                    f.fact.value,
                    f.fact.fact_id,
                    f.source_fact_id,
                )
                for f in row.observations
            ],
        )
    if wrong_scope is None:
        damaged = result.archive.model_dump()
        if object_match:
            rows = damaged["n06"]["citations"]
            rows[0]["observation_fact_ids"], rows[1]["observation_fact_ids"] = (
                rows[1]["observation_fact_ids"],
                rows[0]["observation_fact_ids"],
            )
        else:
            judgment = damaged["n06"]["outcomes"][0]["jev_judgment"]
            ranking = judgment["raw_ranking"]
            ranking[0]["evidence_refs"], ranking[1]["evidence_refs"] = (
                ranking[1]["evidence_refs"],
                ranking[0]["evidence_refs"],
            )
            judgment["active_ranking"] = ranking
            judgment["evidence_refs"] = [
                ref for row in ranking for ref in row["evidence_refs"]
            ]
        with pytest.raises(ValueError, match="observations outside (its|their) rule"):
            ImageExecutionArchive.model_validate(damaged)
        print("ARCHIVE rejects swapped citations")


def test_coordinate_zero_task_neither_renders_nor_calls(tmp_path, receiver):
    server, endpoint = receiver
    original = no_observations("tool")
    release = seal_declaration(
        ScenarioReleaseSpec,
        original.release.model_dump(exclude={"content_hash"}) | {"question_refs": []},
    )
    host, _, archive = coordinate_host(
        tmp_path,
        endpoint,
        release=DeclarativeSnapshot(
            release=release,
            assets=[
                a for a in original.assets if not isinstance(a, QuestionDefinition)
            ],
        ),
    )
    result = asyncio.run(host.run())
    assert result.archive.n04.attempts[0].kind == "zero_task_reconciliation"
    assert result.archive.n04.final_facts == [] and host.calls["n06"] == 1
    assert server.sent == [] and not list((archive.root / "dispatches").iterdir())
