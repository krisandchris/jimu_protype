import json
from copy import deepcopy

import pytest
from pydantic import ValidationError

from jimu.contracts import (
    CategoryEvidenceCompleteness,
    ComparisonProtocolFailure,
    CompiledRuleFieldDependency,
    CompiledRuleToolDependency,
    ResolvedFactRef,
    TargetASTSummary,
    TargetComparisonResult,
)
from jimu.runtime.comparator import compare_target
from tests.samples import (
    FIXTURES,
    ast_summary,
    comparison_inputs,
    sample_context,
    sample_jev,
)

GOLDEN = FIXTURES / "wp_a345"


def evidence_data() -> dict:
    source = json.loads((GOLDEN / "case_01.input.json").read_bytes())
    expected = json.loads((GOLDEN / "case_01.expected.json").read_bytes())
    return {
        **expected["results"][0],
        "rule_ref": source["categories"][0]["rule_ref"],
        "image_execution_id": source["image_execution_id"],
        "target_instance_id": source["target_instance_id"],
        "n04_final_attempt_id": None,
        "n05_execution_id": "final-N05",
    }


def test_compiled_dependency_and_runtime_fact_identities() -> None:
    producer = sample_context().question_refs[0]
    common = {"rule_ref": producer, "required": True, "source_ast_paths": ["$.root"]}
    field = CompiledRuleFieldDependency(
        **common, question_ref=producer, field_key="answer", target_scope="BOTH"
    )
    tool = CompiledRuleToolDependency(
        **common,
        tool_ref=producer,
        step_key="step",
        fact_key="answer",
        target_scope="GLOBAL",
    )
    for dep in (field, tool):
        with pytest.raises(ValidationError):
            type(dep).model_validate({**dep.model_dump(), "target_instance_id": "O1"})
    base = {
        "source": "tool",
        "image_execution_id": "image",
        "target_instance_id": None,
        "scope": "GLOBAL",
        "tool_ref": producer,
        "step_key": "step",
        "fact_key": "answer",
    }
    assert ResolvedFactRef.model_validate(base).target_instance_id is None
    for change in (
        {"scope": "TARGET"},
        {"target_instance_id": "O1"},
        {"source": "observation"},
        {"step_key": None},
    ):
        with pytest.raises(ValidationError):
            ResolvedFactRef.model_validate({**base, **change})


def test_evidence_status_counts_and_nullable_final_attempt() -> None:
    required = evidence_data()
    assert (
        CategoryEvidenceCompleteness.model_validate(required).n04_final_attempt_id
        is None
    )
    partial = deepcopy(required)
    partial.update(
        status="PARTIAL",
        required_dependency_count=0,
        required_failed_count=0,
        optional_dependency_count=1,
        optional_failed_count=1,
    )
    partial["unavailable_dependency_refs"][0]["required"] = False
    assert CategoryEvidenceCompleteness.model_validate(partial).status == "PARTIAL"
    with pytest.raises(ValidationError):
        CategoryEvidenceCompleteness.model_validate({**partial, "status": "COMPLETE"})
    with pytest.raises(ValidationError):
        CategoryEvidenceCompleteness.model_validate(
            {**required, "required_valid_count": 1}
        )


@pytest.mark.parametrize(
    "invalid", ["overlap", "duplicate", "sort", "fact_status", "required", "scope"]
)
def test_failure_lists_obey_identity_order_and_individual_status(invalid: str) -> None:
    data = evidence_data()
    refs = data["unavailable_dependency_refs"]
    if invalid in {"overlap", "duplicate", "sort"}:
        data.update(required_dependency_count=2, required_failed_count=2)
    if invalid == "overlap":
        data["missing_dependency_refs"].append({**refs[0], "fact_status": "MISSING"})
    elif invalid == "duplicate":
        refs.append(deepcopy(refs[0]))
    elif invalid == "sort":
        refs.append({**refs[0], "dependency_id": "aaa"})
    elif invalid == "fact_status":
        refs[0]["fact_status"] = "UNKNOWN"
    elif invalid == "required":
        refs[0]["required"] = False
    else:
        refs[0]["target_scope"] = "OBJECT"
    with pytest.raises(ValidationError):
        CategoryEvidenceCompleteness.model_validate(data)


