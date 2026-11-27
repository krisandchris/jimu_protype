import pytest
from pydantic import ValidationError

from jimu.contracts import (
    ComparisonProtocolFailure,
    TargetComparisonResult,
    TopKMetrics,
)
from jimu.runtime.aggregation import aggregate_judgments
from jimu.runtime.comparator import compare_target
from jimu.runtime.n06_ranking import validate_n06_output
from tests.samples import (
    ast_summary,
    case_02_wire,
    comparison_inputs,
    rule_judgments,
    sample_context,
    sample_jev,
)


def test_reconciliation_keeps_successful_and_failed_partitions_and_trace_order() -> (
    None
):
    ctx = sample_context()
    image, target = (
        ctx.target_catalog.image_execution_id,
        ctx.target_catalog.entries[0].target_instance_id,
    )
    evaluations = ctx.active_evaluations
    items = rule_judgments(ctx, ["NON_TRIGGERED", "FAILED", "UNCERTAIN"])
    s = aggregate_judgments(image, target, evaluations, list(reversed(items)))
    assert s.aggregation_status == "PARTIAL_FAILED"
    assert [
        s.non_triggered_categories,
        s.failed_categories,
        s.uncertain_categories,
    ] == [["category_b"], ["category_c"], ["category_d"]]
    assert s.rule_judgment_refs == [
        "trace/category_b",
        "trace/category_c",
        "trace/category_d",
    ]
    for broken in (
        [*items, items[0]],
        items[1:],
        [items[0].model_copy(update={"image_execution_id": "other"}), *items[1:]],
        [items[0].model_copy(update={"rule_ref": items[1].rule_ref}), *items[1:]],
    ):
        with pytest.raises(ValueError):
            aggregate_judgments(image, target, evaluations, broken)
    with pytest.raises(ValueError):
        aggregate_judgments(image, target, [], [])


@pytest.mark.parametrize(
    ("indices", "v", "statuses", "expected"),
    [
        ([1], 0, ["FAILED"], "AST_FAILED"),
        ([1], 0, ["TRIGGERED", "FAILED"], "AST_PARTIAL_FAILED"),
        ([], 0.4, ["UNCERTAIN"], "BOTH_UNCERTAIN"),
        ([], 0.4, ["TRIGGERED"], "JEV_UNCERTAIN"),
        ([1], 0, ["UNCERTAIN"], "AST_UNCERTAIN"),
        ([], 1, ["NON_TRIGGERED"], "AGREE_NON_VIOLATION"),
        ([], 1, ["TRIGGERED"], "EXISTENCE_CONFLICT"),
        ([1], 0, ["NON_TRIGGERED"], "EXISTENCE_CONFLICT"),
        ([2], 0, ["TRIGGERED", "NON_TRIGGERED"], "CATEGORY_CONFLICT"),
        ([1], 0, ["TRIGGERED", "TRIGGERED"], "CATEGORY_SET_PARTIAL_MATCH"),
        ([1], 0, ["TRIGGERED", "UNCERTAIN"], "AGREE_TOP1"),
        ([2, 1], 0, ["TRIGGERED", "NON_TRIGGERED"], "AGREE_TOPK_RANK_DIFF"),
    ],
)
def test_comparison_priorities(
    indices: list[int], v: float, statuses: list[str], expected: str
) -> None:
    ctx = sample_context()
    jev = sample_jev(ctx, [(i, 0.85) for i in indices], v)
    result = compare_target(**comparison_inputs(ctx, jev, ast_summary(*statuses)))
    assert isinstance(result, TargetComparisonResult)
    assert result.comparison_status == expected


