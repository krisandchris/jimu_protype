"""B06/B09/B10, X06–X08. Real branch barriers, receipt loss and catalog identity."""

import asyncio
import json
import sys
import threading
from collections import Counter
from contextlib import contextmanager

import pytest

from jimu.contracts import (
    DeliveryCheckpoint,
    DeliverySeal,
    ExecutionIssue,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    PublishedDelivery,
    TargetASTExecution,
)
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.runtime.adapters import ArchiveConflict
from jimu.runtime.archive import MemoryExecutionArchive
from jimu.runtime.comparator import compare_target
from jimu.runtime.dispatch import Dispatch
from jimu.runtime.n06_ranking import validate_n06_output
from jimu.runtime.orchestrator import prepare_graph_plan, resume_delivery
from jimu.runtime.target_adjudication import evaluate_target_ast
from tests.bundle_samples import engineering_locks, release_sample, select_rules
from tests.graph_samples import graph_bundle
from tests.runtime.graph_host import Host, Recorder, candidate, failed, jev
from tests.runtime.graph_scenarios import no_observations, paired_release


@contextmanager
def watch_execution(on_ast=None, on_parsed=None):
    # Observe the real Python functions, including evaluator threads. No replacement.
    counts = Counter()
    codes = {
        evaluate_target_ast.__code__: "ast",
        validate_n06_output.__code__: "parse",
        compare_target.__code__: "compare",
    }
    mutex = threading.Lock()

    def profile(frame, event, arg):
        name = codes.get(frame.f_code)
        if not name:
            return
        if event == "call":
            with mutex:
                counts[name] += 1
            if name == "ast" and on_ast:
                on_ast()
        if event == "return" and name == "parse" and on_parsed:
            on_parsed()

    sys_prev = sys.getprofile()
    thread_prev = threading.getprofile()
    sys.setprofile(profile)
    threading.setprofile(profile)
    try:
        yield counts
    finally:
        sys.setprofile(sys_prev)
        threading.setprofile(thread_prev)


def test_b06_x08_both_collection_and_each_judgment_branch_in_flight():
    async def exercise(reverse):
        h = Host(graph_bundle(paired_release()))
        arrived = asyncio.Barrier(3)
        release = {s: asyncio.Event() for s in ("n04", "n05")}
        finished = {s: asyncio.Event() for s in release}

        async def collect(q, r):
            stage = q.key.stage
            if stage == "n04" or q.logical.payload.entry.tool_scope == "GLOBAL":
                await arrived.wait()
                await release[stage].wait()
                finished[stage].set()
            return r

        h.override.update(n04=collect, n05=collect)
        # Each real AST function is stopped on entry until the physical N06 adapter
        # and both target workers arrive. A sequential implementation times out.
        judging = threading.Barrier(3, timeout=5)

        async def invoke(q, r):
            await asyncio.to_thread(judging.wait)
            return r

        h.override["n06"] = invoke
        with watch_execution(on_ast=judging.wait) as counts:
            job = asyncio.create_task(h.run())
            await asyncio.wait_for(arrived.wait(), 4)
            order = ("n05", "n04") if reverse else ("n04", "n05")
            release[order[0]].set()
            await asyncio.wait_for(finished[order[0]].wait(), 4)
            assert (
                not finished[order[1]].is_set()
                and not h.calls["n06"]
                and counts["ast"] == 0
            )
            release[order[1]].set()
            out = await asyncio.wait_for(job, 8)
        assert counts == Counter(ast=2, parse=1, compare=2)
        assert out.execution_outcome == "evaluated"
        return out.model_dump_json()

    assert asyncio.run(exercise(False)) == asyncio.run(exercise(True))


