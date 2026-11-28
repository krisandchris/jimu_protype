"""Scoring deployments through the publication, binding and runtime boundaries."""

import asyncio
import hashlib
import json

import pytest
from pydantic import ValidationError

from jimu.compiler import compile_bundle
from jimu.contracts import (
    CompiledBundle,
    ImageExecutionProtocolFailure,
    ImageObjectRuleResult,
    ObjectMatchRequest,
    ObjectMatchWireArchiveFailure,
    ScoringToolExecution,
    ToolExecutionEnvelope,
    WireReply,
)
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.object_matching import MATCH_VERSION
from jimu.runtime.orchestrator import resume_delivery
from tests.bundle_samples import engineering_locks, release_sample, select_rules
from tests.control_plane.samples import asset, revise
from tests.graph_samples import graph_settings
from tests.runtime.graph_host import Host, Recorder, failed
from tests.runtime.graph_scenarios import no_observations, paired_release
from tests.runtime.test_graph_delivery import sparse, watch_execution


def bundle(*, threshold=0.6, legacy=False, both=True, release=None):
    release = release or release_sample(variant="aliased")
    policy = revise(asset(release, "ranking"), top_k=1, min_candidate_score=threshold)
    release = select_rules(
        release,
        {"ranking": policy},
        ranking_policy_ref=policy.asset_ref,
        active=["blocked", "parking"] if both else ["parking"],
    )
    settings = graph_settings(release).model_dump()
    if not legacy:
        next(b for b in settings["bindings"] if b["stage"] == "n06")["io_version"] = (
            MATCH_VERSION
        )
    compiled = compile_bundle(
        release.model_dump_json(),
        compiler_version="M3.1/2",
        engineering_manifest=engineering_locks(),
        graph_settings=settings,
    )
    assert compiled.bundle, compiled.errors
    return CompiledBundle.model_validate_json(compiled.bundle.model_dump_json())


class ScoreHost(Host):
    io_version = MATCH_VERSION

    async def invoke(self, req):
        task = req.logical.payload
        assert isinstance(task, ObjectMatchRequest)
        rows = [
            {
                "object_id": o.object_id,
                "target_index": o.target_index,
                "scores": [{"rule_index": i, "score": 0.6} for i in o.rule_set_index],
            }
            for o in task.objects
        ]
        if self.reverse:
            for row in rows:
                row["scores"].reverse()
            rows.reverse()
        wire = {
            "protocol_version": MATCH_VERSION,
            "image_execution_id": task.image_execution_id,
            "request_digest": req.key.logical_request_digest,
            "objects": rows,
        }
        return await self._reply(req, WireReply(key=req.key, raw_text=json.dumps(wire)))


def change_packet(h, change):
    def reply(req, response):
        body = json.loads(response.raw_text)
        change(body)
        return response.model_copy(update={"raw_text": json.dumps(body)})

    h.override["n06"] = reply


def run(h):
    res = asyncio.run(h.run())
    assert isinstance(res, ImageObjectRuleResult), res
    assert ImageObjectRuleResult.model_validate_json(res.model_dump_json()) == res
    return res


@pytest.mark.parametrize(
    "threshold,scores,expected",
    [
        (0.6, [0.5999, 0.60], [1]),
        (0.6, [0.60, 0.6001], [1, 0]),
        (0.6, [0.60, 0.60], [0, 1]),
        (0.0, [0, 0], [0, 1]),
        (1.0, [0.9999, 1], [1]),
        (0.6, [0, 0.5999], []),
    ],
)
def test_published_threshold_inclusive_all_matches_even_above_old_k(
    threshold, scores, expected
):
    h = ScoreHost(bundle(threshold=threshold))

    def set_scores(body):
        for obj in body["objects"]:
            for row in obj["scores"]:
                row["score"] = scores[row["rule_index"]]

    change_packet(h, set_scores)
    with watch_execution() as calls:
        res = run(h)
    obs = res.archive.n06
    assert (res.execution_outcome, res.comparisons) == ("object_rule_matching", [])
    assert (
        calls["ast"] == 2
        and calls["compare"] == calls["parse"] == 0
        and h.calls["n06"] == 1
    )
    assert len(res.archive.receipts) == 2
    assert obs.task.ranking_policy.asset_ref == h.bound.policy_lock.ranking_policy_ref
    assert (
        obs.task.ranking_policy.min_candidate_score == threshold
        and obs.task.ranking_policy.top_k == 1
    )
    for obj in res.objects:
        assert obj.status == "evaluated" and [s.score for s in obj.raw_scores] == scores
        assert [s.rule_index for s in obj.matched_rules] == expected


