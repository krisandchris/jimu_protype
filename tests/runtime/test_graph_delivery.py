"""B06/B09/B10, X06–X08. Real branch barriers, receipt loss and catalog identity."""

import asyncio
import json
import sys
import threading
from collections import Counter
from contextlib import contextmanager

import pytest

from jimu.contracts import (
    ExecutionIssue,
    ImageExecutionProtocolFailure,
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
from tests.bundle_samples import release_sample, select_rules
from tests.graph_samples import graph_bundle
from tests.runtime.graph_host import Host, candidate, failed, jev
from tests.runtime.graph_scenarios import paired_release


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
