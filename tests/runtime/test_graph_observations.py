"""B05/B06, X03/X04/X06. Final-only N04 facts and zero-call gates."""

import asyncio
import json

import pytest

from jimu.contracts import (
    AdapterFailure,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    MatchedRuleSet,
    N04RetrySummary,
    ZeroTaskReconciliationRecord,
)
from jimu.runtime.dispatch import Dispatch
from jimu.runtime.orchestrator import admit_judgment
from tests.graph_samples import graph_bundle
from tests.runtime.graph_host import Host, Recorder, failed
from tests.runtime.graph_scenarios import no_observations, paired_release


def observations(host, change):
    def override(req, reply):
        data = json.loads(reply.raw_text)
        change(data["results"])
        return reply.model_copy(update={"raw_text": json.dumps(data)})

    host.override["n04"] = override


@pytest.mark.parametrize(
    ("defect", "status", "task_status"),
    [
        ("unexpected", "KNOWN", "complete"),
        ("damaged_extra", "KNOWN", "complete"),
        ("bad_status", "ERROR", "partial"),
        ("missing", "MISSING", "partial"),
        ("wrong", "ERROR", "partial"),
        ("duplicate", "ERROR", "error"),
        ("no_task", "MISSING", "missing"),
        ("unknown_indices", "KNOWN", "complete"),
        ("unknown", "UNKNOWN", "complete"),
    ],
)
def test_b05_x06_task_field_isolation(defect, status, task_status):
    h = Host()

    def change(rows):
        a = rows[0]
        if defect == "unexpected":
            a["fields"].append(dict(field_key="other", status="unknown"))
        elif defect == "damaged_extra":
            a["fields"].append({"field_key": "other", "invalid": True})
        elif defect == "bad_status":
            a["fields"][0]["status"] = "damaged"
        elif defect == "missing":
            a["fields"][0]["field_key"] = "other"
        elif defect == "wrong":
            a["fields"][0]["value"] = 1
        elif defect == "duplicate":
            rows.append(a)
        elif defect == "no_task":
            rows.pop(0)
        elif defect == "unknown":
            a["fields"][0] = dict(field_key="visible", status="unknown")
        else:
            rows.extend([dict(a, target_index=100), dict(a, question_index=100)])

    observations(h, change)
    out = asyncio.run(h.run())
    record = out.archive.n04.attempts[-1]
    task = record.envelope.task_outcomes[0]
    field = next(f for f in task.facts if f.fact_ref.field_key == "visible")
    assert field.status == status and task.status == task_status
    assert len(record.envelope.task_outcomes) == 2 and all(
        f.fact_ref.field_key != "other" for f in task.facts
    )
    assert [i.code for i in record.envelope.issues] == (
        ["UNKNOWN_FIELD_KEY"]
        if defect in ("unexpected", "missing", "damaged_extra")
        else ["UNKNOWN_TASK_INDEX"] * 2
        if defect == "unknown_indices"
        else []
    )
    assert record.envelope.task_outcomes[1].status == "complete"


@pytest.mark.parametrize("last_partial", [False, True])
def test_b05_retry_consumes_only_final_joint_observation(last_partial):
    h = Host()

    def observe(req, r):
        if h.calls["n04"] == 1:
            return r.model_copy(update={"catalog_digest": "sha256:" + "0" * 64})
        if last_partial:
            rows = json.loads(r.raw_text)
            rows["results"][0]["fields"].pop(0)
            return r.model_copy(update={"raw_text": json.dumps(rows)})
        return r

    h.override["n04"] = observe
    out = asyncio.run(h.run())
    one, two = out.archive.n04.attempts
    assert (
        one.final_reconciliation_status == "reconciliation_failed"
        and one.envelope is None
    )
    assert two.final_reconciliation_status == (
        "partial_completed" if last_partial else "completed"
    )
    assert (
        one.logical_request_digest == two.logical_request_digest
        and one.final_attempt_id != two.final_attempt_id
    )
    assert all(
        f.execution_ref == two.final_attempt_id
        for t in two.envelope.task_outcomes
        for f in t.facts
    )
    assert (
        out.final_attempt_id == two.final_attempt_id
        and not out.retry_exhausted
        and h.calls["n05"] == 1
    )


