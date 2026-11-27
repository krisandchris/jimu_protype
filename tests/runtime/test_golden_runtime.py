"""Run the eleven frozen examples through the public runtime entry points."""

import json

import pytest

from jimu.contracts import (
    AssetVersionRef,
    EvidenceDependencyRef,
    N06RequestContext,
    RuleJudgment,
    RuleTargetEvaluation,
    TargetComparisonResult,
)
from jimu.runtime.aggregation import aggregate_judgments
from jimu.runtime.comparator import compare_target
from jimu.runtime.evidence import assess_category_evidence
from jimu.runtime.n06_ranking import validate_n06_output
from tests.samples import (
    case_02_wire,
    case_bytes,
    comparison_inputs,
    sample_context,
    sample_ref,
    wire_target,
)


def assert_projection(actual, expected, field="") -> None:
    """Compare every published field and every list element, including order."""
    if isinstance(expected, dict):
        assert actual.keys() >= expected.keys()
        for key, value in expected.items():
            assert_projection(actual[key], value, key)
    elif isinstance(expected, list):
        for item, value in zip(actual, expected, strict=True):
            assert_projection(item, value, field)
    elif field.endswith("_ratio") and expected is not None:
        assert round(actual, 10) == expected
    else:
        assert actual == expected


@pytest.mark.parametrize("case", ["01", "02", "03", "04", "05"])
def test_wp_a2_golden_through_n06(case: str) -> None:
    expected = json.loads(case_bytes(case, "expected"))
    raw = case_bytes(case)
    ctx = sample_context()
    if case == "02":
        ctx, wire = case_02_wire()
        raw = wire.encode()
    elif case == "03":
        rows = json.loads(raw)
        ctx = sample_context(
            categories=[r["category_id"] for r in rows], top_k=len(rows)
        )
        target = wire_target(0, [(i, r["score"]) for i, r in enumerate(rows, 1)], 0)
        raw = json.dumps({"results": [target]}).encode()
    (outcome,) = validate_n06_output(raw, ctx)
    if case in ("04", "05"):
        assert outcome.model_dump(mode="json") == expected
        return
    j = outcome.jev_judgment
    assert j is not None and outcome.status == "SUCCEEDED"
    if case == "01":
        assert {
            "raw_ranking_category_indices": [r.category_index for r in j.raw_ranking],
            "active_ranking_category_indices": [
                r.category_index for r in j.active_ranking
            ],
            "active_ranking_count": len(j.active_ranking),
        } == expected
    elif case == "02":
        assert_projection(j.model_dump(), expected)
        assert_projection(
            j.model_dump(),
            {"active_ranking": json.loads(case_bytes(case))["active_ranking"]},
        )
    else:
        assert_projection([c.model_dump() for c in j.active_ranking], expected)


def _dependencies(category: dict) -> list[EvidenceDependencyRef]:
    refs = []
    for key, required in (
        ("required_dependencies", True),
        ("optional_dependencies", False),
    ):
        for row in category[key]:
            name = row["dependency_id"]
            source = row.get("source", "observation")
            assert row.get("required", required) == required
            producer = AssetVersionRef(
                asset_id=name if source == "tool" else f"question_{name}",
                version="1.0.0",
                content_hash="sha256:" + name.replace("_", ""),
            )
            refs.append(
                EvidenceDependencyRef(
                    source=source,
                    dependency_id=name,
                    fact_status=row["fact_status"],
                    required=required,
                    target_scope=row.get("scope", "OBJECT"),
                    source_ast_paths=["$.root"],
                    producer_ref=producer,
                )
            )
    return refs