def test_legacy_slot_still_runs_wp_a2_top_k_and_independent_mapping():
    h = Host(bundle(legacy=True))
    with watch_execution() as calls:
        out = asyncio.run(h.run())
    assert out.execution_outcome == "evaluated" and calls["compare"] == 2
    assert len(out.comparisons[0].jev_judgment.active_ranking) == 1
    assert len(out.comparisons[0].jev_judgment.raw_ranking) == 2
    assert out.comparisons[1].jev_judgment.top_verdict == "NON_VIOLATION"
    assert (
        "objects" not in out.model_dump() and "protocol_version" not in out.model_dump()
    )


def test_sparse_low_missing_unissued_objects_keep_three_distinct_dispositions():
    h = ScoreHost(bundle(both=False))
    sparse(h)

    def change(body):
        a, b = body["objects"]
        assert (a["target_index"], b["target_index"]) == (0, 2)
        a["scores"][0]["score"] = 0.5999
        b["scores"] = []
        body["objects"].reverse()

    change_packet(h, change)
    res = run(h)
    assert res.target_count == 3 and res.rule_evaluation_count == 2
    assert [
        (o.object_id, o.target_index, o.status, o.matched_rules, o.error_codes)
        for o in res.objects
    ] == [
        ("O0", 0, "evaluated", [], []),
        ("O1", 1, "not_dispatched", None, []),
        ("O2", 2, "undetermined", None, ["missing_score"]),
    ]


@pytest.mark.parametrize(
    "error,alter",
    [
        ("duplicate_score", lambda r: r["scores"].append(r["scores"][0])),
        (
            "unassigned_rule",
            lambda r: r["scores"].append({"rule_index": 19, "score": 1}),
        ),
        ("object_index_mismatch", lambda r: r.update(target_index=1)),
        ("invalid_object", lambda r: r.update(unknown_key=True)),
        ("duplicate_object", None),
        ("object_missing", None),
    ]
    + [
        ("invalid_score", lambda r, value=v: r["scores"][0].update(score=value))
        for v in (True, "0.6", float("nan"), float("inf"), -0.01, 1.1, None)
    ],
)
def test_known_object_fault_never_publishes_partial_matches(error, alter):
    h = ScoreHost(bundle())

    def change(body):
        if error == "duplicate_object":
            body["objects"].append(body["objects"][0])
        elif error == "object_missing":
            body["objects"].pop(0)
        else:
            alter(body["objects"][0])

    change_packet(h, change)
    out = run(h)
    bad, ok = out.objects
    assert out.status == "succeeded" and bad.status == "undetermined"
    assert bad.matched_rules is None and error in bad.error_codes
    assert ok.status == "evaluated" and len(ok.matched_rules) == 2


