"""Execute the exact WP-A1 §10 projections against the compiler and runtime."""

import json

import pytest
from pydantic import ValidationError

from jimu.compiler.rule_ast import compile_rule_ast
from jimu.contracts import RuleToolStep, ToolFactRef
from jimu.runtime.ast_engine import evaluate_rule
from tests.ast_samples import (
    EVALUATION,
    binary,
    compiled,
    context,
    fact,
    field,
    observation,
    producer,
    snapshot,
    tool_binding,
    tool_record,
)
from tests.samples import case_bytes


def archived(case, side="input"):
    return json.loads(case_bytes(case, side, suite="wp_a1"))


@pytest.mark.parametrize("case", ["01", "02", "05"])
def test_frozen_compile_projections_and_runtime_binding(case):
    raw = archived(case)
    ctx = context()
    if case == "01":
        ref = raw["root"]["left"]["declaration"]["fact_ref"]
        from jimu.contracts import AssetVersionRef

        question = AssetVersionRef.model_validate(ref["question_ref"])
        ctx = ctx.model_copy(
            update={
                "questions": [
                    producer(
                        question,
                        [field(ref["field_key"], raw["root"]["right"]["value_type"])],
                    )
                ]
            }
        )
    elif case == "05":
        ref = ToolFactRef.model_validate(raw["root"]["declaration"]["fact_ref"])
        ctx = ctx.model_copy(
            update={
                "tools": [producer(ref.tool_ref, [field(ref.fact_key)])],
                "tool_plan_steps": [
                    RuleToolStep(
                        step_key=ref.step_key,
                        tool_ref=ref.tool_ref,
                        tool_scope="GLOBAL",
                    )
                ],
            }
        )
    result = compile_rule_ast(raw, ctx)
    output = {"compile_status": result.compile_status}
    if case == "02":
        (error,) = result.errors
        output["error"] = error.model_dump(exclude={"rule_ref"})
    else:
        artifact = result.compiled
        assert artifact is not None
        (binding,) = artifact.bindings
        dep = binding.dependency
        output.update(
            root_type=result.root_type.model_dump(),
            target_scope=dep.target_scope,
            required=dep.required,
        )
        if case == "01":
            output["dependency_count"] = len(artifact.bindings)
            row = fact(dep.field_key, "KNOWN", "parked", question=dep.question_ref)
        else:
            row = tool_record(tool=dep.tool_ref, step=dep.step_key, key=dep.fact_key)
        bindings = (
            [tool_binding(step=dep.step_key, tool=dep.tool_ref)] if case == "05" else []
        )
        res = evaluate_rule(artifact, EVALUATION, snapshot(row, bindings=bindings))
        assert res.judgment.status == "TRIGGERED"
        if case == "05":
            resolved = res.trace.facts[0].fact_ref
            output.update(
                fact_source=resolved.source,
                runtime_target_instance_id=resolved.target_instance_id,
            )
    assert output == archived(case, "expected")


@pytest.mark.parametrize("case", ["03", "04"])
def test_frozen_runtime_semantic_projections(case):
    raw = archived(case)
    facts = raw["facts"]
    expr = binary(
        raw["operator"], *(observation(f["fact_key"], f["required"]) for f in facts)
    )
    art = compiled(expr, [field(f["fact_key"]) for f in facts])
    final = snapshot(
        *(fact(f["fact_key"], f["status"].upper(), f["value"]) for f in facts)
    )
    res = evaluate_rule(art, EVALUATION, final)
    output = {"rule_judgment": res.judgment.status}
    if case == "03":
        assert res.trace.nodes == [] and res.judgment.status != "NON_TRIGGERED"
        output.update(
            error_code=res.judgment.error_code, logical_evaluation="NOT_EXECUTED"
        )
    else:
        output.update(
            logical_result=res.trace.nodes[-1].truth.value.upper(),
            required_fact_failure=bool(res.evidence.required_failed_count),
        )
    assert output == archived(case, "expected")


def test_frozen_global_negative_projection():
    raw = archived("05_invalid")
    with pytest.raises(ValidationError) as exc:
        ToolFactRef.model_validate(raw)
    assert {
        "compile_status": "blocked",
        "error": exc.value.errors()[0]["type"],
    } == archived("05_invalid", "expected")