@pytest.mark.parametrize(
    "field",
    [
        "triggered_categories",
        "failed_categories",
        "aggregation_status",
        "category_coverage",
        "rule_judgment_refs",
    ],
)
def test_summary_rejects_partition_count_status_or_trace_mismatch(field: str) -> None:
    data = ast_summary("TRIGGERED", "FAILED", "TRIGGERED").model_dump()
    if field == "triggered_categories":
        data[field].reverse()
    elif field == "failed_categories":
        data[field] = ["category_b"]
    elif field == "aggregation_status":
        data[field] = "ALL_SUCCEEDED"
    elif field == "category_coverage":
        data[field]["active_count"] = 4
    else:
        data[field].pop()
    with pytest.raises(ValidationError):
        TargetASTSummary.model_validate(data)


def closure_data() -> dict:
    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.85), (2, 0.85)], 0)
    result = compare_target(
        **comparison_inputs(ctx, jev, ast_summary("TRIGGERED", "NON_TRIGGERED"))
    )
    assert isinstance(result, TargetComparisonResult)
    return result.model_dump()


def test_complete_comparison_round_trip_and_protocol_failure() -> None:
    result = TargetComparisonResult.model_validate(closure_data())
    assert (
        TargetComparisonResult.model_validate_json(result.model_dump_json()) == result
    )
    error = ComparisonProtocolFailure(
        image_execution_id="img",
        target_instance_id="target",
        error_code="PROVENANCE_MISMATCH",
        error_message="policy hash mismatch",
        source_refs=["snapshot", "j"],
    )
    with pytest.raises(ValidationError):
        TargetComparisonResult.model_validate(error.model_dump())


@pytest.mark.parametrize(
    "invalid",
    [
        "image",
        "digest",
        "reference_count",
        "diff",
        "sort",
        "duplicate",
        "metrics",
        "status",
        "final_decision",
        "needs_hitl",
    ],
)
def test_closure_rejects_inconsistent_output(invalid: str) -> None:
    data = closure_data()
    if invalid == "image":
        data["ast_summary"]["image_execution_id"] = "other"
    elif invalid == "digest":
        data["provenance"]["bundle_digest"] = "other"
    elif invalid == "reference_count":
        data["provenance"]["evidence_completeness_refs"] = ["extra"]
    elif invalid == "diff":
        data["per_category_diffs"].pop()
    elif invalid == "sort":
        data["per_category_diffs"].reverse()
    elif invalid == "duplicate":
        data["per_category_diffs"].append(data["per_category_diffs"][0])
    elif invalid == "metrics":
        data["topk_metrics"] = None
    elif invalid == "status":
        data["comparison_status"] = "AGREE_TOP1"
    else:
        data[invalid] = False
    with pytest.raises(ValidationError):
        TargetComparisonResult.model_validate(data)


@pytest.mark.parametrize(
    ("statuses", "comparison"),
    [
        (["FAILED", "FAILED"], "AST_FAILED"),
        (["TRIGGERED", "FAILED"], "AST_PARTIAL_FAILED"),
    ],
)
def test_ast_failure_preserves_both_sides_and_all_category_diffs(
    statuses: list[str], comparison: str
) -> None:
    data = closure_data()
    summary = ast_summary(*statuses)
    data.update(
        ast_summary=summary.model_dump(),
        comparison_status=comparison,
        topk_metrics=None,
    )
    for diff in data["per_category_diffs"]:
        status = summary.category_statuses[diff["category_id"]]
        diff.update(
            ast_status=status,
            diff_type="AST_FAILED" if status == "FAILED" else "AGREED_TRIGGERED",
        )
    result = TargetComparisonResult.model_validate(data)
    assert result.ast_summary == summary and result.jev_judgment is not None
    assert [d.ast_status for d in result.per_category_diffs] == statuses
    with pytest.raises(ValidationError):
        TargetComparisonResult.model_validate(
            {**data, "topk_metrics": closure_data()["topk_metrics"]}
        )