def test_case_02_judgment_flows_from_n06_to_comparator() -> None:
    ctx, wire = case_02_wire()
    (outcome,) = validate_n06_output(wire, ctx)
    jev = outcome.jev_judgment
    assert jev is not None and jev.top_verdict == "NON_VIOLATION"
    assert [(r.category_id, r.score) for r in jev.active_ranking] == [
        ("goods_blocking_road", 0.55)
    ]
    assert (
        jev.mapping_audit.top1_score == 0.55
        and not jev.mapping_audit.active_ranking_empty
    )
    original = jev.model_dump_json()
    for statuses, expected, kind in [
        (["TRIGGERED"], "EXISTENCE_CONFLICT", "AST_TRIGGERED_JEV_MISSED"),
        (["NON_TRIGGERED"], "AGREE_NON_VIOLATION", "AST_NON_TRIGGERED_NOT_RANKED"),
        (["UNCERTAIN"], "AST_UNCERTAIN", "AST_UNCERTAIN_NOT_RANKED"),
        (["TRIGGERED", "FAILED"], "AST_PARTIAL_FAILED", "AST_TRIGGERED_JEV_MISSED"),
    ]:
        ast = ast_summary(*statuses, ctx=ctx)
        result = compare_target(**comparison_inputs(ctx, jev, ast))
        assert (
            isinstance(result, TargetComparisonResult)
            and result.comparison_status == expected
        )
        assert result.jev_judgment is jev and jev.model_dump_json() == original
        diffs = {d.category_id: d for d in result.per_category_diffs}
        assert set(diffs) == set(ast.category_statuses)
        assert diffs["goods_blocking_road"].diff_type == kind
        assert all(d.jev_rank is None and d.jev_score is None for d in diffs.values())
        if expected == "AST_PARTIAL_FAILED":
            assert (
                result.topk_metrics is None
                and diffs["ast_only"].diff_type == "AST_FAILED"
            )
        else:
            assert (
                result.topk_metrics.jev_active_count
                == result.topk_metrics.intersection_count
                == 0
            )
            assert result.topk_metrics.topk_precision_ratio is None
        assert (
            TargetComparisonResult.model_validate_json(result.model_dump_json())
            == result
        )


@pytest.mark.parametrize(
    "ref_field", ["ranking_policy_ref", "non_violation_mapping_policy_ref"]
)
@pytest.mark.parametrize("ast_status", ["TRIGGERED", "FAILED", "UNCERTAIN", None])
def test_policy_hash_mismatch_stops_at_p0(
    ref_field: str, ast_status: str | None
) -> None:
    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.9)], 0)
    ast = ast_summary(ast_status) if ast_status else None
    inputs = comparison_inputs(
        ctx, jev, ast, ast_availability="AVAILABLE" if ast else "MISSING"
    )
    assert isinstance(compare_target(**inputs), TargetComparisonResult)
    data = jev.model_dump()
    data[ref_field]["content_hash"] += "-tampered"
    inputs["jev_judgment"] = type(jev).model_validate(data)
    result = compare_target(**inputs)
    assert (
        isinstance(result, ComparisonProtocolFailure)
        and result.error_code == "PROVENANCE_MISMATCH"
    )
    assert inputs["provenance"].jev_judgment_ref in result.source_refs


def test_comparator_cannot_be_called_without_a_policy_lock() -> None:
    ctx = sample_context()
    inputs = comparison_inputs(
        ctx, None, None, jev_availability="MISSING", ast_availability="MISSING"
    )
    del inputs["policy_lock"]
    with pytest.raises(TypeError, match="policy_lock"):
        compare_target(**inputs)