@pytest.mark.parametrize(
    "mode", ["unavailable", "timeout", "bad", "truncation", "unissued"]
)
def test_b09_n06_failure_waits_for_every_target(mode):
    async def exercise():
        from jimu.contracts import AdapterFailure

        h = Host(graph_bundle(paired_release(split=True)))
        # Keep one successful and one failed Rule on the first target.
        h.override["n05"] = lambda q, r: (
            failed(q, r)
            if q.logical.payload.entry.input_binding.get("source") == "blocked"
            else r
        )
        n06_finished = asyncio.Event()
        last_target = asyncio.Event()

        async def delay_stage(art):
            if art.summary.target_instance_id == "O1":
                await n06_finished.wait()
                last_target.set()

        h.archive.on_stage = delay_stage

        def response(q, r):
            n06_finished.set()
            if mode == "unavailable":
                return failed(q, r)
            if mode == "timeout":
                return AdapterFailure(key=q.key, failure="timeout", retryable=False)
            if mode == "truncation":
                return r.model_copy(update={"output_truncated": True})
            return r.model_copy(
                update={
                    "raw_text": "{"
                    if mode == "bad"
                    else json.dumps({"results": [jev(300)]})
                }
            )

        h.override["n06"] = response
        with watch_execution() as counts:
            out = await h.run()
        assert h.calls["n06"] == 1 and counts["ast"] == 2 and not counts["compare"]
        assert (
            last_target.is_set()
            and out.failure_code == "n06_failed"
            and out.comparisons == []
        )
        assert [r.target_instance_id for r in out.archive.receipts] == ["O0", "O1"]
        for r in out.archive.receipts:
            saved, art = await h.archive.get_ast(
                (r.image_execution_id, r.target_instance_id)
            )
            assert saved == r and len(art.summary.failed_categories) == 1
            assert TargetASTExecution.model_validate_json(art.model_dump_json()) == art
            assert all(
                art.resolve(j).judgment.rule_trace_ref == j
                for j in art.summary.rule_judgment_refs
            )
        assert (
            out.failure_reason
            == {
                "unavailable": "request_failed",
                "timeout": "timeout",
                "bad": "n06_json_parse_failed",
                "truncation": "n06_output_truncated",
                "unissued": "n06_target_reference_invalid",
            }[mode]
        )

    asyncio.run(exercise())


async def archive_race(reverse, *, lost=False, transport=False):
    h = Host()
    first_failed = asyncio.Event()
    n06_terminal = asyncio.Event()

    async def attempt(q, r):
        if reverse:
            await first_failed.wait()
        if transport:
            n06_terminal.set()
            return failed(q, r)
        return r.model_copy(update={"raw_text": "{"})

    h.override["n06"] = attempt

    async def on_put(key, artifact):
        if key[1] == "O1":
            if not reverse:
                await n06_terminal.wait()
            if lost:
                await MemoryExecutionArchive.put_ast(h.archive, key, artifact)
            first_failed.set()
            raise OSError("lost receipt" if lost else "offline")

    h.archive.on_put = on_put
    with watch_execution(on_parsed=n06_terminal.set) as counts:
        out = await asyncio.wait_for(h.run(), 5)
        assert (
            isinstance(out, ImageExecutionProtocolFailure)
            and out.code == "ARCHIVE_WRITE_FAILED"
        )
        assert (
            out.observed_n06.failure_code == "n06_failed"
            and out.sealed_inference is None
        )
        assert out.observed_n06.subcode == (
            None if transport else "n06_json_parse_failed"
        )
        assert out.observed_n06.transport_reason == (
            "request_failed" if transport else None
        )
        assert [r.target_instance_id for r in out.confirmed_receipts] == [
            "O0"
        ] and out.pending_target_ids == ["O1"]
        assert (
            out.issues[0].target_instance_id == "O1"
            and out.issues[0].code == "ARCHIVE_WRITE_FAILED"
        )
        assert h.calls["n06"] == 1 and counts == Counter(
            ast=2, parse=0 if transport else 1
        )
        assert (
            ImageExecutionProtocolFailure.model_validate_json(out.model_dump_json())
            == out
        )
        with pytest.raises(ValueError, match="receipt partition"):
            ImageExecutionProtocolFailure.model_validate(
                out.model_dump() | {"pending_target_ids": ["O0", "O1"]}
            )
        before = h.calls.copy()
        writes = len(h.archive.writes)
        stored = await h.archive.get_ast((h.image.image_execution_id, "O1"))
        assert (stored is not None) == lost
        h.archive.on_put = None
        # Concurrent and then repeated handoffs receive one stable published result.
        final, again = await asyncio.gather(
            *(
                resume_delivery(
                    out.checkpoint_ref,
                    bound=h.bound,
                    registry=h.registry,
                    archive=h.archive,
                )
                for _ in range(2)
            )
        )
        assert (
            again == final
            and final.failure_code == "n06_failed"
            and final.comparisons == []
        )
        assert (
            h.calls == before
            and counts["ast"] == 2
            and counts["parse"] == (not transport)
            and not counts["compare"]
        )
        assert h.archive.writes[writes:] == ([] if lost else ["O1"])
        assert len(final.archive.receipts) == 2 and (
            not lost or stored[0] == final.archive.receipts[1]
        )
    return out, final


