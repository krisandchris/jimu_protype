"""Caller-owned task mode through run_image and the dual Stage1 adapter."""

import asyncio
import json

import pytest
from pydantic import ValidationError

from examples.m3_2_parking.create_release import parking_release_v2, parking_selection
from examples.m3_2_parking.grounding_profile import parking_grounding
from examples.m3_2_parking.run_trial import (
    compile_observation_scene,
    issue_task_selection,
    observation_configuration,
)
from jimu.contracts import GroundingCandidates, GroundingReply, TaskImageExecutionInput
from jimu.control_plane import RuleDefinition, ScenarioReleaseSpec, seal_declaration
from jimu.runtime.adapters import AdapterRegistry
from jimu.runtime.conditions import ConditionEvaluator
from jimu.runtime.orchestrator import run_image
from jimu_host.n02_task import TaskStage1Selection
from jimu_host.physical import PhysicalArchive
from tests.graph_samples import graph_bundle
from tests.host.test_n02_selection import JointPropositions
from tests.host.test_parking_trigger import RecordedRoute, with_rule
from tests.runtime.graph_host import Host


def task_host(
    tmp,
    *,
    third=False,
    inactive=False,
    other_subject=False,
    router=None,
    scorer=None,
    build_sources=None,
    candidate_counterexample=False,
):
    router = router or RecordedRoute()
    scorer = scorer or JointPropositions(0.8, 0.49)
    base = parking_release_v2()
    if candidate_counterexample:
        original = next(row for row in base.assets if isinstance(row, RuleDefinition))
        revised = seal_declaration(
            RuleDefinition,
            original.model_dump(exclude={"content_hash"})
            | {
                "version": "candidate-counterexample",
                "violation_semantics": {"when": "已确认越线且无临时豁免"},
                "candidate_definition": {
                    "when": "可见疑似越线",
                    "exception": {"allow": "引导区内放行"},
                },
            },
        )
        categories = [
            row.model_dump() | {"rule_ref": revised.asset_ref}
            if row.rule_ref == original.asset_ref
            else row.model_dump()
            for row in base.release.categories
        ]
        base = type(base)(
            release=seal_declaration(
                ScenarioReleaseSpec,
                base.release.model_dump(exclude={"content_hash"})
                | {"categories": categories},
            ),
            assets=[
                revised if row.asset_ref == original.asset_ref else row
                for row in base.assets
            ],
        )
    selection = parking_selection(base)
    if third:
        base = with_rule(base, third=True)
    profiles = [parking_grounding(selection.bindings[0].subject_ref)]
    if inactive:
        revised = seal_declaration(
            ScenarioReleaseSpec,
            base.release.model_dump(exclude={"content_hash"})
            | {"active_category_ids": []},
        )
        base = type(base)(release=revised, assets=base.assets)
    if other_subject:
        from tests.host.test_n02_selection import multi_subject_release

        base, selection, auxiliary = multi_subject_release(base, selection)
        scope = selection.model_dump()
        for row in scope["bindings"]:
            if row["subject_ref"]["asset_id"] == "auxiliary":
                row["label"] = "person"
        # Keep the additional subject mapping independent of any Rule whitelist.
        selection = type(selection).model_validate(scope)
        rule = next(
            r
            for r in base.assets
            if isinstance(r, RuleDefinition) and len(r.applicable_subject_refs) > 1
        )
        revised = seal_declaration(
            RuleDefinition,
            rule.model_dump(exclude={"content_hash"})
            | {"applicable_subject_refs": [auxiliary]},
        )
        catalog = [
            dict(
                category_id=c.category_id,
                rule_ref=revised.asset_ref
                if c.rule_ref == rule.asset_ref
                else c.rule_ref,
            )
            for c in base.release.categories
        ]
        published = seal_declaration(
            ScenarioReleaseSpec,
            base.release.model_dump(exclude={"content_hash"}) | {"categories": catalog},
        )
        base = type(base)(
            release=published, assets=[a for a in base.assets if a != rule] + [revised]
        )
        primary = next(
            row.subject_ref
            for row in selection.bindings
            if row.label == "non_motor_vehicle"
        )
        profiles = [parking_grounding(primary), parking_grounding(auxiliary)]
    release, renderer = issue_task_selection(base, selection, [scorer.ready, {}])
    slots = graph_bundle().engineering_manifest.graph.bindings
    other = [b for b in slots if b.stage not in ("n02", "n05", "hook")]
    descriptors = [*other, TaskStage1Selection.descriptor(renderer, router.origin)]
    evaluator = ConditionEvaluator()
    if build_sources is not None:
        build_sources.extend(
            [
                release,
                observation_configuration(release, descriptors, profiles, evaluator),
            ]
        )
    bundle = compile_observation_scene(release, descriptors, profiles, evaluator)
    n02 = TaskStage1Selection(
        bundle,
        renderer,
        router,
        scorer,
        PhysicalArchive(tmp),
        router_ready=router.ready,
        scorer_ready=scorer.ready,
        scoring_code={},
    ).slot()

    class TestHost(Host):
        def install(self):
            return AdapterRegistry(
                "task-selection",
                "1",
                [
                    n02 if s.descriptor.stage == "n02" else s
                    for s in super().install().slots.values()
                ],
            )

        async def submit(self, execution, context=None, **changes):
            params = dict(
                bound=self.bound,
                bundle=self.bundle,
                expected_bundle_digest=self.bundle.bundle_hash,
                policy_lock=self.bundle.policy_lock,
                registry=self.registry,
                archive=self.archive,
                n01_context=context,
            )
            image = self.image.model_copy(
                update={
                    "image_execution_id": execution,
                    "scene_ref": self.bundle.source_snapshot_ref.asset_id,
                }
                | changes
            )
            return await run_image(image, **params)

    return TestHost(bundle), router, scorer