@pytest.mark.parametrize("reason", ["unavailable", "catalog", "parse", "truncated"])
@pytest.mark.parametrize("exhausted", [False, True])
def test_b05_x03_n04_root_cause_wins_over_n05_partial(reason, exhausted):
    h = Host(
        graph_bundle(
            paired_release(), config={"n04_max_attempts": 2 if exhausted else 1}
        )
    )

    def handler(q, r):
        if reason == "unavailable":
            return AdapterFailure(key=q.key, failure="unavailable", retryable=exhausted)
        if not exhausted:
            # Identity violations are not eligible for retry.
            return r.model_copy(
                update={"key": r.key.model_copy(update={"attempt_id": "foreign"})}
            )
        if reason == "catalog":
            return r.model_copy(update={"catalog_digest": "sha256:" + "0" * 64})
        return (
            r.model_copy(update={"raw_text": "{"})
            if reason == "parse"
            else r.model_copy(update={"output_truncated": True})
        )

    h.override["n04"] = handler
    h.override["n05"] = lambda q, r: (
        failed(q, r) if q.logical.payload.entry.target_instance_id == "O1" else r
    )
    out = asyncio.run(h.run())
    assert out.failure_code == (
        "n04_unavailable" if reason == "unavailable" else "n04_reconciliation_failed"
    )
    assert out.retry_exhausted == exhausted and h.calls["n04"] == (
        2 if exhausted else 1
    )
    assert (
        out.archive.n05.summary.final_status == "partial_failed" and h.calls["n05"] == 3
    )
    assert len({r.outcome.tool_run_id for r in out.archive.n05.entries}) == 3
    assert not h.archive.staged and not h.calls["n06"] and out.comparisons == []


def test_x03_late_first_attempt_cannot_complete_sealed_second_or_rerun_n05():
    async def exercise():
        h = Host(graph_bundle(paired_release(), config={"timeout_ms": 120}))
        let_late_return = asyncio.Event()
        late_returned = asyncio.Event()

        async def observe(q, r):
            rows = json.loads(r.raw_text)
            if h.calls["n04"] == 1:
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    await let_late_return.wait()
                late_returned.set()
                keep = "visible"
            else:
                keep = "state"
            for row in rows["results"]:
                row["fields"] = [f for f in row["fields"] if f["field_key"] == keep]
            return r.model_copy(update={"raw_text": json.dumps(rows)})

        h.override["n04"] = observe
        h.override["n05"] = lambda q, r: (
            failed(q, r) if q.logical.payload.entry.target_instance_id == "O1" else r
        )
        out = await h.run()
        before = out.model_dump_json()
        one, two = out.archive.n04.attempts
        assert (
            one.issues[0].code == "timeout"
            and two.final_reconciliation_status == "partial_completed"
        )
        assert {
            f.fact_ref.field_key: f.status for f in two.envelope.task_outcomes[0].facts
        } == {"visible": "MISSING", "state": "KNOWN"}
        assert (
            out.archive.n05.summary.final_status == "partial_failed"
            and h.calls["n05"] == 3
        )
        let_late_return.set()
        await asyncio.wait_for(late_returned.wait(), 2)
        # Drain the scheduled late-response observer.
        await asyncio.sleep(0)
        assert out.model_dump_json() == before
        late = [r for r in h.archive.operations if r[2]]
        assert len(late) == 1 and late[0][0].attempt_id == one.final_attempt_id
        assert all(
            was_late
            for key, _, was_late, _ in h.archive.operations
            if key.attempt_id == one.final_attempt_id
        )
        assert b"visible" in h.archive.wires[late[0][3]]

    asyncio.run(exercise())