@pytest.mark.parametrize(
    ("lost", "transport"), [(False, False), (True, False), (False, True)]
)
def test_b10_x07_completion_order_and_recovery_do_not_change_root_or_reexecute(
    lost, transport
):
    a, ar = asyncio.run(archive_race(False, lost=lost, transport=transport))
    b, br = asyncio.run(archive_race(True, lost=lost, transport=transport))
    assert (
        a.model_dump_json() == b.model_dump_json()
        and ar.model_dump_json() == br.model_dump_json()
    )


def test_x07_same_key_conflicting_bytes_never_overwrite_the_original():
    async def exercise():
        h = Host()
        a = await h.run()
        key = (a.image_execution_id, "O0")
        original, art = await h.archive.get_ast(key)
        assert await h.archive.put_ast(key, art) == original

        def changed(q, r):
            wire = json.loads(r.raw_text)
            wire["results"][0]["fields"][0]["value"] = False
            return r.model_copy(update={"raw_text": json.dumps(wire)})

        h.override["n04"] = changed
        refused = await h.run()
        assert refused.code == "PROVENANCE_MISMATCH"
        assert [i.code for i in refused.issues] == ["DELIVERY_SEAL_CONFLICT"]
        assert await h.archive.get_ast(key) == (original, art)

        # A first delivery may also find an older, conflicting AST row.
        h.archive = Recorder()
        assert await h.archive.put_ast(key, art) == original
        b = await h.run()
        assert b.code == "ARCHIVE_WRITE_FAILED" and b.pending_target_ids == ["O0"]
        assert b.issues[0].code == "ARCHIVE_CONFLICT" and b.observed_n06.outcomes
        assert b.issues[0].details.stored_digest == original.content_digest
        assert b.issues[0].details.expected_digest != original.content_digest
        cp = await h.archive.load_checkpoint(b.checkpoint_ref)
        with pytest.raises(ArchiveConflict, match="ARCHIVE_CONFLICT"):
            await h.archive.put_ast(key, cp.artifacts[0])
        assert await h.archive.get_ast(key) == (original, art)

    asyncio.run(exercise())


def sparse(h):
    def ground(q, r):
        first, second = r.grounding.rows
        unused = second.model_copy(
            update={"subject_ref": h.bundle.rules[0].applicable_subject_refs[1]}
        )
        third = first.model_copy(
            update={
                "target_instance_id": "O2",
                "target_ref_index": 2,
                "visual_anchor": "region/2",
                "source_ref": "ground/2",
            }
        )
        return r.model_copy(
            update={
                "grounding": r.grounding.model_copy(
                    update={"rows": [third, unused, first]}
                )
            }
        )

    h.override["n03"] = ground


@pytest.mark.parametrize(
    "mode", ["missing", "outside", "target_error", "category_only"]
)
def test_b10_x06_x08_sparse_request_indices_and_wp_a2_isolation(mode):
    release = release_sample(variant="aliased")
    h = Host(graph_bundle(select_rules(release, {}, active=["parking"])))
    sparse(h)

    def invoke(q, r):
        ctx = q.logical.payload.context
        assert [t.target_ref_index for t in ctx.target_catalog.entries] == [0, 2]
        assert [t.target_ref_index for t in q.logical.payload.grounding] == [0, 2]
        rows = [jev(0)]
        if mode == "outside":
            rows.append(jev(1))
        if mode == "target_error":
            rows = [jev(0, [candidate(1, 1.5)]), jev(2)]
        if mode == "category_only":
            rows = [jev(0, [candidate(0), candidate(1)], 0.01), jev(2)]
        return r.model_copy(update={"raw_text": json.dumps({"results": rows})})

    h.override["n06"] = invoke
    out = asyncio.run(h.run())
    p = out.archive.plan
    assert out.target_count == 3 and len(p.grounding_catalog.rows) == 3
    assert [(i.grounding_index, i.n06_index) for i in p.index_mapping] == [
        (0, 0),
        (1, None),
        (2, 2),
    ]
    outcomes = out.archive.n06.outcomes
    if mode == "outside":
        assert (
            not outcomes
            and out.failure_reason == "n06_target_reference_invalid"
            and len(out.archive.receipts) == 2
        )
        assert not out.comparisons
        return
    assert [c.target_instance_id for c in out.comparisons] == ["O0", "O2"]
    if mode == "missing":
        assert outcomes[1].status == "JEV_MISSING_TARGET" and outcomes[
            1
        ].error_codes == ["n06_target_missing"]
        assert (
            outcomes[0].status == "SUCCEEDED"
            and out.comparisons[1].comparison_status == "JEV_MISSING_TARGET"
        )
    elif mode == "target_error":
        assert (
            outcomes[0].error_codes == ["n06_score_out_of_range"]
            and outcomes[1].status == "SUCCEEDED"
        )
        assert out.comparisons[0].comparison_status == "JEV_FAILED"
    else:
        j = outcomes[0].jev_judgment
        assert [c.category_id for c in j.active_ranking] == ["parking"]
        assert [(c.category_id, c.reason_code) for c in j.isolated_categories] == [
            ("blocked", "category_out_of_active_scope")
        ]