def test_switch_modes_under_one_deployment_and_share_no_cached_results(tmp_path):
    host, router, scorer = task_host(tmp_path, third=True)

    async def switch():
        return await asyncio.gather(
            host.submit("first"),
            host.submit("joint", {"n02_mode": "rule_probability"}),
            host.submit("last", {"n02_mode": "subject"}),
        )

    subject, enhanced, again = asyncio.run(switch())
    for result in (subject, enhanced, again):
        assert type(result).model_validate_json(result.model_dump_json()) == result
        assert result.archive.bound == host.bound
    assert (
        subject.archive.n01_context.n02_mode
        == again.archive.n01_context.n02_mode
        == "subject"
    )
    assert enhanced.archive.n01_context.n02_mode == "rule_probability"
    assert len(router.calls) == 2 and len(scorer.calls) == 1
    assert all("questions" not in req for req in router.calls)
    assert len(scorer.calls[0]) == 4
    assert {r.rule_ref.asset_id for r in subject.archive.matched.scene_rules} == {
        "parking_outside_marked_bay",
        "parking_wheel_on_tactile_paving",
        "parking_additional",
    }
    assert subject.rule_evaluation_count == again.rule_evaluation_count == 6
    assert (
        enhanced.execution_outcome == "clean_frame"
        and enhanced.rule_evaluation_count == 0
    )
    assert enhanced.archive.matched.detected_subjects
    quality_calls = [req for req in host.requests if req.key.stage == "n01"]
    assert len(quality_calls) == 3
    assert all(
        isinstance(r.logical.image, TaskImageExecutionInput) for r in quality_calls
    )
    assert len({r.key.logical_request_digest for r in quality_calls}) == 3


def test_rule_probability_sends_complete_compiled_candidate_conditions(tmp_path):
    host, router, scorer = task_host(tmp_path, candidate_counterexample=True)
    asyncio.run(host.submit("candidate-context", {"n02_mode": "rule_probability"}))
    assert not router.calls and len(scorer.calls) == 1
    condition = next(
        question["instructions"].split("Candidate condition: ", 1)[1]
        for question in scorer.calls[0].values()
        if "可见疑似越线" in question["instructions"]
    )
    assert json.loads(condition) == {
        "when": "可见疑似越线",
        "exception": {"allow": "引导区内放行"},
    }
    assert "已确认越线且无临时豁免" not in condition


