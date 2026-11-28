import asyncio
import json

import pytest

from examples.m3_2_parking.create_release import parking_release_v2, parking_selection
from examples.m3_2_parking.run_trial import compile_observation_scene, issue_selection
from jimu.contracts import GroundingCandidates, GroundingReply
from jimu.contracts.canonical import canonical_bytes
from jimu.runtime.adapters import AdapterRegistry
from jimu.runtime.conditions import ConditionEvaluator
from jimu_host.n02_selection import Stage1Selection
from jimu_host.physical import PhysicalArchive, byte_digest
from tests.graph_samples import graph_bundle
from tests.host.test_parking_trigger import RecordedRoute, with_rule
from tests.runtime.graph_host import Host


class Propositions:
    origin = "offline_sample"
    ready = {"native_api": "MSO1.system_one"}

    def __init__(self, values, fault=None):
        self.values, self.fault, self.calls = values, fault, []

    def infer(self, key, raw):
        questions = json.loads(raw)["questions"]
        self.calls.append(questions)
        answers = {
            q: {"noul": value, "latency_s": 0.0}
            for q, value in zip(questions, self.values)
        }
        packet = {"dispatch": [key, byte_digest(raw)], "result": answers}
        if self.fault == "foreign":
            packet["dispatch"][0] = "foreign"
        if self.fault == "duplicate":
            text = canonical_bytes(packet).decode()
            return text.replace('"noul":0.5', '"noul":0.5,"noul":0.1', 1).encode()
        return canonical_bytes(packet)


def runner(tmp, client, mode, revision=None, *, joint=False, multi=False):
    legacy = parking_release_v2()
    selection = parking_selection(legacy)
    from examples.m3_2_parking.grounding_profile import parking_grounding

    profiles = [parking_grounding(selection.bindings[0].subject_ref)]
    if multi:
        legacy, selection, auxiliary = multi_subject_release(legacy, selection)
        profiles.append(parking_grounding(auxiliary))
    if revision is not None:
        legacy = with_rule(legacy, third=revision == "third")
    release, renderer = issue_selection(
        legacy, selection, mode, [client.ready, {}], joint=joint
    )
    slots = graph_bundle().engineering_manifest.graph.bindings
    other = [b for b in slots if b.stage not in ("n02", "n05", "hook")]
    bundle = compile_observation_scene(
        release,
        [*other, Stage1Selection.descriptor(renderer, client.origin)],
        profiles,
        ConditionEvaluator(),
    )
    adapter = Stage1Selection(
        bundle,
        renderer,
        client,
        client.ready,
        PhysicalArchive(tmp),
        approved_bindings=selection,
        scoring_code={} if mode == "rule_probability" else None,
    ).slot()

    class TestHost(Host):
        def install(self):
            return AdapterRegistry(
                "selection-test",
                "1",
                [
                    adapter if s.descriptor.stage == "n02" else s
                    for s in super().install().slots.values()
                ],
            )

    return TestHost(bundle)


@pytest.mark.parametrize(
    "values,targets,evaluations",
    [
        ([0.5, 0.4999], 2, 2),
        ([0.4999, 0.1], 0, 0),
        ([0.5, 0.6], 2, 4),
    ],
)
def test_rule_scores_control_only_issued_rules(tmp_path, values, targets, evaluations):
    client = Propositions(values)
    host = runner(tmp_path, client, "rule_probability")
    result = asyncio.run(host.run())
    assert len(client.calls) == 1
    assert len(client.calls[0]) == 2 and all(
        q["type"] == "noul" and "region" not in q for q in client.calls[0].values()
    )
    assert (
        result.target_count == targets and result.rule_evaluation_count == evaluations
    )
    assert host.calls["n03"] == bool(targets)
    if targets:
        active = {e.rule_ref for e in result.archive.plan.base.active_evaluations}
        assert active == {m.rule_ref for m in result.archive.matched.matches}


@pytest.mark.parametrize(
    "values,fault",
    [
        ([0.5], None),
        ([0.5, True], None),
        ([0.5, -1], None),
        ([0.5, 0.6], "foreign"),
        ([0.5, 0.6], "duplicate"),
    ],
)
def test_bad_rule_answers_cannot_produce_clean_frame(tmp_path, values, fault):
    host = runner(tmp_path, Propositions(values, fault), "rule_probability")
    result = asyncio.run(host.run())
    assert result.failure_code == "n02_failed" and not host.calls["n03"]