@pytest.mark.parametrize(
    "failure",
    [
        "unknown_object",
        "response_identity_mismatch",
        "response_invalid",
        "dispatch_failed",
        "output_truncated",
    ],
)
def test_graph_score_failure_retains_all_asts_and_no_match_sets(failure):
    h = ScoreHost(bundle())
    if failure == "dispatch_failed":
        h.override["n06"] = failed
    elif failure == "output_truncated":
        h.override["n06"] = lambda q, r: r.model_copy(update={"output_truncated": True})
    elif failure == "response_invalid":
        h.override["n06"] = lambda q, r: r.model_copy(
            update={"raw_text": '{"objects":[],"objects":[]}'}
        )
    elif failure == "unknown_object":
        change_packet(h, lambda b: b["objects"][0].update(object_id="foreign"))
    else:
        change_packet(h, lambda b: b.update(image_execution_id="another-image"))
    out = run(h)
    assert (out.failure_code, out.failure_reason, out.comparisons) == (
        "n06_failed",
        failure,
        [],
    )
    assert [o.error_codes for o in out.objects] == [[failure], [failure]]
    assert (
        all(o.matched_rules is None for o in out.objects)
        and len(out.archive.receipts) == 2
    )


def test_shuffled_wire_resolves_by_object_and_rule_identity():
    b = bundle()
    out = run(ScoreHost(b))
    rev = run(ScoreHost(b, reverse=True))
    assert canonical_bytes(out.objects) == canonical_bytes(rev.objects)
    assert out.archive.n06.raw_response_ref != rev.archive.n06.raw_response_ref
    assert (
        out.archive.n06.task.model_dump_json() == rev.archive.n06.task.model_dump_json()
    )


def test_crossed_n06_slot_and_independent_threshold_lock_rejected_before_callbacks():
    h = ScoreHost(bundle())
    old = Host(bundle(legacy=True))
    slots = list(h.registry.slots.values())
    from jimu.runtime.adapters import InstalledSlot

    for i, s in enumerate(slots):
        if s.descriptor.stage == "n06":
            slots[i] = InstalledSlot(s.descriptor, old, old)
    assert (
        asyncio.run(h.run(registry=h.install(slots=slots))).code
        == "ENGINEERING_LOCK_MISMATCH"
    )
    assert asyncio.run(old.run(registry=h.registry)).code == "ENGINEERING_LOCK_MISMATCH"
    lock = h.bound.policy_lock.model_dump()
    lock["ranking_policy_ref"]["content_hash"] = digest("other")
    assert (
        asyncio.run(
            h.run(policy_lock=type(h.bound.policy_lock).model_validate(lock))
        ).code
        == "PROVENANCE_MISMATCH"
    )
    assert not h.calls and not old.calls


def test_receipt_recovery_uses_original_scores_policy_and_only_one_model_dispatch():
    async def exercise():
        h = ScoreHost(bundle())

        async def fail_second(key, artifact):
            if key[1] == "O1":
                raise OSError("offline receipt fault")

        h.archive.on_put = fail_second
        with watch_execution() as watched:
            failed_result = await h.run()
            obs = failed_result.observed_n06
            assert (
                failed_result.code == "ARCHIVE_WRITE_FAILED"
                and failed_result.pending_target_ids == ["O1"]
            )
            h.archive.on_put = None
            kwargs = dict(bound=h.bound, registry=h.registry, archive=h.archive)
            complete = await resume_delivery(failed_result.checkpoint_ref, **kwargs)
            cached = await resume_delivery(failed_result.checkpoint_ref, **kwargs)
        assert isinstance(complete, ImageObjectRuleResult) and complete == cached
        assert (
            complete.archive.n06 == obs
            and obs.task.ranking_policy.asset_ref
            == h.bound.policy_lock.ranking_policy_ref
        )
        assert complete.objects == obs.objects and len(complete.archive.receipts) == 2
        assert h.archive.writes.count("O1") == 2 and h.archive.writes.count("O0") == 1
        assert h.calls["n06"] == 1 and watched["ast"] == 2 and watched["compare"] == 0

    asyncio.run(exercise())


