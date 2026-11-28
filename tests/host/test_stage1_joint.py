"""Check recorded native joint answers and experimental selection boundaries."""

import json
from pathlib import Path

import pytest

from jimu_host.jev_trial import NativeProposition, selected_option
from jimu_host.physical import byte_digest, read_object

SAMPLES = Path(__file__).resolve().parents[2] / "examples/m3_2_parking/physical_samples"


def test_joint_call_preserves_native_scores_and_issued_evidence():
    batch = read_object((SAMPLES / "n06_joint_questions.json").read_bytes())
    raw = (SAMPLES / "n06_joint_response.json").read_bytes()
    assert byte_digest(raw) == batch["source_response"]
    packet = read_object(raw)
    assert packet["dispatch"][1] == batch["source_request"]
    answers = packet["result"]
    questions = batch["questions"]
    assert set(answers) == set(questions) and len(answers) == 16
    selected = []
    for i in range(2):
        for c in range(2):
            pre = f"t{i}/c{c}"
            for op in ("score", "evidence", "reason_option"):
                q = questions[f"{pre}/{op}"]
                assert f"target {i} at original xyxy" in q["instructions"]
                assert "parking-trigger" not in json.dumps(q)
            selected.append(
                selected_option(
                    questions[pre + "/evidence"], answers[pre + "/evidence"]
                )
            )
            assert (
                selected_option(
                    questions[pre + "/reason_option"], answers[pre + "/reason_option"]
                )
                == "supports"
            )
            assert (
                0 < NativeProposition.model_validate(answers[pre + "/score"]).noul < 1
            )
        key = f"t{i}/none"
        assert "None of these violations" in questions[key]["instructions"]
        assert NativeProposition.model_validate(answers[key]).noul == [0.582, 0.4807][i]
        key = f"t{i}/control_wrong_anchor"
        assert (
            answers[key]["choice"] == "none"
            and selected_option(questions[key], answers[key]) is None
        )
    assert selected == [f"observation/{i}" for i in range(4)]
    assert not any("tool/" in json.dumps(q) for q in questions.values())


@pytest.mark.parametrize(
    "change", [{"valid": False}, {"abstain": 0.9}, {"choice": None}, {"choice": "none"}]
)
def test_native_choice_never_substitutes_an_argmax_for_unavailable_evidence(change):
    q = {"options": [{"key": "real"}, {"key": "none"}, {"abstain": True}]}
    answer = dict(
        valid=True,
        choice="real",
        probabilities={"real": 0.7, "none": 0.2},
        abstain=0.1,
        confidence=0.5,
        latency_s=0.1,
    )
    assert selected_option(q, answer | change) is None
    with pytest.raises(ValueError, match="issued options"):
        selected_option(q, answer | {"choice": "other"})


@pytest.mark.parametrize(
    "raw",
    [
        b'{"result":{"choice":"a","choice":"b"}}',
        b'{"score":NaN}',
        b'{"score":Infinity}',
        b"[]",
    ],
)
def test_invalid_native_reply_is_rejected(raw):
    with pytest.raises(ValueError):
        read_object(raw)


def test_native_failure_keeps_technical_detail_and_rejects_crossed_dispatch():
    from jimu_host.native import native_result

    raw = b'{"dispatch":["one","hash"],"error":"native inference failed"}'
    with pytest.raises(RuntimeError, match="native inference failed"):
        native_result(raw, "one", "hash")
    with pytest.raises(ValueError, match="different dispatch"):
        native_result(raw, "another", "hash")


def test_four_recorded_reason_controls_preserve_order_abstention_and_wrong_anchor():
    from examples.m3_2_parking.probe_reasons import questions

    directory = SAMPLES.parent / "reference"
    cases = json.loads((directory / "reason_controls.json").read_bytes())
    report = read_object((directory / "reason_trial_results.json").read_bytes())
    assert report["origin"] == "live" and len(cases) == len(report["cases"]) == 4
    assert [c["independent_visual_reference"] for c in cases] == [
        True,
        False,
        True,
        False,
    ]
    for case in cases:
        spec = questions(case)
        response = report["cases"][case["id"]]["raw_answers"]
        assert response.keys() == spec.keys() and len(response) == 12
        for q in (
            "image_only",
            "given_true",
            "given_false",
            "given_unknown",
            "mismatched_anchor",
        ):
            left, right = [k for k in (q + "/forward", q + "/reverse")]
            assert spec[left]["instructions"] == spec[right]["instructions"]
            assert spec[left]["options"][:-1] == list(
                reversed(spec[right]["options"][:-1])
            )
            assert {
                k: v for k, v in response[left].items() if not k.startswith("latency")
            } == {
                k: v for k, v in response[right].items() if not k.startswith("latency")
            }
        expect = "on" if case["id"].startswith("parking-") else "off"
        assert response["image_only/forward"]["choice"] == expect
        assert response["given_unknown/forward"]["choice"] == "on"
        wrong = "wrong" if case["id"].startswith("parking-") else "none"
        assert response["mismatched_anchor/forward"]["choice"] == wrong