@pytest.mark.parametrize(
    ("j", "a", "status"),
    [
        ("MISSING", "MISSING", "BOTH_MISSING"),
        ("AVAILABLE", "MISSING", "AST_MISSING"),
        ("FAILED", "MISSING", "JEV_FAILED"),
        ("FAILED", "AVAILABLE", "JEV_FAILED"),
        ("MISSING", "AVAILABLE", "JEV_MISSING_TARGET"),
        ("AVAILABLE", "AVAILABLE", "AGREE_TOP1"),
    ],
)
def test_availability_matrix_enforces_objects_refs_and_status(
    j: str, a: str, status: str
) -> None:
    ctx = sample_context()
    sample_j = sample_jev(ctx, [(1, 0.9)], 0)
    sample_a = ast_summary("TRIGGERED")
    inputs = comparison_inputs(
        ctx,
        sample_j if j == "AVAILABLE" else None,
        sample_a if a == "AVAILABLE" else None,
        jev_availability=j,
        ast_availability=a,
    )
    result = compare_target(**inputs)
    assert isinstance(result, TargetComparisonResult)
    assert (
        result.jev_availability,
        result.ast_availability,
        result.comparison_status,
    ) == (j, a, status)
    assert (
        (result.ast_summary is not None)
        == (result.provenance.ast_summary_ref is not None)
        == (a == "AVAILABLE")
    )
    assert (
        (result.jev_judgment is not None)
        == (result.provenance.jev_judgment_ref is not None)
        == (j == "AVAILABLE")
    )
    assert (result.topk_metrics is not None) == (j == a == "AVAILABLE")
    assert (
        TargetComparisonResult.model_validate_json(result.model_dump_json()) == result
    )

    # This includes BOTH_MISSING mislabeled as AST_MISSING, and the reverse.
    wrong_status = "BOTH_MISSING" if status == "AST_MISSING" else "AST_MISSING"
    with pytest.raises(ValidationError):
        TargetComparisonResult.model_validate(
            {**result.model_dump(), "comparison_status": wrong_status}
        )
    bad_metrics = (
        None
        if result.topk_metrics
        else TopKMetrics(
            top1_hit=None,
            topk_hit=None,
            ast_triggered_count=0,
            jev_active_count=0,
            intersection_count=0,
        )
    )
    with pytest.raises(ValidationError):
        TargetComparisonResult.model_validate(
            {**result.model_dump(), "topk_metrics": bad_metrics}
        )
    for field, obj in (("jev_judgment", sample_j), ("ast_summary", sample_a)):
        ref_key = field + "_ref"
        p = inputs["provenance"]
        wrong_ref = p.model_copy(
            update={ref_key: None if getattr(p, ref_key) else "stray"}
        )
        for mutation in (
            {"provenance": wrong_ref},
            {field: None if inputs[field] is not None else obj},
        ):
            failure = compare_target(**{**inputs, **mutation})
            assert (
                isinstance(failure, ComparisonProtocolFailure)
                and failure.error_code == "PROVENANCE_MISMATCH"
            )
            with pytest.raises(ValidationError):
                TargetComparisonResult.model_validate(
                    {**result.model_dump(), **mutation}
                )


def test_p5_rejects_a_genuine_jev_invariant_violation() -> None:
    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.85)], 0)
    # Simulate a corrupted, already materialized record at the downstream boundary.
    broken = jev.model_copy(update={"active_ranking": []})
    ast = ast_summary("TRIGGERED")
    inputs = comparison_inputs(ctx, broken, ast)
    result = compare_target(**inputs)
    assert (
        isinstance(result, TargetComparisonResult)
        and result.comparison_status == "JEV_FAILED"
    )
    assert (
        result.jev_availability == "FAILED"
        and result.provenance.jev_judgment_ref is None
    )
    assert (
        result.jev_judgment is None
        and result.ast_summary == ast
        and result.topk_metrics is None
    )
    assert result.per_category_diffs[0].diff_type == "AST_ONLY_JEV_UNAVAILABLE"
    assert inputs["provenance"].jev_judgment_ref is not None


@pytest.mark.parametrize(
    ("field", "code"),
    [
        ("image_execution_id", "IMAGE_EXECUTION_MISMATCH"),
        ("target_instance_id", "TARGET_IDENTITY_MISMATCH"),
        ("bundle_digest", "BUNDLE_DIGEST_MISMATCH"),
        ("category_catalog_digest", "CATEGORY_CATALOG_MISMATCH"),
    ],
)
def test_source_identity_failures_precede_comparison(field: str, code: str) -> None:
    ctx = sample_context()
    inputs = comparison_inputs(
        ctx, sample_jev(ctx, [(1, 0.9)], 0), ast_summary("TRIGGERED")
    )
    inputs["provenance"] = inputs["provenance"].model_copy(update={field: "other"})
    result = compare_target(**inputs)
    assert isinstance(result, ComparisonProtocolFailure) and result.error_code == code