@pytest.mark.parametrize("mode", ["tool", "constant", "clean"])
def test_x04_zero_reconciliation_and_clean_frames(mode):
    h = Host(graph_bundle(no_observations("constant" if mode == "clean" else mode)))
    if mode == "clean":
        h.override["n02"] = lambda q, r: r.model_copy(
            update={"matched": MatchedRuleSet(matches=[])}
        )
    out = asyncio.run(h.run())
    assert not h.calls["n04"]
    if mode == "clean":
        assert out.archive.n04 is None and not h.archive.staged and not h.calls["n06"]
        assert out.final_attempt_id is None and out.violation_count == 0
        return
    (zero,) = out.archive.n04.attempts
    assert (
        isinstance(zero, ZeroTaskReconciliationRecord) and len(zero.model_dump()) == 16
    )
    assert (
        ZeroTaskReconciliationRecord.model_validate_json(zero.model_dump_json()) == zero
    )
    assert zero.final_attempt_id == zero.identity(
        h.image.image_execution_id,
        h.bound.deployment_digest,
        h.bundle.bundle_hash,
        out.archive.plan.plan_digest,
    )
    assert (
        zero.plan_digest == out.archive.plan.plan_digest
        and zero.active_evaluation_count == 4
    )
    assert (
        zero.provider_called is False
        and not zero.retry_exhausted
        and zero.attempt_index == 0
    )
    assert zero.expected_task_ids == zero.facts == zero.task_outcomes == []
    assert (
        zero.final_invocation_status is None
        and zero.final_reconciliation_status == "completed"
    )
    assert out.archive.n05.summary.final_status == (
        "skipped" if mode == "constant" else "completed"
    )
    assert (
        h.calls["n05"] == (mode == "tool")
        and h.calls["n06"] == 1
        and len(h.archive.staged) == 2
    )


def test_x04_forged_zero_record_over_nonempty_real_plan_is_rejected():
    h = Host()
    out = asyncio.run(h.run())
    plan = out.archive.plan
    assert plan.base.observation_tasks
    source = Host(graph_bundle(no_observations("constant")))
    other = asyncio.run(source.run()).archive.n04.attempts[0]
    ids = (
        h.image.image_execution_id,
        h.bound.deployment_digest,
        h.bundle.bundle_hash,
        plan.plan_digest,
    )
    z = ZeroTaskReconciliationRecord.model_validate(
        other.model_dump()
        | dict(
            deployment_digest=ids[1],
            bundle_digest=ids[2],
            plan_digest=ids[3],
            active_evaluation_count=len(plan.base.active_evaluations),
            final_attempt_id=other.identity(*ids),
        )
    )
    state = N04RetrySummary(
        attempts=[z],
        final_attempt_id=z.final_attempt_id,
        retry_state="converged",
        retry_exhausted=False,
        preflight=None,
    )
    before = h.calls.copy(), list(h.archive.staged)
    rejected = admit_judgment(
        Dispatch(h.image, h.bundle, h.bound, h.registry, h.archive),
        out.archive.matched,
        plan,
        state,
        out.archive.n05,
        out.archive.quality,
    )
    assert (
        isinstance(rejected, ImageExecutionProtocolFailure)
        and rejected.code == "PROVENANCE_MISMATCH"
    )
    assert rejected.issues[0].code == "INVALID_ZERO_TASK_RECONCILIATION"
    assert before == (h.calls, h.archive.staged)


@pytest.mark.parametrize("mode", ["n04", "n06", "truncated"])
def test_b06_x04_capacity_is_distinct_from_actual_truncation(mode):
    config = {} if mode == "truncated" else {mode + "_capacity_bytes": 1}
    h = Host(graph_bundle(config=config))
    if mode == "truncated":
        h.override["n06"] = lambda q, r: r.model_copy(update={"output_truncated": True})
    out = asyncio.run(h.run())
    assert out.failure_code == (
        "n06_failed" if mode == "truncated" else mode + "_capacity_exceeded"
    )
    assert not out.retryable and not out.retry_exhausted and out.comparisons == []
    if mode == "n04":
        assert not out.archive.n04.attempts and out.archive.n04.preflight.exceeded
        assert not h.calls["n04"] and not h.calls["n06"] and not h.archive.staged
    else:
        assert (
            h.calls["n06"] == (mode == "truncated") and len(out.archive.receipts) == 2
        )
        n06 = out.archive.n06
        assert n06.preflight.exceeded == (mode == "n06")
        if mode == "truncated":
            assert (
                n06.subcode == "n06_output_truncated"
                and n06.raw_response_ref in h.archive.wires
            )
        else:
            assert n06.raw_response_ref is None