def test_result_rejects_misaligned_rule_versions() -> None:
    data = closure_data()
    item = evidence_data()
    item["rule_ref"] = {
        **data["jev_judgment"]["raw_ranking"][0]["rule_ref"],
        "content_hash": "different",
    }
    item.update(
        category_id="category_b",
        image_execution_id=data["image_execution_id"],
        target_instance_id=data["target_instance_id"],
    )
    data["evidence_completeness_by_category"] = [item]
    data["provenance"]["evidence_completeness_refs"] = ["evidence/b"]
    data["per_category_diffs"][0]["evidence_completeness_status"] = item["status"]
    with pytest.raises(ValidationError, match="rule versions"):
        TargetComparisonResult.model_validate(data)


def _failed_jev_payload(statuses: list[str], primary: str) -> dict:
    data = closure_data()
    ast = ast_summary(*statuses)
    data.update(
        jev_availability="FAILED",
        jev_judgment=None,
        topk_metrics=None,
        comparison_status=primary,
        ast_summary=ast.model_dump(),
        per_category_diffs=[
            {
                "category_id": category,
                "ast_status": ast.category_statuses[category],
                "diff_type": "AST_FAILED"
                if ast.category_statuses[category] == "FAILED"
                else "AST_ONLY_JEV_UNAVAILABLE",
                "rule_judgment_ref": trace,
                "evidence_completeness_status": None,
            }
            for category, trace in zip(
                sorted(ast.category_statuses), ast.rule_judgment_refs, strict=True
            )
        ],
    )
    data["provenance"]["jev_judgment_ref"] = None
    return data


@pytest.mark.parametrize(
    "forged", ["AST_FAILED", "AST_PARTIAL_FAILED", "AST_UNCERTAIN"]
)
def test_failed_jev_with_determinate_ast_rejects_forged_status(forged: str) -> None:
    data = _failed_jev_payload(["TRIGGERED", "UNCERTAIN"], "JEV_FAILED")
    assert TargetComparisonResult.model_validate(data).comparison_status == "JEV_FAILED"
    with pytest.raises(ValidationError):
        TargetComparisonResult.model_validate({**data, "comparison_status": forged})


@pytest.mark.parametrize(
    ("statuses", "primary"),
    [
        (["FAILED"], "AST_FAILED"),
        (["FAILED", "TRIGGERED"], "AST_PARTIAL_FAILED"),
        (["UNCERTAIN"], "AST_UNCERTAIN"),
    ],
)
def test_failed_jev_p3_p4_requires_unavailable_fields_and_diffs(
    statuses: list[str], primary: str
) -> None:
    data = _failed_jev_payload(statuses, primary)
    result = TargetComparisonResult.model_validate(data)
    assert (
        TargetComparisonResult.model_validate_json(result.model_dump_json()) == result
    )
    good = closure_data()
    diff, *rest = data["per_category_diffs"]
    for mutation in (
        {"comparison_status": "JEV_FAILED"},
        {"jev_judgment": good["jev_judgment"]},
        {"provenance": {**data["provenance"], "jev_judgment_ref": "stale/ref"}},
        {"topk_metrics": good["topk_metrics"]},
        {"per_category_diffs": [{**diff, "jev_rank": 1, "jev_score": 0.9}, *rest]},
        {"per_category_diffs": [{**diff, "diff_type": "AGREED_TRIGGERED"}, *rest]},
    ):
        with pytest.raises(ValidationError):
            TargetComparisonResult.model_validate({**data, **mutation})


@pytest.mark.parametrize("ast_status", ["FAILED", "UNCERTAIN"])
def test_available_jev_in_p3_p4_requires_a_valid_materialized_judgment(
    ast_status: str,
) -> None:
    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.9)], 0)
    result = compare_target(**comparison_inputs(ctx, jev, ast_summary(ast_status)))
    assert isinstance(result, TargetComparisonResult)
    assert result.jev_judgment is jev and result.provenance.jev_judgment_ref is not None
    assert (result.topk_metrics is not None) == (ast_status == "UNCERTAIN")
    assert (
        TargetComparisonResult.model_validate_json(result.model_dump_json()) == result
    )
    bad_audit = jev.mapping_audit.model_copy(update={"margin": 1.0})
    broken = jev.model_copy(update={"mapping_audit": bad_audit})
    for change in (
        {"jev_judgment": None},
        {"jev_judgment": broken},
        {"provenance": result.provenance.model_copy(update={"jev_judgment_ref": None})},
    ):
        with pytest.raises(ValidationError):
            TargetComparisonResult.model_validate({**result.model_dump(), **change})
