"""B02–04 and X01–02. Preflight has no observable execution side effects."""

import asyncio

import pytest

from jimu.compiler import compile_bundle
from jimu.contracts import (
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    MatchedRuleSet,
    N01TechnicalFailure,
)
from jimu.contracts.canonical import digest
from jimu.runtime.adapters import InstalledSlot
from jimu.runtime.bindings import bind_deployment
from tests.bundle_samples import engineering_locks, materialize, release_sample
from tests.graph_samples import graph_bundle, graph_settings, pin
from tests.runtime.graph_host import Host, failed


def run(h, **kw):
    return asyncio.run(h.run(**kw))


def no_calls(h):
    assert (
        not h.calls and not h.requests and not h.archive.staged and not h.archive.wires
    )


def test_x01_locks_registry_identity_compatible_role_swap_and_legacy_replay():
    from jimu.runtime import adjudicate_bundle_target
    from tests.bundle_samples import image_plan
    from tests.runtime.test_compiled_bundle_closure import final_inputs, outputs

    release = release_sample(variant="aliased")
    h = Host()
    other = h.install(name="other")
    h.override["n06"] = lambda q, r: r.model_copy(update={"raw_text": "{"})
    for registry in (other, h.install(revision="2")):
        denial = run(h, registry=registry)
        assert (
            denial.code == "ENGINEERING_LOCK_MISMATCH" and denial.stage == "preflight"
        )
        no_calls(h)
    settings = graph_settings(release)
    data = settings.model_dump()
    slots = {r["stage"]: r for r in data["bindings"]}
    slots["n02"]["implementation_ref"], slots["n03"]["implementation_ref"] = (
        slots["n03"]["implementation_ref"],
        slots["n02"]["implementation_ref"],
    )
    swapped = compile_bundle(
        release,
        compiler_version="M3.1/2",
        engineering_manifest=engineering_locks(),
        graph_settings=data,
    )
    assert swapped.bundle is not None
    b = Host(swapped.bundle)
    assert b.bound.deployment_digest != h.bound.deployment_digest
    assert run(b, bound=h.bound).code == "ENGINEERING_LOCK_MISMATCH"
    no_calls(b)
    old = materialize(release)
    old_plan = image_plan(old)
    rows = []
    old_result = adjudicate_bundle_target(
        old,
        **final_inputs(old, old_plan),
        raw_n06=outputs(old, old_plan),
        archive_ast=rows.append,
    )
    assert old_result.comparison_status == "AGREE_TOP1" and len(rows) == 1
    for rejection in (
        bind_deployment(
            old,
            expected_bundle_digest=old.bundle_hash,
            policy_lock=old.policy_lock,
            registry=h.registry,
        ),
        run(h, bundle=old, expected_bundle_digest=old.bundle_hash),
    ):
        assert rejection.code == "UNSUPPORTED_BUNDLE_VERSION"
    no_calls(h)