@pytest.mark.parametrize(
    "scope", ["field", "nested", "task", "field_identity", "task_identity", "envelope"]
)
def test_n04_duplicate_json_members_are_isolated_at_the_addressable_boundary(scope):
    def execute(reverse):
        h = Host()
        calls = []

        def duplicate(req, reply):
            rows = json.loads(reply.raw_text)["results"]
            first = json.dumps(rows[0])
            values = ("false", "true") if reverse else ("true", "false")
            if scope in ("field", "nested"):
                pairs = f'"value":{values[0]}, "value":{values[1]}'
                first = first.replace(
                    '"value": true',
                    pairs if scope == "field" else '"value":{' + pairs + "}",
                    1,
                )
            elif scope == "task":
                first = first.replace('"fields":', '"fields":[], "fields":', 1)
            elif scope == "field_identity":
                first = first.replace(
                    '"field_key":', '"field_key":"state", "field_key":', 1
                )
            elif scope == "task_identity":
                first = first.replace(
                    '"target_index":', '"target_index":1, "target_index":', 1
                )
            text = '{"results":[' + first + "," + json.dumps(rows[1]) + "]}"
            if scope == "envelope":
                text = text.replace('"results":', '"results":[], "results":', 1)
            calls.append(text.encode())
            return reply.model_copy(update={"raw_text": text})

        h.override["n04"] = duplicate
        result = asyncio.run(h.run())
        records = result.archive.n04.attempts
        assert [h.archive.wires[r.raw_response_ref] for r in records] == calls
        if scope in ("envelope", "task_identity"):
            assert (
                result.failure_code == "n04_reconciliation_failed"
                and result.retry_exhausted
            )
            assert len(records) == 2 and h.calls["n06"] == 0 and not h.archive.staged
            assert all(
                r.envelope is None
                and r.invocation_status == "parse_failed"
                and [i.code for i in r.issues] == ["INVALID_OBSERVATION_WIRE"]
                for r in records
            )
            return None
        assert len(records) == 1 and records[0].invocation_status == "succeeded"
        envelope = records[0].envelope
        damaged, intact = envelope.task_outcomes
        assert intact.status == "complete" and all(
            f.status == "KNOWN" for f in intact.facts
        )
        facts = {f.fact_ref.field_key: (f.status, f.value) for f in damaged.facts}
        if scope in ("field", "nested"):
            assert (
                facts == {"visible": ("ERROR", None), "state": ("KNOWN", "moving")}
                and damaged.status == "partial"
            )
            code = "DUPLICATE_FIELD_MEMBER"
        else:
            assert damaged.status == "error" and set(facts.values()) == {
                ("ERROR", None)
            }
            code = (
                "AMBIGUOUS_FIELD_IDENTITY"
                if scope == "field_identity"
                else "DUPLICATE_TASK_MEMBER"
            )
        assert [i.code for i in envelope.issues] == [code]
        return envelope.task_outcomes, envelope.issues

    assert execute(False) == execute(True)