def test_topk_full_coverage_is_distinct_from_any_hit() -> None:
    ctx = sample_context()
    inputs = comparison_inputs(
        ctx,
        sample_jev(ctx, [(1, 0.90), (2, 0.85)], 0),
        ast_summary("TRIGGERED", "NON_TRIGGERED", "TRIGGERED"),
    )
    result = compare_target(**inputs)
    assert isinstance(result, TargetComparisonResult)
    metrics = result.topk_metrics
    assert metrics is not None
    assert (
        metrics.top1_hit,
        metrics.topk_hit,
        metrics.topk_coverage_ratio,
        metrics.topk_precision_ratio,
    ) == (True, False, 0.5, 0.5)
    with pytest.raises(ValidationError):
        TopKMetrics.model_validate({**metrics.model_dump(), "intersection_count": 3})


@pytest.mark.parametrize("field", ["ranking_policy_ref", "mapping_policy_ref"])
def test_locked_policy_hash_is_verified_independently_of_the_judgment(
    field: str,
) -> None:
    ctx = sample_context()
    args = comparison_inputs(
        ctx, sample_jev(ctx, [(1, 0.9)], 0), ast_summary("TRIGGERED")
    )
    assert isinstance(compare_target(**args), TargetComparisonResult)
    lock = args["policy_lock"]
    changed = lock.model_dump()
    changed[field]["content_hash"] = "sha256:other"
    result = compare_target(
        **{**args, "policy_lock": type(lock).model_validate(changed)}
    )
    assert (
        isinstance(result, ComparisonProtocolFailure)
        and result.error_code == "PROVENANCE_MISMATCH"
    )


def test_evidence_rule_hash_mismatch_is_a_protocol_failure() -> None:
    from jimu.runtime.evidence import assess_category_evidence

    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.9)], 0)
    ast = ast_summary("TRIGGERED")
    args = comparison_inputs(ctx, jev, ast)
    evidence = assess_category_evidence(
        image_execution_id=ast.image_execution_id,
        target_instance_id=ast.target_instance_id,
        rule_ref=jev.active_ranking[0].rule_ref,
        category_id=jev.active_ranking[0].category_id,
        dependencies=[],
        n04_final_attempt_id=None,
        n05_execution_id=None,
    )
    args["provenance"] = args["provenance"].model_copy(
        update={"evidence_completeness_refs": ["evidence/b"]}
    )
    args["evidence_completeness_by_category"] = [evidence]
    valid = compare_target(**args)
    assert isinstance(valid, TargetComparisonResult)
    assert valid.per_category_diffs[0].evidence_completeness_status == "COMPLETE"
    ref = evidence.rule_ref.model_copy(update={"content_hash": "other"})
    args["evidence_completeness_by_category"] = [
        evidence.model_copy(update={"rule_ref": ref})
    ]
    failure = compare_target(**args)
    assert (
        isinstance(failure, ComparisonProtocolFailure)
        and failure.error_code == "RULE_VERSION_MISMATCH"
    )
    args["jev_judgment"] = jev.model_copy(update={"active_ranking": []})
    assert compare_target(**args) == failure


@pytest.mark.parametrize(
    ("statuses", "expected", "diff_types"),
    [
        (["FAILED"], "AST_FAILED", ["AST_FAILED"]),
        (
            ["FAILED", "TRIGGERED"],
            "AST_PARTIAL_FAILED",
            ["AST_FAILED", "AST_ONLY_JEV_UNAVAILABLE"],
        ),
        (["UNCERTAIN"], "AST_UNCERTAIN", ["AST_ONLY_JEV_UNAVAILABLE"]),
        (["TRIGGERED"], "JEV_FAILED", ["AST_ONLY_JEV_UNAVAILABLE"]),
    ],
)
def test_damaged_jev_preserves_ast_priority_and_round_trips(
    statuses: list[str], expected: str, diff_types: list[str]
) -> None:
    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.9)], 0)
    assert jev.top_verdict == "VIOLATION" and jev.mapping_audit.top1_score == 0.9
    broken = jev.model_copy(update={"active_ranking": []})
    ast = ast_summary(*statuses)
    inputs = comparison_inputs(ctx, broken, ast)
    result = compare_target(**inputs)
    assert isinstance(result, TargetComparisonResult)
    assert (
        result.comparison_status,
        result.jev_availability,
        result.ast_availability,
    ) == (expected, "FAILED", "AVAILABLE")
    assert result.jev_judgment is None and result.provenance.jev_judgment_ref is None
    assert result.topk_metrics is None and result.ast_summary == ast
    assert result.provenance.ast_summary_ref == inputs["provenance"].ast_summary_ref
    assert inputs["provenance"].jev_judgment_ref is not None
    assert [d.category_id for d in result.per_category_diffs] == sorted(
        ast.category_statuses
    )
    assert [d.ast_status for d in result.per_category_diffs] == statuses
    assert [d.diff_type for d in result.per_category_diffs] == diff_types
    assert [
        d.rule_judgment_ref for d in result.per_category_diffs
    ] == ast.rule_judgment_refs
    assert all(
        d.jev_rank is None and d.jev_score is None for d in result.per_category_diffs
    )
    assert (
        TargetComparisonResult.model_validate_json(result.model_dump_json()) == result
    )
    upstream = comparison_inputs(ctx, None, ast, jev_availability="FAILED")
    assert compare_target(**upstream) == result