def test_only_final_own_observations_and_assigned_global_or_local_tool_runs():
    h = ScoreHost(bundle(release=paired_release(split=True)))

    def fail_one(req, reply):
        entry = req.logical.payload.entry
        if (
            entry.target_instance_id == "O0"
            and entry.input_binding.get("source") == "blocked"
        ):
            return failed(req, reply)
        return reply

    h.override["n05"] = fail_one
    res = run(h)
    rows = res.archive.n06.task.objects
    for t in rows:
        assert t.evidence and all(
            f.fact_ref.target_instance_id == t.object_id
            and f.execution_ref == res.final_attempt_id
            for f in t.evidence
        )
        assert {r.outcome.target_instance_id for r in t.tool_res} == {None, t.object_id}
        assert all(
            r.outcome.n05_execution_id == res.n05_execution_ref for r in t.tool_res
        )
        assert len({r.outcome.entry_id for r in t.tool_res}) == len(t.tool_res)
    assert (
        rows[0].unavailable_rule_indices == [0] and not rows[1].unavailable_rule_indices
    )
    assert (
        res.objects[0].error_codes == ["input_unavailable"]
        and res.objects[0].matched_rules is None
    )
    assert res.objects[1].status == "evaluated"


def test_group_members_geometry_and_actual_pairs_use_a_shared_rule_catalog():
    h = ScoreHost(bundle())

    def add_group(req, reply):
        first, second = reply.grounding.rows
        group = first.model_copy(
            update=dict(
                target_ref_index=2,
                target_instance_id="G",
                visual_anchor="region/G",
                target_kind="OBJECT_GROUP",
                bbox=None,
                member_target_ids=[second.target_instance_id, first.target_instance_id],
            )
        )
        return reply.model_copy(
            update={
                "grounding": reply.grounding.model_copy(
                    update={"rows": [group, second, first]}
                )
            }
        )

    h.override["n03"] = add_group
    res = run(h)
    task = res.archive.n06.task
    assert [(o.object_id, o.rule_set_index) for o in task.objects] == [
        ("O0", [0, 1]),
        ("O1", [0, 1]),
        ("G", [1]),
    ]
    assert [r.category_id for r in task.rule_set] == ["blocked", "parking"]
    group = task.objects[2]
    assert group.box == [0, 0, 11, 11] and [
        m.target_instance_id for m in group.members
    ] == ["O0", "O1"]
    assert res.rule_evaluation_count == 5 and h.calls["n06"] == 1


def test_zero_candidates_skips_n06_and_retains_grounded_object_counts():
    h = ScoreHost(bundle())

    def different_subject(req, reply):
        rows = [
            r.model_copy(
                update={"subject_ref": h.bundle.rules[0].applicable_subject_refs[1]}
            )
            for r in reply.grounding.rows
        ]
        return reply.model_copy(
            update={"grounding": reply.grounding.model_copy(update={"rows": rows})}
        )

    h.override["n03"] = different_subject
    res = run(h)
    assert (res.execution_outcome, res.target_count, res.rule_evaluation_count) == (
        "clean_frame",
        2,
        0,
    )
    assert h.calls["n06"] == 0 and res.archive.n06 is None
    assert [(o.status, o.raw_scores, o.matched_rules) for o in res.objects] == [
        ("not_dispatched", [], None)
    ] * 2


def test_legal_unknown_remains_a_fact_and_can_be_scored():
    h = ScoreHost(bundle())

    def unknown(req, reply):
        wire = json.loads(reply.raw_text)
        for row in wire["results"]:
            for f in row["fields"]:
                if f["field_key"] == "visible":
                    f.update(status="unknown", value=None, reason="occluded")
        return reply.model_copy(update={"raw_text": json.dumps(wire)})

    h.override["n04"] = unknown
    res = run(h)
    assert all(o.status == "evaluated" for o in res.objects)
    for t in res.archive.n06.task.objects:
        assert not t.unavailable_rule_indices
        assert [f.status for f in t.evidence if f.fact_ref.field_key == "visible"] == [
            "UNKNOWN"
        ]