def test_x08_grounding_subject_cannot_be_replaced_by_another_allowed_subject():
    h = Host()
    out = asyncio.run(h.run())
    p = out.archive.plan
    ev = p.base.active_evaluations[0]
    other = next(
        s
        for s in h.bundle.rules[0].applicable_subject_refs
        if s != ev.applicable_subject_ref
    )
    bad = ev.model_copy(update={"applicable_subject_ref": other})
    before = h.calls.copy(), list(h.archive.staged)
    rejected = prepare_graph_plan(
        Dispatch(h.image, h.bundle, h.bound, h.registry, h.archive),
        out.archive.matched,
        p.grounding_catalog,
        evaluations=[bad, *p.base.active_evaluations[1:]],
    )
    assert rejected.stage == "planner" and rejected.code == "PROVENANCE_MISMATCH"
    assert before == (h.calls, h.archive.staged)


def test_x08_diagnostic_total_order_includes_ties_and_retains_multiplicity():
    base = dict(stage="n04", code="FIELD", source_ref="r1", path="field")
    issues = [
        ExecutionIssue.model_validate(base | v)
        for v in (
            {"attempt_index": 2},
            {"attempt_index": 1},
            {"source_ref": "r2"},
            {"details": ["x"]},
            {"details": ["y"]},
            {"details": ["x"]},
        )
    ]
    ordered = sorted(issues, key=lambda i: i.sort_key)
    assert canonical_bytes(ordered) == canonical_bytes(
        sorted(reversed(issues), key=lambda i: i.sort_key)
    )
    assert [r.attempt_index for r in ordered] == [None, None, None, None, 1, 2]
    assert [r.source_ref for r in ordered[:4]] == ["r1", "r1", "r1", "r2"]
    bodies = [digest(i) for i in ordered[:3]]
    assert bodies == sorted(bodies) and len(set(bodies)) == 2 and len(ordered) == 6


def test_x08_new_grounding_indices_use_identity_order_and_preserve_locked_indices():
    async def exercise(reverse):
        h = Host()

        def ground(req, reply):
            rows = reply.grounding.model_dump()["rows"]
            extra = dict(
                rows[0],
                target_instance_id="O2",
                source_ref="ground/2",
                visual_anchor="region/2",
            )
            rows.extend([extra])
            rows[0]["target_ref_index"] = 7
            del rows[1]["target_ref_index"]
            rows[2]["target_ref_index"] = None
            return reply.model_dump() | {
                "grounding": {
                    "image_execution_id": h.image.image_execution_id,
                    "rows": rows[::-1] if reverse else rows,
                }
            }

        h.override["n03"] = ground
        out = await h.run()
        actual = {
            r.target_instance_id: r.target_ref_index
            for r in out.archive.plan.grounding_catalog.rows
        }
        assert actual == {"O0": 7, "O1": 0, "O2": 1}
        return out.archive.plan.model_dump_json()

    assert asyncio.run(exercise(False)) == asyncio.run(exercise(True))


