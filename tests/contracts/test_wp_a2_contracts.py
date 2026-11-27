import json
from copy import deepcopy
from decimal import Decimal

import pytest
from pydantic import ValidationError

from jimu.contracts import (
    BundleCategoryCatalog,
    N06ErrorCode,
    N06RawModelOutput,
    N06RequestContext,
    RawTargetJEVResult,
    RuntimeTargetReferenceCatalog,
    TargetJEVJudgment,
    TargetValidationOutcome,
    VisualRegionRef,
)
from jimu.runtime.n06_ranking import (
    validate_n06_output,
)
from tests.samples import case_bytes, sample_context, sample_jev, wire_target


@pytest.mark.parametrize("value", [0, 1, 0.34, 1.0])
def test_wire_accepts_json_numbers_and_exports_number_schema(value: float) -> None:
    target = RawTargetJEVResult.model_validate(
        {**wire_target(), "non_violation_score": value}
    )
    assert type(target.non_violation_score) is float
    assert target.non_violation_score == value
    schema = N06RawModelOutput.model_json_schema()
    props = schema["$defs"]["RawRankedCategory"]["properties"]
    assert set(props) == {"category_index", "score", "reasoning", "evidence"}
    assert (
        props["score"]["type"],
        props["score"]["minimum"],
        props["score"]["maximum"],
    ) == ("number", 0, 1)
    assert all(d["additionalProperties"] is False for d in schema["$defs"].values())


@pytest.mark.parametrize(
    "value", [True, "0.5", Decimal(".5"), float("nan"), float("inf"), -0.01, 1.01]
)
def test_wire_rejects_non_json_or_invalid_scores(value: object) -> None:
    with pytest.raises(ValidationError):
        RawTargetJEVResult.model_validate(
            {**wire_target(), "non_violation_score": value}
        )


def test_catalog_indices_ids_and_rules_are_unique() -> None:
    data = sample_context().category_catalog.model_dump()
    for field in ("category_id", "category_index", "rule_ref"):
        invalid = deepcopy(data)
        invalid["entries"][0][field] = invalid["entries"][1][field]
        with pytest.raises(ValidationError):
            BundleCategoryCatalog.model_validate(invalid)
    target = sample_context().target_catalog.model_dump()
    for change in ({"target_ref_index": 7}, {"target_instance_id": "other"}):
        with pytest.raises(ValidationError):
            RuntimeTargetReferenceCatalog.model_validate(
                {
                    **target,
                    "entries": [*target["entries"], {**target["entries"][0], **change}],
                }
            )


@pytest.mark.parametrize(
    "bbox",
    [[1, 2, 0, 3], [0, 1, 1, 1], [1, 2], [0, 0, float("inf"), 1], [True, 0, 1, 1]],
)
def test_visual_evidence_requires_a_finite_ordered_rectangle(bbox: list) -> None:
    with pytest.raises(ValidationError):
        VisualRegionRef.model_validate(
            {
                "source": "visual",
                "image_execution_id": "i",
                "evidence_id": "r",
                "bbox_xyxy": bbox,
            }
        )


@pytest.mark.parametrize(
    "bad", ["order", "rank", "active", "position", "audit", "evidence"]
)
def test_imported_runtime_judgment_must_be_canonical(bad: str) -> None:
    (outcome,) = validate_n06_output(case_bytes("01"), sample_context())
    record = outcome.jev_judgment.model_dump()
    if bad == "order":
        record["raw_ranking"].reverse()
    elif bad == "rank":
        record["raw_ranking"][0]["rank"] = 3
    elif bad == "active":
        record["active_ranking"].pop(0)
    elif bad == "position":
        record["raw_ranking"][1]["model_position"] = 0
    elif bad == "audit":
        record["mapping_audit"]["top1_score"] = 0.81
    else:
        record["evidence_refs"].pop()
    with pytest.raises(ValidationError):
        TargetJEVJudgment.model_validate(record)


@pytest.mark.parametrize(
    "code",
    [
        "n06_output_truncated",
        "n06_json_parse_failed",
        "n06_target_reference_invalid",
        "category_out_of_active_scope",
    ],
)
def test_target_outcome_rejects_image_errors_and_isolated_categories(code: str) -> None:
    data = json.loads(case_bytes("04", "expected"))
    data["error_codes"] = [code]
    with pytest.raises(ValidationError):
        TargetValidationOutcome.model_validate_json(json.dumps(data))


def test_outcome_accepts_exact_error_codes_in_decoded_json() -> None:
    data = json.loads(case_bytes("04", "expected"))
    assert TargetValidationOutcome.model_validate(
        data
    ) == TargetValidationOutcome.model_validate_json(case_bytes("04", "expected"))
    for invalid in ("N06_SCORE_OUT_OF_RANGE", b"n06_score_out_of_range", True):
        with pytest.raises(ValidationError):
            TargetValidationOutcome.model_validate({**data, "error_codes": [invalid]})


def test_both_policies_require_explicit_version_locks_and_parameters() -> None:
    context = sample_context()
    for policy, field in [
        (context.ranking_policy, "top_k"),
        (context.non_violation_mapping_policy, "margin"),
    ]:
        data = policy.model_dump()
        with pytest.raises(ValidationError):
            type(policy).model_validate({**data, "content_hash": ""})
        data.pop(field)
        with pytest.raises(ValidationError):
            type(policy).model_validate(data)


@pytest.mark.parametrize(
    "positions", [[100, 101, 102], [0, 2]], ids=["shifted", "sparse"]
)
def test_model_positions_cover_every_wire_candidate(positions: list[int]) -> None:
    ctx = sample_context(min_score=0)
    # Isolate the middle wire candidate; its position counts towards coverage.
    data = ctx.model_dump()
    data["active_evaluations"].pop(1)
    scores = [(i + 1, 0.9 - i * 0.1) for i in range(len(positions))]
    judgment = sample_jev(N06RequestContext.model_validate(data), scores, 0)
    assert judgment.isolated_categories[0].model_position == 1
    record = judgment.model_dump()
    for row in (
        record["raw_ranking"] + record["active_ranking"] + record["isolated_categories"]
    ):
        row["model_position"] = positions[row["model_position"]]
    with pytest.raises(ValidationError, match="model_position"):
        TargetJEVJudgment.model_validate(record)


def test_n06_error_level_table_covers_every_code() -> None:
    from jimu.contracts.wp_a2_wire import N06_ERROR_LEVELS

    assert set(N06_ERROR_LEVELS) == set(N06ErrorCode)
    assert N06_ERROR_LEVELS[N06ErrorCode.N06_SCHEMA_VALIDATION_FAILED] == {
        "IMAGE",
        "TARGET",
    }