@pytest.mark.parametrize("case", ["01", "02"])
def test_wp_a345_golden_through_evidence(case: str) -> None:
    source = json.loads(case_bytes(case, suite="wp_a345"))
    expected = json.loads(case_bytes(case, "expected", "wp_a345"))
    results = []
    for c in source["categories"]:
        deps = _dependencies(c)
        result = assess_category_evidence(
            image_execution_id=source.get("image_execution_id", "fixture-image"),
            target_instance_id=source.get("target_instance_id", "fixture-target"),
            category_id=c["category_id"],
            rule_ref=AssetVersionRef.model_validate(c["rule_ref"])
            if "rule_ref" in c
            else sample_ref(c["category_id"]),
            dependencies=deps,
            n04_final_attempt_id="attempt"
            if any(d.source == "observation" for d in deps)
            else None,
            n05_execution_id="execution"
            if any(d.source == "tool" for d in deps)
            else None,
        )
        results.append(result.model_dump())
    assert_projection({"results": results}, expected)


def test_wp_a345_golden_through_ast_aggregation() -> None:
    source = json.loads(case_bytes("03", suite="wp_a345"))
    expected = json.loads(case_bytes("03", "expected", "wp_a345"))
    image, target = source["image_execution_id"], source["target_instance_id"]
    evaluations, judgments = [], []
    for row in source["rule_judgments"]:
        rule_id, version = row["rule_ref"].split("@")
        rule = AssetVersionRef(
            asset_id=rule_id, version=version, content_hash=f"fixture:{rule_id}"
        )
        evaluation = RuleTargetEvaluation(
            category_id=row["category_id"],
            rule_ref=rule,
            target_instance_id=target,
            target_kind="OBJECT",
            applicable_subject_ref=sample_ref("subject"),
        )
        evaluations.append(evaluation)
        judgments.append(
            RuleJudgment(
                rule_ref=rule,
                category_id=evaluation.category_id,
                target_instance_id=target,
                image_execution_id=image,
                status=row["status"],
                rule_trace_ref=row["rule_trace_ref"],
                error_code=row.get("error_code"),
                consumed_fact_refs=[],
                unavailable_fact_refs=[],
            )
        )
    assert (
        aggregate_judgments(image, target, evaluations, judgments).model_dump()
        == expected
    )


def _ast_rows(ast: dict) -> dict[str, str]:
    return {
        category: status
        for field, status in (
            ("triggered_categories", "TRIGGERED"),
            ("non_triggered_categories", "NON_TRIGGERED"),
            ("uncertain_categories", "UNCERTAIN"),
            ("failed_categories", "FAILED"),
        )
        for category in ast[field]
    }