@pytest.mark.parametrize(
    "damage",
    [
        "adapter",
        "renderer",
        "model",
        "tool",
        "missing",
        "wrong_role",
        "quality",
        "policy",
        "bundle",
        "bound",
        "expected",
    ],
)
def test_b04_engineering_damage_precedes_every_callback(damage):
    h = Host()
    kw = {}
    rows = list(h.registry.slots.values())
    if damage in ("adapter", "renderer", "model", "tool", "missing", "wrong_role"):
        key = ("n05", "detection") if damage == "tool" else ("n02", "n02")
        slot = h.registry.slots[key]
        idx = rows.index(slot)
        if damage == "missing":
            rows.pop(idx)
        else:
            b = slot.descriptor
            field = {
                "adapter": "adapter_ref",
                "renderer": "renderer_ref",
                "model": "model_binding_ref",
                "tool": "implementation_ref",
                "wrong_role": "slot_id",
            }[damage]
            value = (
                "wrong"
                if damage == "wrong_role"
                else getattr(b, field).model_copy(
                    update={"content_hash": digest("other")}
                )
            )
            rows[idx] = InstalledSlot(
                b.model_copy(update={field: value}), slot.adapter, slot.renderer
            )
        kw["registry"] = h.install(slots=rows)
    elif damage == "quality":
        m = h.bundle.engineering_manifest
        q = m.image_quality_policy.model_copy(update={"degraded_action": "continue"})
        kw["bundle"] = h.bundle.model_copy(
            update={
                "engineering_manifest": m.model_copy(update={"image_quality_policy": q})
            }
        )
    elif damage == "policy":
        lock = h.bundle.policy_lock
        kw["policy_lock"] = lock.model_copy(update={"mapping_policy_ref": pin("wrong")})
    elif damage == "expected":
        kw["expected_bundle_digest"] = digest("wrong")
    elif damage == "bundle":
        kw["bundle"] = h.bundle.model_copy(update={"bundle_hash": digest("wrong")})
    else:
        kw["bound"] = h.bound.model_copy(
            update={"execution_config_digest": digest("different")}
        )
    denial = run(h, **kw)
    assert denial.code == (
        "BUNDLE_DIGEST_MISMATCH"
        if damage in ("quality", "bundle", "expected")
        else "PROVENANCE_MISMATCH"
        if damage == "policy"
        else "ENGINEERING_LOCK_MISMATCH"
    )
    no_calls(h)
    with pytest.raises(ValueError, match="ambiguous"):
        h.install(slots=[rows[0], rows[0]])


def early(h, mode):
    if mode == "quality":
        h.override["n01"] = lambda q, r: r.model_copy(
            update={"quality": r.quality.model_copy(update={"status": "rejected"})}
        )
    elif mode == "no_rules":
        h.override["n02"] = lambda q, r: r.model_copy(
            update={"matched": MatchedRuleSet(matches=[])}
        )
    elif mode in ("no_targets", "no_evaluations"):

        def ground(q, r):
            rows = (
                []
                if mode == "no_targets"
                else [
                    r.grounding.rows[0].model_copy(
                        update={
                            "subject_ref": h.bundle.rules[0].applicable_subject_refs[1]
                        }
                    )
                ]
            )
            return r.model_copy(
                update={"grounding": r.grounding.model_copy(update={"rows": rows})}
            )

        h.override["n03"] = ground


@pytest.mark.parametrize(
    ("mode", "targets", "evals", "viols", "n03"),
    [
        ("quality", None, 0, None, 0),
        ("no_rules", 0, 0, 0, 0),
        ("no_targets", 0, 0, 0, 1),
        ("no_evaluations", 1, 0, 0, 1),
        ("evaluated", 2, 4, None, 1),
    ],
)
def test_b02_b03_x02_required_hook_wraps_the_exact_sealed_inference(
    mode, targets, evals, viols, n03
):
    h = Host()
    baseline = Host(h.bundle)
    early(h, mode)
    early(baseline, mode)
    success = run(baseline)
    h.override["scene_hook"] = failed
    rejected = run(h)
    assert (
        isinstance(rejected, ImageExecutionProtocolFailure)
        and rejected.code == "REQUIRED_SCENE_HOOK_FAILED"
    )
    assert (
        len(rejected.hook_receipts) == 1
        and rejected.hook_receipts[0].status == "failed"
    )
    sealed = rejected.sealed_inference
    assert sealed == success.model_copy(update={"hook_receipts": []})
    assert ImageInferenceResult.model_validate_json(sealed.model_dump_json()) == sealed
    assert (
        sealed.target_count,
        sealed.rule_evaluation_count,
        sealed.violation_count,
    ) == (targets, evals, viols)
    assert h.calls["n03"] == n03 and h.calls["scene_hook"] == 1
    if mode != "evaluated":
        assert all(h.calls[k] == 0 for k in ("n04", "n05", "n06"))
        assert h.archive.staged == [] and sealed.comparisons == []
    if mode in ("no_rules", "no_targets", "no_evaluations"):
        assert (sealed.status, sealed.execution_outcome, sealed.failure_reason) == (
            "succeeded",
            "clean_frame",
            "NO_MATCHED_RULES_OR_NO_ACTIVE_EVALUATIONS",
        )
        assert (
            not sealed.archive.plan.base.observation_tasks
            and not sealed.archive.plan.base.tool_plan.entries
        )
        assert sealed.archive.plan.plan_digest
    if mode == "evaluated":
        assert len(sealed.comparisons) == len(sealed.archive.receipts) == 2