@pytest.mark.parametrize(
    "tamper", ["score", "threshold", "box", "fact", "old_protocol"]
)
def test_formal_result_rejects_rewritten_scores_locks_geometry_and_evidence(tamper):
    res = run(ScoreHost(bundle()))
    data = res.model_dump()
    task = data["archive"]["n06"]["task"]
    if tamper == "score":
        for copy in (data, data["archive"]["n06"]):
            copy["objects"][0]["matched_rules"].clear()
    elif tamper == "threshold":
        task["ranking_policy"]["min_candidate_score"] = 1.0
    elif tamper == "box":
        task["objects"][0]["box"] = [1, 2, 3, 4]
    elif tamper == "fact":
        task["objects"][0]["evidence"].pop()
    else:
        data["execution_outcome"] = "evaluated"
    with pytest.raises(ValueError):
        ImageObjectRuleResult.model_validate(data)


class ScoreWireFaultArchive(Recorder):
    """A real in-memory archive that fails only on the inner score wire."""

    def __init__(self, fault):
        super().__init__()
        self.fault = fault
        self.score_writes = []

    def put_wire(self, data):
        if data.startswith(b"{") and set(json.loads(data)) == {
            "protocol_version",
            "image_execution_id",
            "request_digest",
            "objects",
        }:
            self.score_writes.append(data)
            if self.fault == "wrong_ref":
                return "sha256:" + "0" * 64
            if self.fault == "io_error":
                raise OSError("injected score storage failure")
            if self.fault == "not_committed":
                return "sha256:" + hashlib.sha256(data).hexdigest()
            if self.fault == "corrupt_bytes":
                ref = super().put_wire(data)
                self.wires[ref] = b"corrupt"
                return ref
        return super().put_wire(data)


@pytest.mark.parametrize(
    "fault,code",
    [
        ("wrong_ref", "score_wire_archive_digest_mismatch"),
        ("io_error", "score_wire_archive_write_failed"),
        ("not_committed", "score_wire_archive_write_failed"),
        ("corrupt_bytes", "score_wire_archive_digest_mismatch"),
    ],
)
@pytest.mark.parametrize("pending_ast", [False, True])
def test_score_wire_archive_failure_keeps_ast_and_never_publishes_matches(
    fault, code, pending_ast
):
    async def exercise():
        host = ScoreHost(bundle(release=paired_release(split=True)))
        store = host.archive = ScoreWireFaultArchive(fault)
        image_id = host.image.image_execution_id

        async def fail_second(key, artifact):
            if key[1] == "O1":
                raise OSError("second AST unavailable")

        if pending_ast:
            store.on_put = fail_second
        with watch_execution() as calls:
            final = await host.run()
            if pending_ast:
                assert isinstance(final, ImageExecutionProtocolFailure)
                assert (
                    ImageExecutionProtocolFailure.model_validate_json(
                        final.model_dump_json()
                    )
                    == final
                )
                assert final.code == "ARCHIVE_WRITE_FAILED"
                assert final.pending_target_ids == ["O1"]
                assert [r.target_instance_id for r in final.confirmed_receipts] == [
                    "O0"
                ]
                assert final.observed_n06.subcode == code
                assert await store.delivered(image_id) is None
                checkpoint = final.checkpoint_ref
                original = final.observed_n06
                store.on_put = None
                kwargs = dict(bound=host.bound, registry=host.registry, archive=store)
                final = await resume_delivery(checkpoint, **kwargs)
                cached = await resume_delivery(checkpoint, **kwargs)
                assert final == cached and final.archive.n06 == original
            assert (
                calls["ast"] == 2 and calls["compare"] == 0 and host.calls["n06"] == 1
            )
        assert isinstance(final, ImageObjectRuleResult)
        assert (
            ImageObjectRuleResult.model_validate_json(final.model_dump_json()) == final
        )
        assert (final.status, final.failure_code, final.failure_reason) == (
            "failed",
            "n06_failed",
            code,
        )
        assert final.execution_outcome is None and final.comparisons == []
        record = final.archive.n06
        assert isinstance(record, ObjectMatchWireArchiveFailure)
        assert len(store.score_writes) == 1
        expected = "sha256:" + hashlib.sha256(store.score_writes[0]).hexdigest()
        assert (
            record.expected_wire_digest == expected and record.raw_response_ref is None
        )
        assert (await store.load_delivery_seal(image_id)).n06_raw_response_ref is None
        assert [
            (issue.code, issue.source_ref)
            for issue in final.archive.issues
            if issue.stage == "n06"
        ] == [(code, record.key.logical_request_digest)]
        assert len(final.objects) == 2 and all(
            (o.status, o.raw_scores, o.matched_rules, o.error_codes)
            == ("undetermined", [], None, [code])
            for o in final.objects
        )
        assert [r.target_instance_id for r in final.archive.receipts] == ["O0", "O1"]
        for receipt in final.archive.receipts:
            saved, artifact = await store.get_ast(
                (image_id, receipt.target_instance_id)
            )
            assert saved == receipt and digest(artifact) == receipt.content_digest
        assert sorted(store.writes) == (
            ["O0", "O1", "O1"] if pending_ast else ["O0", "O1"]
        )
        assert await store.delivered(image_id) == final
        assert (await store.publication(image_id)).result_digest == digest(final)
        # A diagnostic hash must not be promoted to a readable reference.
        invalid = final.model_dump()
        invalid["archive"]["n06"]["raw_response_ref"] = expected
        with pytest.raises(ValidationError):
            ImageObjectRuleResult.model_validate_json(json.dumps(invalid))

    asyncio.run(exercise())