def test_b10_recovered_valid_jev_compares_once_after_last_receipt():
    async def exercise():
        h = Host()

        async def offline(key, artifact):
            if key[1] == "O1":
                raise OSError("pending")

        h.archive.on_put = offline
        with watch_execution() as calls:
            wait = await h.run()
            assert (
                wait.code == "ARCHIVE_WRITE_FAILED"
                and wait.observed_n06.outcomes
                and not calls["compare"]
            )
            h.archive.on_put = None
            results = await asyncio.gather(
                *(
                    resume_delivery(
                        wait.checkpoint_ref,
                        bound=h.bound,
                        registry=h.registry,
                        archive=h.archive,
                    )
                    for _ in range(2)
                )
            )
            assert results[0] == results[1] and len(results[0].comparisons) == 2
            assert h.calls["n06"] == 1 and calls == Counter(ast=2, parse=1, compare=2)
            assert h.calls["scene_hook"] == 1 and h.archive.writes.count("O0") == 1

    asyncio.run(exercise())


def test_x07_two_checkpoint_revisions_publish_only_one_result():
    async def exercise():
        h = Host()
        unavailable = {"O0", "O1"}

        async def outage(key, _):
            if key[1] in unavailable:
                raise OSError("store unavailable")

        h.archive.on_put = outage
        args = dict(bound=h.bound, registry=h.registry, archive=h.archive)
        with watch_execution() as calls:
            first = await h.run()
            assert first.pending_target_ids == ["O0", "O1"]
            unavailable.remove("O0")
            second = await resume_delivery(first.checkpoint_ref, **args)
            assert (
                second.pending_target_ids == ["O1"]
                and second.checkpoint_ref != first.checkpoint_ref
            )
            unavailable.clear()
            finals = await asyncio.gather(
                *(
                    resume_delivery(ref, **args)
                    for ref in [first.checkpoint_ref, second.checkpoint_ref]
                )
            )
            assert finals[0] == finals[1] and finals[0].execution_outcome == "evaluated"
            assert (
                calls == Counter(ast=2, parse=1, compare=2)
                and h.calls["scene_hook"] == 1
            )

    asyncio.run(exercise())


async def pending_second(host, *, bad_n06):
    async def offline(key, _):
        if key[1] == "O1":
            raise OSError("offline")

    if bad_n06:
        host.override["n06"] = lambda _, reply: reply.model_copy(
            update={"raw_text": "{"}
        )
    host.archive.on_put = offline
    failure = await host.run()
    assert failure.code == "ARCHIVE_WRITE_FAILED"
    assert [r.target_instance_id for r in failure.confirmed_receipts] == ["O0"]
    assert failure.pending_target_ids == ["O1"]
    host.archive.on_put = None
    return await host.archive.load_checkpoint(failure.checkpoint_ref)


async def resume(host, checkpoint):
    return await resume_delivery(
        checkpoint.checkpoint_ref,
        bound=host.bound,
        registry=host.registry,
        archive=host.archive,
    )


def test_resume_checks_entire_image_before_cache_ast_or_scene_hook():
    cache_access = []

    class CacheRecorder(Recorder):
        async def delivered(self, image):
            cache_access.append("read")
            return await super().delivered(image)

        async def seal_delivery(self, publication, result):
            cache_access.append("write")
            await super().seal_delivery(publication, result)

    async def exercise():
        manifest = engineering_locks()
        hook = manifest.scene_hooks[0].model_dump() | {
            "required": True,
            "scope": "scene",
        }
        manifest = type(manifest).model_validate(
            manifest.model_dump() | {"scene_hooks": [hook]}
        )
        host = Host(graph_bundle(no_observations("constant"), manifest=manifest))
        host.image = host.image.model_copy(update={"scene_ref": None})
        host.archive = CacheRecorder()
        cp = await pending_second(host, bad_n06=False)
        image = cp.image.image_execution_id
        assert cp.archive.n04.attempts[0].kind == "zero_task_reconciliation"
        assert not host.calls["n04"] and host.calls["n06"] == 1
        assert [o.status for o in cp.archive.n06.outcomes] == ["SUCCEEDED", "SUCCEEDED"]

        body = cp.model_dump(exclude={"checkpoint_ref"})
        body["image"]["scene_ref"] = "other-scene"
        forged = DeliveryCheckpoint.model_validate(
            body | {"checkpoint_ref": "checkpoint:" + digest(body)}
        )
        await host.archive.save_checkpoint(forged)
        cache_access.clear()
        writes = list(host.archive.writes)
        rejected = await resume(host, forged)
        assert isinstance(rejected, ImageExecutionProtocolFailure)
        assert rejected.code == "PROVENANCE_MISMATCH"
        assert [i.code for i in rejected.issues] == ["DELIVERY_SEAL_MISMATCH"]
        assert cache_access == [] and host.archive.writes == writes
        assert (
            not host.calls["scene_hook"]
            and await host.archive.get_ast((image, "O1")) is None
        )
        assert await host.archive.publication(image) is None
        seal = await host.archive.load_delivery_seal(image)
        assert (
            seal.image_execution_input_digest
            == digest(cp.image)
            != digest(forged.image)
        )

        restored = await resume(host, cp)
        assert restored.code == "REQUIRED_SCENE_HOOK_FAILED"
        assert [i.code for i in restored.issues] == ["MISSING_SCENE_CONTEXT"]
        assert restored.sealed_inference.execution_outcome == "evaluated"
        assert host.archive.writes == writes + ["O1"] and not host.calls["scene_hook"]
        assert cache_access == ["read", "write"]
        assert (await host.archive.publication(image)).result_digest == digest(restored)

    asyncio.run(exercise())