@pytest.mark.parametrize(
    "dimension",
    ["bbox", "membership", "anchor_label", "source_image", "overlay_version"],
)
def test_n04_formal_request_preflight_and_archive_preserve_visual_anchors(dimension):
    from xml.etree import ElementTree

    from jimu.contracts import (
        ImageExecutionArchive,
        LogicalNodeRequest,
        ObservationVisualView,
    )
    from jimu.contracts.canonical import digest

    async def execute(alternative):
        import base64
        import hashlib

        config = (
            {"som_rendering_version": "overlay/revision-2"}
            if alternative and dimension == "overlay_version"
            else {}
        )
        h = Host(graph_bundle(config=config))
        if alternative and dimension == "source_image":
            content = b"second source image"
            h.image = type(h.image).model_validate(
                h.image.model_dump()
                | {
                    "content_base64": base64.b64encode(content).decode(),
                    "image_input_digest": "sha256:"
                    + hashlib.sha256(content).hexdigest(),
                }
            )

        def grounded(req, reply):
            objects = [r.model_dump() for r in reply.grounding.rows]
            objects[0]["bbox"] = [
                1,
                2,
                9 if alternative and dimension == "bbox" else 11,
                12,
            ]
            objects[1]["bbox"] = [0, 0, 20, 20]
            extra = objects[1] | {
                "target_instance_id": "O2",
                "target_ref_index": 2,
                "source_ref": "source/2",
                "visual_anchor": "region/2",
            }
            if dimension == "anchor_label" and alternative:
                objects[1]["visual_anchor"] = "alternate/成员"
            member = "O2" if dimension == "membership" and alternative else "O1"
            group = extra | {
                "target_kind": "OBJECT_GROUP",
                "target_instance_id": "group",
                "target_ref_index": 3,
                "member_target_ids": ["O0", member],
                "bbox": None,
                "source_ref": "group/1",
                "visual_anchor": "group-label",
            }
            return reply.model_dump() | {
                "grounding": reply.grounding.model_dump()
                | {"rows": [group, extra, *objects]}
            }

        h.override["n03"] = grounded
        result = await h.run()
        assert result.execution_outcome == "evaluated"
        request = next(r for r in h.requests if r.key.stage == "n04")
        recovered = LogicalNodeRequest.model_validate_json(
            h.archive.wires[request.key.logical_request_digest]
        )
        assert (
            recovered == request.logical
            and digest(recovered) == request.key.logical_request_digest
        )
        visual = recovered.payload.visual
        archive = ImageExecutionArchive.model_validate_json(
            result.archive.model_dump_json()
        )
        pre = archive.n04.preflight
        assert (
            pre.observation_visual == archive.n04.attempts[-1].envelope.visual == visual
        )
        assert pre.logical_request_digest == request.key.logical_request_digest
        assert pre.estimated_bytes == len(request.rendered.text.encode()) + len(
            visual.overlay_svg.encode()
        )
        assert visual.source_image_digest == recovered.image.image_input_digest
        config = h.bundle.engineering_manifest.graph.execution_config
        assert visual.som_overlay_version == config.som_rendering_version
        assert (
            ObservationVisualView.model_validate_json(visual.model_dump_json())
            == visual
        )
        assert [m.target for m in visual.marks] == archive.plan.grounding_catalog.rows
        assert [m.label for m in visual.marks] == ["O0001", "O0002", "O0003", "G0004"]
        last = visual.marks[-1]
        assert last.bbox == [0, 0, 20, 20]
        assert [(m.target_instance_id, m.label, m.bbox) for m in last.members] == [
            (
                visual.marks[i].target.target_instance_id,
                visual.marks[i].label,
                visual.marks[i].bbox,
            )
            for i in (0, 2 if dimension == "membership" and alternative else 1)
        ]
        svg = ElementTree.fromstring(h.archive.wires[visual.artifact_ref])
        assert (
            svg.attrib["viewBox"] == "0 0 640 480"
            and svg.attrib["data-source"] == visual.source_image_digest
        )
        assert svg[-1][-1].text == " ".join(
            [last.label, *(m.label for m in last.members)]
        )
        assert h.archive.wires[visual.artifact_ref] == visual.overlay_svg.encode(
            "utf-8"
        )
        return (
            request.key.logical_request_digest,
            visual.artifact_digest,
            pre.observation_visual.model_dump_json(),
        )

    first = asyncio.run(execute(False))
    second = asyncio.run(execute(True))
    assert all(a != b for a, b in zip(first, second, strict=True))