@pytest.mark.parametrize("published", [False, True])
def test_recovery_refuses_missing_committed_score_wire_before_transfers_or_cache(
    published,
):
    async def exercise():
        host = ScoreHost(bundle())

        async def fail_second(key, artifact):
            if key[1] == "O1":
                raise OSError("missing receipt")

        host.archive.on_put = fail_second
        with watch_execution() as calls:
            pending = await host.run()
            assert (
                pending.code == "ARCHIVE_WRITE_FAILED"
                and pending.pending_target_ids == ["O1"]
            )
            host.archive.on_put = None
            kwargs = dict(
                archive=host.archive, registry=host.registry, bound=host.bound
            )
            if published:
                assert (
                    await resume_delivery(pending.checkpoint_ref, **kwargs)
                ).status == "succeeded"
            previous_writes = host.archive.writes.copy()
            raw = host.archive.wires.pop(pending.observed_n06.raw_response_ref)
            refused = await resume_delivery(pending.checkpoint_ref, **kwargs)
            assert refused.code == "PROVENANCE_MISMATCH"
            assert [i.code for i in refused.issues] == [
                "SCORE_WIRE_ARCHIVE_WRITE_FAILED"
            ]
            assert host.archive.writes == previous_writes
            assert host.archive.put_wire(raw) == pending.observed_n06.raw_response_ref
            recovered = await resume_delivery(pending.checkpoint_ref, **kwargs)
            assert (
                recovered.status == "succeeded"
                and recovered.objects == pending.observed_n06.objects
            )
        assert host.calls["n06"] == 1 and calls["ast"] == 2

    asyncio.run(exercise())


