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


def runner(tmp, client, mode, revision=None):
    legacy = parking_release_v2()
    selection = parking_selection(legacy)
    if revision is not None:
        legacy = with_rule(legacy, third=revision == "third")
    release, renderer = issue_selection(legacy, selection, mode, [client.ready, {}])
    from examples.m3_2_parking.grounding_profile import parking_grounding

    slots = graph_bundle().engineering_manifest.graph.bindings
    other = [b for b in slots if b.stage not in ("n02", "n05", "hook")]
    bundle = compile_observation_scene(
        release,
        [*other, Stage1Selection.descriptor(renderer, client.origin)],
        parking_grounding(selection.bindings[0].subject_ref),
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