def test_n04_visual_attachment_participates_in_capacity_before_provider_dispatch():
    from jimu.contracts import LogicalNodeRequest

    class ShortRendererHost(Host):
        def render(self, request):
            rendered = super().render(request)
            if request.payload.stage == "n04":
                return rendered.model_copy(update={"text": "ok"})
            return rendered

    h = ShortRendererHost(graph_bundle(config={"n04_capacity_bytes": 4}))
    result = asyncio.run(h.run())
    pre = result.archive.n04.preflight
    assert result.failure_code == "n04_capacity_exceeded" and h.calls["n04"] == 0
    request = LogicalNodeRequest.model_validate_json(
        h.archive.wires[pre.logical_request_digest]
    )
    assert request.payload.visual == pre.observation_visual
    overlay = h.archive.wires[request.payload.visual.artifact_ref]
    assert pre.estimated_bytes == len(b"ok") + len(overlay) > pre.limit_bytes
    assert len(b"ok") <= pre.limit_bytes and result.archive.n04.attempts == []


@pytest.mark.parametrize(
    "storage_fault,code",
    [
        ("offline", "SOM_ARCHIVE_WRITE_FAILED"),
        ("wrong_digest", "SOM_ARCHIVE_DIGEST_MISMATCH"),
    ],
)
def test_som_archive_failure_waits_for_n05_without_spending_an_attempt(
    storage_fault, code
):
    import hashlib

    from tests.runtime.test_graph_delivery import watch_execution

    async def exercise():
        overlay_attempts = []
        overlay_failed = asyncio.Event()
        tool_started = asyncio.Event()
        release_tool = asyncio.Event()

        class FaultyOverlayArchive(Recorder):
            def put_wire(self, data):
                if data.startswith(b"<svg "):
                    overlay_attempts.append(
                        "sha256:" + hashlib.sha256(data).hexdigest()
                    )
                    overlay_failed.set()
                    if storage_fault == "offline":
                        raise OSError("overlay storage unavailable")
                    return "sha256:" + "0" * 64
                return super().put_wire(data)

        async def finish_tool(request, reply):
            tool_started.set()
            await release_tool.wait()
            return reply

        host = Host()
        host.archive = FaultyOverlayArchive()
        host.override["n05"] = finish_tool
        with watch_execution() as judgments:
            async with asyncio.timeout(5):
                job = asyncio.create_task(host.run())
                await asyncio.gather(overlay_failed.wait(), tool_started.wait())
                waiting_for_tool = not job.done()
                release_tool.set()
                result = await job
        assert waiting_for_tool and not judgments
        assert (
            ImageInferenceResult.model_validate_json(result.model_dump_json()) == result
        )
        assert (result.status, result.failure_code, result.execution_outcome) == (
            "failed",
            "n04_unavailable",
            None,
        )
        n04, n05 = result.archive.n04, result.archive.n05
        issue = n04.preparation_issue
        assert issue.stage == "n04" and issue.code == code and issue.severity == "error"
        assert overlay_attempts == [issue.source_ref] and issue in result.archive.issues
        assert (
            n04.attempts == []
            and n04.preflight is None
            and result.final_attempt_id is None
        )
        assert (
            not result.retry_exhausted
            and not result.retryable
            and not host.calls["n04"]
        )
        assert (
            n05.summary.final_status == "completed"
            and result.n05_execution_ref == n05.summary.execution_id
        )
        (entry,) = n05.entries
        (dispatched,) = [r.key for r in host.requests if r.key.stage == "n05"]
        assert entry.provider_called and entry.outcome.status == "succeeded"
        assert (entry.outcome.entry_id, entry.outcome.tool_run_id) == (
            dispatched.entry_id,
            dispatched.tool_run_id,
        )
        assert (
            entry.facts[0].status == "KNOWN"
            and entry.facts[0].tool_run_id == dispatched.tool_run_id
        )
        assert (
            not host.calls["n06"]
            and not host.archive.staged
            and result.comparisons == []
        )
        assert result.archive.n06 is None and result.archive.receipts == []

    asyncio.run(exercise())