@pytest.mark.parametrize("change", ["outcomes", "subcode"])
def test_resume_cannot_replace_original_n06_with_a_rehashed_checkpoint(change):
    async def exercise():
        h = Host()
        success = await Host(h.bundle).run()
        cp = await pending_second(h, bad_n06=True)
        original = await h.archive.load_delivery_seal(cp.image.image_execution_id)
        assert DeliverySeal.model_validate_json(original.model_dump_json()) == original
        assert original.policy_lock == h.bundle.policy_lock
        assert original.n06_dispatch_identity == cp.archive.n06.key
        assert original.n06_raw_response_ref == cp.archive.n06.raw_response_ref
        assert original.n06_disposition_digest == digest(cp.archive.n06)
        assert [
            (r.target_instance_id, r.content_digest) for r in original.expected_asts
        ] == [(a.summary.target_instance_id, digest(a)) for a in cp.artifacts]
        body = cp.model_dump(exclude={"checkpoint_ref"})
        if change == "outcomes":
            body["archive"]["n06"] = success.archive.n06.model_dump()
        else:
            body["archive"]["n06"]["subcode"] = "n06_output_truncated"
        # The checkpoint author can also recompute a proposed seal.
        forged_seal = DeliverySeal.model_validate(
            original.model_dump()
            | {
                "n06_raw_response_ref": body["archive"]["n06"]["raw_response_ref"],
                "n06_disposition_digest": digest(body["archive"]["n06"]),
                "archive_basis_digest": digest(
                    {k: v for k, v in body["archive"].items() if k != "receipts"}
                ),
            }
        )
        body["delivery_seal_digest"] = forged_seal.seal_digest
        forged = DeliveryCheckpoint.model_validate(
            body | {"checkpoint_ref": "checkpoint:" + digest(body)}
        )
        await h.archive.save_checkpoint(forged)
        await h.archive.save_delivery_seal(original)
        with pytest.raises(ArchiveConflict):
            await h.archive.save_delivery_seal(forged_seal)
        writes, calls = list(h.archive.writes), h.calls.copy()
        with watch_execution() as counters:
            out = await resume(h, forged)
            assert out.code == "PROVENANCE_MISMATCH" and out.comparisons == []
            assert [i.code for i in out.issues] == ["DELIVERY_SEAL_MISMATCH"]
            assert (
                h.archive.writes == writes
                and await h.archive.publication(cp.image.image_execution_id) is None
            )
            final = await resume(h, cp)
        assert not counters and h.calls == calls
        assert h.archive.writes == writes + ["O1"]
        assert (
            final.failure_reason == "n06_json_parse_failed" and final.comparisons == []
        )
        assert final.archive.n06 == cp.archive.n06

    asyncio.run(exercise())


class ReadFaultArchive(Recorder):
    cached_override = None
    substitute_row = None
    hide_target = None

    async def delivered(self, image):
        if self.cached_override is not None:
            return self.cached_override
        return await super().delivered(image)

    async def get_ast(self, key):
        if key[1] == self.hide_target:
            return self.substitute_row
        return await super().get_ast(key)