def test_scored_tool_assignments_round_trip_against_issued_bundle_and_final_runs():
    host = ScoreHost(bundle(release=paired_release(split=True)))
    result = run(host)
    record = result.archive.n05
    assert isinstance(record, ScoringToolExecution)
    assert record.issued_bundle == host.bundle
    assert record.issued_bundle.bundle_hash == result.archive.bound.bundle_digest
    assert (
        record.summary.compiled_tool_plan_digest
        == host.bundle.n05_plan.compiled_tool_plan_digest
    )
    assert len(record.entries) == 5
    left, right = result.archive.n06.task.objects
    tools = {r.outcome.entry_id: r for r in record.entries}
    for task in (left, right):
        assert sorted(t.rule_set_index for t in task.tool_res) == [[0], [0, 1], [1]]
        for t in task.tool_res:
            assert tools[t.outcome.entry_id].outcome == t.outcome
            assert (
                sorted(tools[t.outcome.entry_id].facts, key=lambda f: f.fact_id)
                == t.facts
            )
            if t.rule_set_index == [0, 1]:
                assert t.outcome.target_instance_id is None
            else:
                assert t.outcome.target_instance_id == task.object_id
    common = {t.outcome.entry_id for t in left.tool_res} & {
        t.outcome.entry_id for t in right.tool_res
    }
    assert common == {
        t.outcome.entry_id
        for t in left.tool_res
        if t.outcome.target_instance_id is None
    }
    assert len(common) == 1


@pytest.mark.parametrize(
    "change",
    [
        "drop_all",
        "drop_one",
        "wrong_rule",
        "partial_global",
        "other_target",
        "missing_bundle",
        "foreign_bundle",
        "rewrite_sources",
        "missing_final_fact",
    ],
)
def test_scored_tool_readback_rejects_incomplete_or_misattributed_assignments(change):
    host = ScoreHost(bundle(release=paired_release(split=True)))
    result = run(host)
    data = json.loads(result.model_dump_json())
    archive = data["archive"]
    record = archive["n05"]
    left, right = archive["n06"]["task"]["objects"]
    local = next(t for t in left["tool_res"] if t["rule_set_index"] == [0])
    shared = next(t for t in left["tool_res"] if t["rule_set_index"] == [0, 1])
    if change == "drop_all":
        left["tool_res"].clear()
    elif change == "drop_one":
        left["tool_res"].remove(local)
    elif change == "wrong_rule":
        local["rule_set_index"] = [1]
    elif change == "partial_global":
        shared["rule_set_index"] = [0]
    elif change == "other_target":
        left["tool_res"][left["tool_res"].index(local)] = next(
            t for t in right["tool_res"] if t["rule_set_index"] == [0]
        )
    elif change == "missing_bundle":
        del record["issued_bundle"]
    elif change == "foreign_bundle":
        # Same tool plan, genuinely compiled elsewhere under a different threshold.
        other = bundle(release=paired_release(split=True), threshold=0.4)
        assert (
            other.n05_plan == host.bundle.n05_plan
            and other.bundle_hash != host.bundle.bundle_hash
        )
        record["issued_bundle"] = other.model_dump()
    elif change == "rewrite_sources":
        plan = record["issued_bundle"]["n05_plan"]
        step = next(s for s in plan["steps"] if len(s["sources"]) == 2)
        step["sources"].pop()
        plan["compiled_tool_plan_digest"] = digest(
            [plan["compiler_version"], plan["steps"]]
        )
    else:
        local["facts"].clear()
    assert (
        len(record["entries"]) == 5
        and archive["n06"]["key"] == result.archive.n06.key.model_dump()
    )
    with pytest.raises(ValidationError):
        ImageObjectRuleResult.model_validate_json(json.dumps(data))