@pytest.mark.parametrize(
    "field", ["ranking_policy_ref", "non_violation_mapping_policy_ref"]
)
def test_p0_policy_mismatch_precedes_damaged_jev_and_ast_failure(field: str) -> None:
    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.9)], 0)
    bad_ref = getattr(jev, field).model_copy(update={"content_hash": "other"})
    broken = jev.model_copy(update={"active_ranking": [], field: bad_ref})
    result = compare_target(**comparison_inputs(ctx, broken, ast_summary("FAILED")))
    assert isinstance(result, ComparisonProtocolFailure)
    assert result.error_code == "PROVENANCE_MISMATCH"


def test_comparator_revalidates_nested_mapping_audit_before_p4() -> None:
    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.9)], 0)
    audit = jev.mapping_audit.model_copy(update={"margin": 1.0})
    broken = jev.model_copy(update={"mapping_audit": audit})
    assert broken.active_ranking and broken.top_verdict == "VIOLATION"
    result = compare_target(**comparison_inputs(ctx, broken, ast_summary("UNCERTAIN")))
    assert isinstance(result, TargetComparisonResult)
    assert (result.comparison_status, result.jev_availability) == (
        "AST_UNCERTAIN",
        "FAILED",
    )
    assert result.jev_judgment is None and result.topk_metrics is None
    assert (
        TargetComparisonResult.model_validate_json(result.model_dump_json()) == result
    )


def test_failed_jev_never_uses_unreadable_rank_rows_for_diffs() -> None:
    from jimu.runtime.evidence import assess_category_evidence

    ctx = sample_context()
    jev = sample_jev(ctx, [(1, 0.9)], 0)
    broken = jev.model_copy(update={"raw_ranking": [None]})
    ast = ast_summary("TRIGGERED", "FAILED")
    inputs = comparison_inputs(ctx, broken, ast)
    evaluation = ctx.active_evaluations[0]
    evidence = assess_category_evidence(
        image_execution_id=ast.image_execution_id,
        target_instance_id=ast.target_instance_id,
        rule_ref=evaluation.rule_ref,
        category_id=evaluation.category_id,
        dependencies=[],
        n04_final_attempt_id=None,
        n05_execution_id=None,
    )
    inputs["evidence_completeness_by_category"] = [evidence]
    inputs["provenance"] = inputs["provenance"].model_copy(
        update={"evidence_completeness_refs": ["evidence/b"]}
    )
    result = compare_target(**inputs)
    assert isinstance(result, TargetComparisonResult)
    assert (result.jev_availability, result.comparison_status) == (
        "FAILED",
        "AST_PARTIAL_FAILED",
    )
    assert [d.diff_type for d in result.per_category_diffs] == [
        "AST_ONLY_JEV_UNAVAILABLE",
        "AST_FAILED",
    ]
    assert result.per_category_diffs[0].evidence_completeness_status == "COMPLETE"
    assert (
        TargetComparisonResult.model_validate_json(result.model_dump_json()) == result
    )