@pytest.mark.parametrize("action", ["continue", "reject"])
def test_b02_degraded_policy_and_optional_hook(action):
    m = engineering_locks()
    q = m.image_quality_policy.model_dump(exclude={"content_hash"}) | {
        "degraded_action": action
    }
    m = type(m).model_validate(
        m.model_dump()
        | {
            "image_quality_policy": q | {"content_hash": digest(q)},
            "scene_hooks": [m.scene_hooks[0].model_dump() | {"required": False}],
        }
    )
    h = Host(graph_bundle(manifest=m))
    h.override["n01"] = lambda q, r: r.model_copy(
        update={"quality": r.quality.model_copy(update={"status": "degraded"})}
    )
    h.override["scene_hook"] = failed
    out = run(h)
    assert (
        out.archive.quality.status == "degraded"
        and out.hook_receipts[0].required is False
    )
    assert out.warnings[-1].stage == "scene_hook" and h.calls["n02"] == (
        action == "continue"
    )
    assert out.status == ("succeeded" if action == "continue" else "rejected")


@pytest.mark.parametrize("stage", ["n01", "n02", "n03"])
def test_b02_b03_technical_failures_remain_typed(stage):
    h = Host()
    h.override[stage] = failed
    out = run(h)
    if stage == "n01":
        assert (
            isinstance(out, N01TechnicalFailure) and out.issue.code == "request_failed"
        )
        assert out.logical_request_digest in h.archive.wires
    else:
        assert out.status == "failed" and out.failure_code == stage + "_failed"
        assert out.execution_outcome is None
    assert not h.calls["n04"] and not h.calls["scene_hook"]


@pytest.mark.parametrize(
    "stage", ["n01", "n02", "n03", "n04", "n05", "n06", "scene_hook"]
)
def test_x06_each_reply_must_match_original_dispatch_slot(stage):
    h = Host()

    def swapped(req, reply):
        key = req.key.model_copy(update={"image_execution_id": "another-image"})
        return reply.model_copy(update={"key": key})

    h.override[stage] = swapped
    out = run(h)
    if stage == "n01":
        assert out.issue.code == "RESPONSE_IDENTITY_MISMATCH" and h.calls["n02"] == 0
    elif stage in ("n02", "n03"):
        assert (
            out.failure_code == stage + "_failed"
            and out.failure_reason == "RESPONSE_IDENTITY_MISMATCH"
        )
        assert h.calls["n04"] == h.calls["n05"] == h.calls["n06"] == 0
    elif stage == "n04":
        assert out.failure_code == "n04_reconciliation_failed" and h.calls["n06"] == 0
        assert (
            out.archive.n04.attempts[-1].issues[0].code == "RESPONSE_IDENTITY_MISMATCH"
        )
        assert not out.archive.n04.attempts[-1].envelope and h.archive.staged == []
    elif stage == "n05":
        assert all(
            r.outcome.status == "failed"
            and not r.facts
            and r.issues[0].code == "RESPONSE_IDENTITY_MISMATCH"
            for r in out.archive.n05.entries
        )
        assert out.archive.n05.summary.final_status == "failed" and h.calls["n06"] == 1
    elif stage == "n06":
        assert (
            out.failure_code == "n06_failed"
            and out.archive.n06.transport_reason == "RESPONSE_IDENTITY_MISMATCH"
        )
        assert len(out.archive.receipts) == 2 and not out.comparisons
    else:
        assert (
            out.code == "REQUIRED_SCENE_HOOK_FAILED"
            and out.issues[0].code == "RESPONSE_IDENTITY_MISMATCH"
        )
        assert out.sealed_inference.execution_outcome == "evaluated"