@pytest.mark.parametrize(
    "sample,empty_ground,expected",
    [
        ("n02_parking.json", False, (1, 2, 4)),
        ("n02_parking.json", True, (1, 0, 0)),
        ("n02_empty_pavement.json", False, (0, 0, 0)),
    ],
)
def test_subject_projection_and_early_exits(tmp_path, sample, empty_ground, expected):
    host = runner(tmp_path, RecordedRoute(sample), "subject")
    if empty_ground:
        host.override["n03"] = lambda req, _: GroundingReply(
            key=req.key,
            grounding=GroundingCandidates(
                image_execution_id=req.key.image_execution_id, rows=[]
            ),
        )
    result = asyncio.run(host.run())
    assert (
        host.calls["n03"],
        result.target_count,
        result.rule_evaluation_count,
    ) == expected


@pytest.mark.parametrize("revision", ["third", "same-id"])
def test_unapproved_rule_revisions_cannot_reach_localization(tmp_path, revision):
    client = RecordedRoute()
    host = runner(tmp_path, client, "subject", revision=revision)
    result = asyncio.run(host.run())
    assert (
        result.failure_reason == "unavailable"
        and not client.calls
        and not host.calls["n03"]
    )


@pytest.mark.parametrize("tamper", ["missing", "extra"])
def test_missing_or_unknown_model_labels_are_protocol_failures(tmp_path, tamper):
    client = RecordedRoute()
    first = client.result["objects"][0]
    if tamper == "missing":
        client.result["objects"].pop(0)
    else:
        client.result["objects"].append(first | {"target_type": "foreign"})
    host = runner(tmp_path, client, "subject")
    result = asyncio.run(host.run())
    assert result.failure_code == "n02_failed" and not host.calls["n03"]


class JointPropositions(Propositions):
    def __init__(self, subject, rule, drop=None):
        self.subject, self.rule, self.drop, self.calls = subject, rule, drop, []

    def infer(self, key, raw):
        questions = json.loads(raw)["questions"]
        self.calls.append(questions)
        answers = {}
        for question_id, question in questions.items():
            subject = question["instructions"].startswith("Does the whole image")
            if self.drop == ("subject" if subject else "rule"):
                continue
            answers[question_id] = {
                "noul": self.subject if subject else self.rule,
                "latency_s": 0.0,
            }
        return canonical_bytes({"dispatch": [key, byte_digest(raw)], "result": answers})


@pytest.mark.parametrize(
    "subject,rule,expected",
    [
        (0.8, 0.49, (1, 0, 0)),
        (0.49, 0.8, (0, 2, 0)),
        (0.5, 0.5, (1, 0, 2)),
    ],
)
def test_joint_formal_subject_and_rule_scores_can_disagree(
    tmp_path, subject, rule, expected
):
    client = JointPropositions(subject, rule)
    host = runner(tmp_path, client, "rule_probability", joint=True)
    result = asyncio.run(host.run())
    scored = result.archive.matched
    assert len(client.calls) == 1 and len(client.calls[0]) == 3
    assert (
        len(scored.detected_subjects),
        len(scored.rules_without_detected_subject),
        len(scored.matches),
    ) == expected
    assert host.calls["n03"] == bool(expected[2])
    assert [row.score for row in scored.subject_scores] == [subject]
    assert [row.score for row in scored.rule_scores] == [rule, rule]
    raw = PhysicalArchive(tmp_path).read(scored.response_ref)
    assert set(json.loads(raw)["result"]) == {
        r.question_id for r in [*scored.subject_scores, *scored.rule_scores]
    }
    assert type(result).model_validate_json(result.model_dump_json()) == result


@pytest.mark.parametrize("head", ["subject", "rule"])
def test_joint_missing_head_fails_without_localization(tmp_path, head):
    host = runner(
        tmp_path, JointPropositions(0.8, 0.6, drop=head), "rule_probability", joint=True
    )
    result = asyncio.run(host.run())
    assert (
        result.failure_code == "n02_failed"
        and result.failure_reason == f"n02_missing_{head}_score"
    )
    assert not host.calls["n03"]
    exchange = json.loads(next((tmp_path / "native").iterdir()).read_bytes())
    audit = json.loads(
        PhysicalArchive(tmp_path).read(exchange["interpretation_digest"])
    )
    assert audit["failure"] == f"n02_missing_{head}_score"


@pytest.mark.parametrize(
    "sample,detected",
    [
        ("n02_parking.json", 1),
        ("n02_empty_pavement.json", 0),
    ],
)
def test_router_subjects_are_explicit_in_formal_graph_archive(
    tmp_path, sample, detected
):
    host = runner(tmp_path, RecordedRoute(sample), "subject", joint=True)
    result = asyncio.run(host.run())
    evidence = result.archive.matched
    assert evidence.mode == "subject" and len(evidence.detected_subjects) == detected
    assert type(result).model_validate_json(result.model_dump_json()) == result
    assert PhysicalArchive(tmp_path).read(evidence.response_ref)