def empty_tool_view(result):
    """Build a self-consistent empty runtime view under the original dispatch key."""
    data = result.model_dump()
    archive = data["archive"]
    image = data["image_execution_id"]
    plan = archive["plan"]
    base = plan["base"]
    physical = base["tool_plan"]
    compiled = digest(["M3.1/2", []])
    physical.update(
        entries=[],
        compiled_tool_plan_digest=compiled,
        runtime_tool_plan_hash=digest([compiled, image, []]),
    )
    del base["target_planning_snapshot_hash"]
    base["target_planning_snapshot_hash"] = digest(base)
    plan["edges"] = []
    plan["edge_digest"] = digest(["M3.1/physical-edges/1", []])
    plan["plan_digest"] = digest(
        [
            "M3.1/image-plan/1",
            image,
            archive["deployment_digest"],
            base["bundle_digest"],
            archive["image_input_digest"],
            base["target_planning_snapshot_hash"],
            base["target_catalog"]["catalog_digest"],
            plan["n06_request_catalog"]["catalog_digest"],
            plan["mapping_digest"],
            plan["edge_digest"],
        ]
    )
    execution = "n05:" + digest(
        [image, plan["plan_digest"], physical["runtime_tool_plan_hash"]]
    )
    archive["n05"] = {
        "summary": {
            "image_execution_id": image,
            "execution_id": execution,
            "compiled_tool_plan_digest": compiled,
            "runtime_tool_plan_hash": physical["runtime_tool_plan_hash"],
            "final_status": "skipped",
        },
        "entries": [],
    }
    data["n05_execution_ref"] = execution
    for attempt in archive["n04"]["attempts"]:
        attempt["plan_digest"] = plan["plan_digest"]
    task = archive["n06"]["task"]
    task.update(plan_digest=plan["plan_digest"], n05_execution_id=execution)
    for obj in task["objects"]:
        obj["tool_res"] = []
    for node in archive["nodes"]:
        if node["stage"] in ("planner", "ast"):
            node["source_ref"] = plan["plan_digest"]
        if node["stage"] == "n05":
            node.update(status="skipped", source_ref=execution)
    return data


def test_signed_n05_slot_refuses_whole_empty_tool_view_under_original_key():
    result = run(ScoreHost(bundle(release=paired_release(split=True))))
    assert len(result.archive.n05.entries) == 5
    data = empty_tool_view(result)
    archive = data["archive"]
    assert "issued_bundle" not in archive["n05"] and not archive["n05"]["entries"]
    assert archive["bound"] == result.archive.bound.model_dump()
    assert archive["bundle_digest"] == result.archive.bound.bundle_digest
    assert archive["n06"]["key"] == result.archive.n06.key.model_dump()
    assert [o["status"] for o in data["objects"]] == ["evaluated", "evaluated"]
    # Both independently valid empty records still lack the proof required by the lock.
    type(result.archive.plan).model_validate(archive["plan"])
    ToolExecutionEnvelope.model_validate(archive["n05"])
    with pytest.raises(
        ValidationError, match="signed deployment and scoring tool proof disagree"
    ):
        ImageObjectRuleResult.model_validate_json(json.dumps(data))


def test_signed_idle_n05_slot_authenticates_even_a_genuinely_empty_compiled_plan():
    h = ScoreHost(bundle(release=no_observations("constant")))
    assert (
        any(b.stage == "n05" for b in h.bound.bindings) and not h.bundle.n05_plan.steps
    )
    result = run(h)
    n05 = result.archive.n05
    assert n05.issued_bundle == h.bundle and n05.entries == [] and h.calls["n05"] == 0
    assert result.status == "succeeded" and all(
        o.status == "evaluated" for o in result.objects
    )
    data = result.model_dump()
    del data["archive"]["n05"]["issued_bundle"]
    with pytest.raises(
        ValidationError, match="signed deployment and scoring tool proof disagree"
    ):
        ImageObjectRuleResult.model_validate_json(json.dumps(data))


def test_scoring_deployment_without_tool_slots_keeps_the_original_empty_envelope():
    release = select_rules(no_observations("constant"), {}, tool_refs=[])
    release = type(release)(
        release=release.release,
        assets=[a for a in release.assets if a.asset_type != "tool"],
    )
    h = ScoreHost(bundle(release=release))
    assert all(b.stage != "n05" for b in h.bound.bindings)
    final = run(h)
    assert final.status == "succeeded" and h.calls["n05"] == 0
    assert type(final.archive.n05) is ToolExecutionEnvelope
    assert final.archive.n05.entries == []
    assert final.archive.n05.summary.compiled_tool_plan_digest == digest(["M3.1/2", []])
    assert set(final.archive.n05.model_dump()) == {"summary", "entries"}