@pytest.mark.parametrize(
    "fault", ["unrelated-image", "modified-result", "invalid-nested-result"]
)
def test_resume_validates_cached_delivery_against_original_publication(fault):
    async def exercise():
        h = Host()
        store = ReadFaultArchive()
        h.archive = store
        cp = await pending_second(h, bad_n06=False)
        original = await resume(h, cp)
        marker = await store.publication(original.image_execution_id)
        assert PublishedDelivery.model_validate_json(marker.model_dump_json()) == marker
        assert (
            marker.delivery_seal_digest == cp.delivery_seal_digest
            and marker.result_digest == digest(original)
        )
        if fault == "unrelated-image":
            foreign = Host(h.bundle)
            foreign.image = foreign.image.model_copy(
                update={"image_execution_id": fault}
            )
            cached = await foreign.run()
            assert (
                ImageInferenceResult.model_validate_json(
                    cached.model_dump_json()
                ).execution_outcome
                == "evaluated"
            )
        elif fault == "modified-result":
            cached = ImageInferenceResult.model_validate(
                original.model_dump() | {"retryable": True}
            )
        else:
            cached = original.model_copy(
                update={
                    "archive": original.archive.model_copy(update={"image_ref": ""})
                }
            )
        store.cached_override = cached
        writes, calls = list(store.writes), h.calls.copy()
        with watch_execution() as counts:
            bad = await resume(h, cp)
            assert (
                bad.code == "PROVENANCE_MISMATCH"
                and bad.image_execution_id == h.image.image_execution_id
            )
            assert [i.code for i in bad.issues] == ["CACHED_DELIVERY_MISMATCH"]
            store.cached_override = None
            assert await resume(h, cp) == original
        assert not counts and store.writes == writes and h.calls == calls

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "fault",
    [
        "different-store",
        "missing-seal",
        "missing-confirmed",
        "wrong-row",
        "wrong-bytes",
        "noncanonical-bytes",
    ],
)
def test_resume_verifies_logical_archive_and_reads_every_confirmed_target(fault):
    async def exercise():
        h = Host()
        a = ReadFaultArchive("archive-A")
        h.archive = a
        cp = await pending_second(h, bad_n06=True)
        image = h.image.image_execution_id
        key = (image, "O0")
        original_row = a._rows[key]
        if fault == "noncanonical-bytes":
            b = a
            receipt, data = original_row
            a._rows[key] = receipt, b" " + data
            assert (
                TargetASTExecution.model_validate_json(a._rows[key][1])
                == cp.artifacts[0]
            )
        elif fault in ("different-store", "missing-seal"):
            b = ReadFaultArchive(
                "archive-B" if fault == "different-store" else "archive-A"
            )
            await b.save_checkpoint(cp)
        else:
            b = a
            b.hide_target = "O0"
            if fault == "wrong-row":
                b.substitute_row = (cp.archive.receipts[0], cp.artifacts[1])
            elif fault == "wrong-bytes":
                # Same receipt and primary key, different canonical AST.
                different = Host(h.bundle)
                different.override["n05"] = failed
                await different.run()
                _, artifact = await different.archive.get_ast((image, "O0"))
                assert digest(artifact) != cp.archive.receipts[0].content_digest
                b.substitute_row = (cp.archive.receipts[0], artifact)
        writes_a, writes_b = list(a.writes), list(b.writes)
        h.archive = b
        with watch_execution() as counts:
            refused = await resume(h, cp)
            assert refused.code == "PROVENANCE_MISMATCH" and not refused.comparisons
            reason = {
                "different-store": "LOGICAL_ARCHIVE_MISMATCH",
                "missing-seal": "DELIVERY_SEAL_MISMATCH",
            }.get(fault, "CONFIRMED_AST_MISMATCH")
            assert [i.code for i in refused.issues] == [reason]
            assert b.writes == writes_b and await b.publication(image) is None
            h.archive = a
            a.hide_target = None
            if fault == "noncanonical-bytes":
                a._rows[key] = original_row
            final = await resume(h, cp)
        assert (
            not counts
            and final.failure_reason == "n06_json_parse_failed"
            and final.comparisons == []
        )
        assert a.writes == writes_a + ["O1"] and len(final.archive.receipts) == 2

    asyncio.run(exercise())