def test_context_conflicts_and_invalid_scene_are_rejected_before_n01(tmp_path):
    host, router, scorer = task_host(tmp_path)

    async def check():
        bad = await host.submit("bad", {"n02_mode": "other"})
        foreign = await host.submit("bad", scene_ref="outside-release")
        assert bad.code == foreign.code == "INVALID_TASK_CONTEXT"
        assert bad.issues[0].details == ["n02_mode literal_error"]
        assert not host.calls
        first = await host.submit("same")
        other = await host.submit("same", {"n02_mode": "rule_probability"})
        retry = await host.submit("same")
        assert first.archive.n01_context.n02_mode == "subject"
        assert other.code == retry.code == "EXECUTION_ID_CONFLICT"

    asyncio.run(check())
    assert host.calls["n01"] == 1 and len(router.calls) == 1 and not scorer.calls


@pytest.mark.parametrize("zero", ["quality", "subject", "targets"])
def test_known_early_termination_preserves_task_context(tmp_path, zero):
    router = RecordedRoute("n02_empty_pavement.json") if zero == "subject" else None
    host, router, _ = task_host(tmp_path, router=router)
    if zero == "quality":

        def rejected(_, reply):
            return reply.model_copy(
                update={
                    "quality": reply.quality.model_copy(
                        update={"status": "rejected", "reasons": ["fixture"]}
                    )
                }
            )

        host.override["n01"] = rejected
    if zero == "targets":
        host.override["n03"] = lambda req, _: GroundingReply(
            key=req.key,
            grounding=GroundingCandidates(
                image_execution_id=req.key.image_execution_id, rows=[]
            ),
        )
    result = asyncio.run(host.submit("early"))
    assert result.archive.n01_context.n02_mode == "subject"
    assert not result.rule_evaluation_count
    assert len(router.calls) == (zero != "quality")
    assert host.calls["n03"] == (zero == "targets")
    assert type(result).model_validate_json(result.model_dump_json()) == result


def test_other_subject_rule_stays_in_catalog_with_no_task(tmp_path):
    host, _, _ = task_host(tmp_path, other_subject=True)
    result = asyncio.run(host.submit("mixed"))
    scope = result.archive.matched
    assert len(scope.scene_rules) == 2
    assert [ref.asset_id for ref in scope.detected_subjects] == ["non_motor_vehicle"]
    assert len(scope.matches) == 1 and result.rule_evaluation_count == 2
    assert {e.rule_ref for e in result.archive.plan.base.active_evaluations} == {
        scope.matches[0].rule_ref
    }
    grounded = next(r.logical.payload for r in host.requests if r.key.stage == "n03")
    assert [p.subject_ref for p in grounded.profiles] == scope.detected_subjects


def test_no_active_scene_rules_skip_both_model_paths(tmp_path):
    host, router, scorer = task_host(tmp_path, inactive=True)
    for mode in ("subject", "rule_probability"):
        result = asyncio.run(host.submit(mode, {"n02_mode": mode}))
        assert result.execution_outcome == "clean_frame"
        assert result.failure_reason == "NO_ACTIVE_RULES"
        assert result.archive.n01_context.n02_mode == mode
    assert not router.calls and not scorer.calls and not host.calls["n03"]


def test_delivery_recovery_uses_original_caller_mode(tmp_path):
    from jimu.runtime.orchestrator import resume_delivery

    host, router, scorer = task_host(tmp_path, scorer=JointPropositions(0.8, 0.8))

    async def check():
        async def fail_archive(key, artifact):
            if key[1] == "O1":
                raise OSError("fixture write failed")

        host.archive.on_put = fail_archive
        early = await host.submit("pending", {"n02_mode": "rule_probability"})
        assert early.code == "ARCHIVE_WRITE_FAILED" and early.checkpoint_ref
        rejected = await host.submit("pending")
        assert rejected.code == "EXECUTION_ID_CONFLICT"
        host.archive.on_put = None
        args = dict(bound=host.bound, registry=host.registry, archive=host.archive)
        resumed = await resume_delivery(early.checkpoint_ref, **args)
        assert resumed.archive.n01_context.n02_mode == "rule_probability"
        assert resumed == await resume_delivery(early.checkpoint_ref, **args)

    asyncio.run(check())
    assert not router.calls and len(scorer.calls) == 1 and host.calls["n06"] == 1


