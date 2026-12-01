"""Coordinate wire structure, immutable ownership and ordered reconciliation."""

import json

import pytest
from pydantic import ValidationError

from jimu.contracts.observation_question import ObservationQuestionV1
from jimu.contracts.observation_shards import (
    CompactObservationInput,
    ObservationOwner,
    ObservationQuestionOwner,
    ObservationShardPlan,
    ObservationWireAnswer,
    ObservationWireTask,
    stable_observation_prefix,
)
from jimu.runtime.observation_shards import quantize, reconcile_shard
from tests.graph_samples import pin


def shard(output=None):
    return CompactObservationInput(
        plan_digest=pin("plan").content_hash,
        catalog_digest=pin("catalog").content_hash,
        catalog={
            "Q000000": ObservationQuestionOwner(
                ref=pin("q"),
                field_key="answer",
                definition=ObservationQuestionV1(
                    target="观察颜色", output=output or ["red", "blue"]
                ),
            )
        },
        shard=ObservationShardPlan(
            ordinal=0,
            owners=[
                ObservationOwner(
                    i=0,
                    target_instance_id=None,
                    target_kind="GLOBAL",
                    box=None,
                    q=("Q000000",),
                ),
                ObservationOwner(
                    i=1,
                    target_instance_id="group",
                    target_kind="OBJECT_GROUP",
                    box=(0, 0, 4, 3),
                    q=("Q000000",),
                ),
            ],
        ),
    )


@pytest.mark.parametrize(
    "text", [" ", "\u200b", "\u200d\u2060", "\u034f\ufe0f", "\u2800\u3164"]
)
def test_evidence_requires_visible_content(text):
    with pytest.raises(ValidationError):
        ObservationWireAnswer(i=0, q="Q000000", evidence=text, answer="red")


@pytest.mark.parametrize(
    "text", ["看到红色", "كلمة\u200d عربية", "👩\u200d🔬", "भारतीय"]
)
def test_evidence_accepts_visible_unicode(text):
    assert (
        ObservationWireAnswer(i=0, q="Q000000", evidence=text, answer="red").evidence
        == text
    )


@pytest.mark.parametrize("output", [["red", "blue"], ["red", "unknown", "blue"]])
def test_explicit_or_implicit_unknown_is_same_domain_on_all_model_surfaces(output):
    from jimu_host.coordinate_observation import guided_schema

    body = shard(output)
    question = body.catalog["Q000000"].definition
    prefix = stable_observation_prefix({"Q000000": question})
    effective = json.loads(prefix.split("\n", 1)[1])["Q000000"]["output"]
    positions = guided_schema(body)["properties"]["results"]["prefixItems"]
    assert effective.count("unknown") == 1
    assert all(row["properties"]["answer"]["enum"] == effective for row in positions)
    assert reconcile_shard(body, json.dumps(wire_rows())).results[1].answer == "unknown"


def test_wire_task_and_quantization_boundaries():
    assert quantize([0, 0, 640, 480], 640, 480) == (0, 0, 1000, 1000)
    assert quantize([1.001, 2.001, 1.002, 2.002], 640, 480) == (1, 4, 2, 5)
    with pytest.raises(ValueError, match="N04_BOX_OUTSIDE_IMAGE"):
        quantize([0, 0, 641, 480], 640, 480)
    with pytest.raises(ValueError, match="N04_BOX_OUTSIDE_IMAGE"):
        quantize([0, 0, 0, 480], 640, 480)
    body = shard()
    assert body.shard.owners[0].wire.model_dump(mode="json") == {
        "i": 0,
        "box": None,
        "q": ["Q000000"],
    }
    assert body.shard.owners[1].wire.model_dump(mode="json") == {
        "i": 1,
        "box": [0, 0, 4, 3],
        "q": ["Q000000"],
    }
    with pytest.raises(TypeError):
        body.catalog.clear()
    with pytest.raises(ValidationError):
        body.shard.owners[1].wire.i = 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"i": True},
        {"i": "1"},
        {"i": -1},
        {"i": 0},
        {"box": None},
        {"box": (0, 0, 1001, 1)},
        {"box": (0, 0, 0, 1)},
        {"box": (0, 0, 1.0, 1)},
        {"box": (0, 0, 1, 1, 2)},
        {"q": ["Q000000"]},
        {"q": ()},
        {"q": ("Q000000", "Q000000")},
        {"q": ("Q000001", "Q000000")},
        {"member_boxes": []},
        {"scope": "OBJECT"},
        {"frame_id": "foreign"},
    ],
)
def test_wire_task_rejects_malformed_inputs(overrides):
    with pytest.raises(ValidationError):
        ObservationWireTask.model_validate(
            {"i": 1, "box": (0, 0, 1, 1), "q": ("Q000000",)} | overrides
        )


def wire_rows():
    return {
        "results": [
            {"i": i, "q": "Q000000", "evidence": "visible", "answer": answer}
            for i, answer in ((0, "red"), (1, "unknown"))
        ]
    }


def test_wire_accepts_only_the_exact_rows_and_keys():
    assert (
        reconcile_shard(shard(), json.dumps(wire_rows())).results[1].answer == "unknown"
    )
    for modify in (
        lambda rows: rows.pop(),
        lambda rows: rows.append(rows[0]),
        lambda rows: rows.append(rows[0] | {"i": 2}),
        lambda rows: rows.reverse(),
        lambda rows: rows[0].update(answer="green"),
        lambda rows: rows[0].update(answer=True),
        lambda rows: rows[0].update(evidence=" "),
        lambda rows: rows[0].update(i=False),
        lambda rows: rows[0].update(q="Q000001"),
        lambda rows: rows[0].update(unexpected=True),
    ):
        wire = wire_rows()
        modify(wire["results"])
        with pytest.raises(ValueError):
            reconcile_shard(shard(), json.dumps(wire))
    raw = json.dumps(wire_rows())
    with pytest.raises(ValueError):
        reconcile_shard(shard(), raw.replace('"i": 0', '"i": 0, "i": 0'))
    with pytest.raises(ValueError):
        reconcile_shard(
            shard(),
            raw.replace(
                '"evidence": "visible", "answer": "red"',
                '"answer": "red", "evidence": "visible"',
            ),
        )


def test_coordinate_schema_compiles_with_xgrammar():
    grammar_module = pytest.importorskip("xgrammar")
    jsonschema = pytest.importorskip("jsonschema")
    from jimu_host.coordinate_observation import guided_schema

    schema = guided_schema(shard())
    grammar = grammar_module.Grammar.from_json_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    rows = wire_rows()["results"]
    cases = [
        (rows, True),
        (rows[:1], False),
        (rows + rows[:1], False),
        ([rows[0] | {"i": 2}, rows[1]], False),
        ([rows[0] | {"q": "Q000001"}, rows[1]], False),
        ([rows[0] | {"answer": "bad"}, rows[1]], False),
        ([rows[0] | {"field_key": "extra"}, rows[1]], False),
    ]
    for sample, accepted in cases:
        document = {"results": sample}
        assert validator.is_valid(document) == accepted
        assert (
            grammar_module.testing._is_grammar_accept_string(
                grammar, json.dumps(document)
            )
            == accepted
        )