@pytest.mark.parametrize("case", ["04", "05", "06"])
def test_wp_a345_golden_through_comparator(case: str) -> None:
    source = json.loads(case_bytes(case, suite="wp_a345"))
    expected = json.loads(case_bytes(case, "expected", "wp_a345"))
    if case == "06":
        # DECISIONS_M1_2 changes exactly O006's primary status in this projection.
        o006, o007 = expected["results"]
        assert (o006["target_instance_id"], o006["comparison_status"]) == (
            "O006",
            "JEV_FAILED",
        )
        expected = {
            "results": [{**o006, "comparison_status": "AST_PARTIAL_FAILED"}, o007]
        }
    image = source["image_execution_id"]
    targets = source["targets"] if case == "06" else [source]
    categories = sorted({c for t in targets for c in _ast_rows(t["ast"])})
    sample = sample_context(
        categories=categories,
        image=image,
        target=targets[0]["target_instance_id"],
        min_score=0,
        top_k=len(categories),
    )
    data = sample.model_dump()
    data["target_catalog"]["entries"] = [
        {
            "target_ref_index": i,
            "target_instance_id": t["target_instance_id"],
            "target_kind": "OBJECT",
        }
        for i, t in enumerate(targets)
    ]
    data["active_evaluations"] = [
        {**e.model_dump(), "target_instance_id": t["target_instance_id"]}
        for t in targets
        for e in sample.active_evaluations
        if e.category_id in _ast_rows(t["ast"])
    ]
    ctx = N06RequestContext.model_validate(data)
    indices = {e.category_id: e.category_index for e in ctx.category_catalog.entries}
    wire = []
    for i, t in enumerate(targets):
        if t.get("jev_status") == "FAILED":
            # Reproduce the Case 06 diagnostic with an unresolved evidence index.
            row = wire_target(i, [(indices["category_a"], 0.9)], 0)
            row["ranked_categories"][0]["evidence"]["tool_evidence_indices"] = [99]
        else:
            j = t["jev"]
            scores = [
                (indices[r["category_id"]], r["score"]) for r in j["active_ranking"]
            ]
            v = j.get(
                "non_violation_score", 1 if j["top_verdict"] == "NON_VIOLATION" else 0
            )
            row = wire_target(i, scores, v)
        wire.append(row)

    # Both targets in Case 06 share the same image, locked request and N06 call.
    outcomes = validate_n06_output(json.dumps({"results": wire}), ctx)
    results = []
    for i, (t, outcome) in enumerate(zip(targets, outcomes, strict=True)):
        target = t["target_instance_id"]
        states = _ast_rows(t["ast"])
        traces = t["ast"].get(
            "rule_judgment_refs", [f"trace/{c}" for c in sorted(states)]
        )
        trace_by_category = dict(zip(sorted(states), traces, strict=True))
        evaluations = [
            e for e in ctx.active_evaluations if e.target_instance_id == target
        ]
        judgments = [
            RuleJudgment(
                rule_ref=e.rule_ref,
                category_id=e.category_id,
                target_instance_id=target,
                image_execution_id=image,
                status=states[e.category_id],
                rule_trace_ref=trace_by_category[e.category_id],
                error_code="REQUIRED_FACT_UNAVAILABLE"
                if states[e.category_id] == "FAILED"
                else None,
                consumed_fact_refs=[],
                unavailable_fact_refs=[],
            )
            for e in evaluations
        ]
        ast = aggregate_judgments(image, target, evaluations, judgments)
        assert_projection(ast.model_dump(), t["ast"])
        jev = outcome.jev_judgment
        if jev is None:
            assert outcome.status == "JEV_FAILED" and [
                e.name for e in outcome.error_codes
            ] == [t["jev_error_code"]]
        else:
            assert outcome.status == "SUCCEEDED"
            assert_projection(jev.model_dump(), t["jev"])
        args = comparison_inputs(
            ctx,
            jev,
            ast,
            jev_availability="AVAILABLE" if jev else "FAILED",
            target_index=i,
        )
        result = compare_target(**args)
        assert isinstance(result, TargetComparisonResult)
        results.append(result.model_dump())
    assert_projection({"results": results} if case == "06" else results[0], expected)


def test_evidence_partitions_optional_failures_and_rejects_duplicate_facts() -> None:
    def fact(name, status, required=False):
        return EvidenceDependencyRef(
            source="observation",
            dependency_id=name,
            fact_status=status,
            required=required,
            target_scope="OBJECT",
            source_ast_paths=["$.root"],
            producer_ref=sample_ref(name),
        )

    facts = [
        fact("z", "ERROR"),
        fact("ok", "NULL", True),
        fact("a", "ERROR"),
        fact("absent", "NOT_APPLICABLE", True),
        fact("missing", "MISSING"),
        fact("unavailable", "UNAVAILABLE"),
    ]
    args = dict(
        image_execution_id="image",
        target_instance_id="target",
        category_id="category",
        rule_ref=sample_ref("rule"),
        n04_final_attempt_id="final",
        n05_execution_id=None,
    )
    result = assess_category_evidence(**args, dependencies=facts)
    assert (
        result.status,
        result.required_valid_count,
        result.optional_failed_count,
    ) == ("PARTIAL", 2, 4)
    assert [d.dependency_id for d in result.error_dependency_refs] == ["a", "z"]
    assert [d.dependency_id for d in result.missing_dependency_refs] == ["missing"]
    assert [d.dependency_id for d in result.unavailable_dependency_refs] == [
        "unavailable"
    ]
    with pytest.raises(ValueError, match="duplicate dependency"):
        assess_category_evidence(**args, dependencies=[*facts, fact("ok", "KNOWN")])