@pytest.mark.parametrize(
    "change", ["remove", "body", "order", "foreign_proof", "proof_missing"]
)
def test_complete_catalog_is_validated_against_the_issued_bundle(tmp_path, change):
    host, _, _ = task_host(tmp_path, other_subject=True)
    final = asyncio.run(host.submit("scope"))
    assert type(final).model_validate_json(final.model_dump_json()) == final
    data = final.model_dump()
    archive = data["archive"]
    matched = archive["matched"]
    scope = matched["scene_rules"]
    assert len(scope) == 2 and len(matched["rules_without_detected_subject"]) == 1
    if change == "remove":
        names = matched["rules_without_detected_subject"].copy()
        matched["scene_rules"] = [row for row in scope if row["rule_ref"] not in names]
        matched["rules_without_detected_subject"] = []
    elif change == "body":
        scope[0]["candidate_definition"]["alternate"] = "rewritten"
    elif change == "order":
        scope.reverse()
    elif change == "foreign_proof":
        different, _, _ = task_host(tmp_path / "foreign")
        archive["issued_bundle"] = different.bundle.model_dump()
    else:
        del archive["issued_bundle"]
    assert archive["bundle_digest"] == host.bundle.bundle_hash
    with pytest.raises(ValidationError):
        type(final).model_validate_json(json.dumps(data))


@pytest.mark.parametrize("field", ["subject_threshold", "rule_threshold"])
def test_joint_readback_rejects_threshold_drift_with_identical_dispatch(
    tmp_path, field
):
    host, _, _ = task_host(tmp_path)
    final = asyncio.run(host.submit("threshold", {"n02_mode": "rule_probability"}))
    assert final.execution_outcome == "clean_frame"
    data = final.model_dump()
    observations = data["archive"]["matched"]
    assert not observations["matches"]
    observations[field] = 0.4 if field == "subject_threshold" else 0.99
    with pytest.raises(ValidationError, match="issued scoring policy"):
        type(final).model_validate_json(json.dumps(data))


@pytest.mark.parametrize("mode", ["subject", "rule_probability"])
def test_reclassifying_n02_cannot_leave_planner_evaluations_unchanged(tmp_path, mode):
    host, _, _ = task_host(tmp_path, scorer=JointPropositions(0.8, 0.8))
    final = asyncio.run(host.submit("reclassified", {"n02_mode": mode}))
    assert final.rule_evaluation_count == 4
    data = final.model_dump()
    observations = data["archive"]["matched"]
    observations["detected_subjects"] = []
    observations["matches"] = []
    catalog = observations.get("scene_rules", observations.get("rule_scores"))
    observations["rules_without_detected_subject"] = sorted(
        (row["rule_ref"] for row in catalog), key=lambda ref: ref["asset_id"]
    )
    if mode == "rule_probability":
        observations["subject_scores"][0]["score"] = 0.1
    with pytest.raises(
        ValidationError, match="Planner scope differs from the archived N02 selection"
    ):
        type(final).model_validate_json(json.dumps(data))


def test_mutating_context_on_empty_rule_early_exit_cannot_relabel_the_n01_dispatch(
    tmp_path,
):
    host, _, _ = task_host(tmp_path, inactive=True)
    final = asyncio.run(host.submit("early"))
    data = final.model_dump()
    data["archive"]["n01_context"]["n02_mode"] = "rule_probability"
    with pytest.raises(ValidationError, match="N01 context differs"):
        type(final).model_validate_json(json.dumps(data))