def multi_subject_release(snapshot, selection):
    from jimu.control_plane import (
        RuleDefinition,
        ScenarioReleaseSpec,
        SubjectDefinition,
        seal_declaration,
    )
    from jimu_host.n02_selection import ApprovedSelectionScope

    subject = next(a for a in snapshot.assets if isinstance(a, SubjectDefinition))
    auxiliary = seal_declaration(
        SubjectDefinition,
        subject.model_dump(exclude={"content_hash"}) | {"subject_id": "auxiliary"},
    )
    rule = next(a for a in snapshot.assets if isinstance(a, RuleDefinition))
    revised = seal_declaration(
        RuleDefinition,
        rule.model_dump(exclude={"content_hash"})
        | {"applicable_subject_refs": [subject.asset_ref, auxiliary.asset_ref]},
    )
    categories = [
        row.model_dump() | {"rule_ref": revised.asset_ref}
        if row.rule_ref == rule.asset_ref
        else row.model_dump()
        for row in snapshot.release.categories
    ]
    revised_release = seal_declaration(
        ScenarioReleaseSpec,
        snapshot.release.model_dump(exclude={"content_hash"})
        | {
            "subject_refs": [subject.asset_ref, auxiliary.asset_ref],
            "categories": categories,
        },
    )
    recovered = type(snapshot)(
        release=revised_release,
        assets=[a for a in snapshot.assets if a.asset_ref != rule.asset_ref]
        + [revised, auxiliary],
    )
    bindings = [
        row.model_dump() | {"rule_ref": revised.asset_ref}
        if row.rule_ref == rule.asset_ref
        else row.model_dump()
        for row in selection.bindings
    ]
    bindings.append(
        dict(
            rule_ref=revised.asset_ref,
            subject_ref=auxiliary.asset_ref,
            label="auxiliary",
        )
    )
    scope = ApprovedSelectionScope.model_validate(
        selection.model_dump() | {"bindings": bindings}
    )
    return recovered, scope, auxiliary.asset_ref


def test_joint_with_multiple_applicable_subjects_sends_only_detected_profiles(tmp_path):
    class OneSubject(JointPropositions):
        def infer(self, key, raw):
            response = json.loads(super().infer(key, raw))
            for qid, question in self.calls[-1].items():
                if question["instructions"].endswith("visible auxiliary?"):
                    response["result"][qid]["noul"] = 0.2
            return canonical_bytes(response)

    host = runner(
        tmp_path, OneSubject(0.8, 0.8), "rule_probability", joint=True, multi=True
    )
    result = asyncio.run(host.run())
    archive = result.archive
    assert len(archive.matched.subject_scores) == 2
    detected = archive.matched.detected_subjects
    assert [s.asset_id for s in detected] == ["non_motor_vehicle"]
    assert len(archive.matched.matches) == 2
    assert all(row.subject_refs == detected for row in archive.matched.matches)
    request = next(r.logical.payload for r in host.requests if r.key.stage == "n03")
    assert [p.subject_ref for p in request.profiles] == detected


def test_new_n02_slot_refuses_legacy_callbacks_before_any_node_runs(tmp_path):
    from jimu.runtime.adapters import InstalledSlot

    client = RecordedRoute()
    current = runner(tmp_path, client, "subject", joint=True)
    legacy = Host(graph_bundle())
    old = legacy.registry.slots["n02", "n02"]
    slots = [
        InstalledSlot(slot.descriptor, old.adapter, old.renderer)
        if slot.descriptor.stage == "n02"
        else slot
        for slot in current.registry.slots.values()
    ]
    result = asyncio.run(
        current.run(registry=AdapterRegistry("wrong-slot", "1", slots))
    )
    assert result.code == "ENGINEERING_LOCK_MISMATCH"
    assert "n02/n02/io_version" in result.issues[0].details
    assert not current.calls and not client.calls and not legacy.calls


@pytest.mark.parametrize("remove", ["omit", "null", "node", "both"])
@pytest.mark.parametrize("mode", ["subject", "rule_probability"])
def test_v3_completed_n02_and_typed_archive_evidence_are_inseparable(
    tmp_path, mode, remove
):
    from pydantic import ValidationError

    client = (
        RecordedRoute("n02_empty_pavement.json")
        if mode == "subject"
        else JointPropositions(0.8, 0.49)
    )
    host = runner(tmp_path, client, mode, joint=True)
    result = asyncio.run(host.run())
    assert (
        result.execution_outcome == "clean_frame" and result.archive.matched is not None
    )
    payload = result.model_dump()
    if remove == "omit":
        del payload["archive"]["matched"]
    elif remove == "null":
        payload["archive"]["matched"] = None
    else:
        payload["archive"]["nodes"] = [
            row for row in payload["archive"]["nodes"] if row["stage"] != "n02"
        ]
    if remove == "both":
        del payload["archive"]["matched"]
    with pytest.raises(
        ValidationError, match="N02 completion and typed selection evidence disagree"
    ):
        type(result).model_validate_json(json.dumps(payload))
