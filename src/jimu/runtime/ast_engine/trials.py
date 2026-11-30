"""Boolean observation trials over the same compiled AST and final fact resolver."""

from itertools import product

from jimu.contracts import (
    CompiledRuleAST,
    CompiledRuleFieldDependency,
    FinalFactRecord,
    FinalFactSnapshot,
    ResolvedFactRef,
    RuleEvaluationResult,
    RuleTargetEvaluation,
    StrictModel,
)
from jimu.contracts.wp_a1_trace import TruthValue

from .evaluator import evaluate_rule


class TrialRow(StrictModel):
    inputs: dict[str, TruthValue]
    result: RuleEvaluationResult


def boolean_trials(
    rule: CompiledRuleAST,
    target: RuleTargetEvaluation,
    inputs: dict[str, TruthValue] | None,
) -> list[TrialRow]:
    columns = {}
    for binding in rule.bindings:
        dep = binding.dependency
        if not isinstance(dep, CompiledRuleFieldDependency) or (
            binding.value_type.kind != "boolean"
        ):
            raise ValueError("truth table requires Boolean observation fields")
        name = f"{dep.question_ref.asset_id}:{dep.field_key}"
        columns[name] = dep
    if inputs is not None and inputs.keys() != columns.keys():
        raise ValueError("trial fields differ from the compiled rule")
    if inputs is None and len(columns) > 5:
        raise ValueError("truth table exceeds 243 rows; submit one trial")
    values: tuple[TruthValue, ...] = ("true", "false", "unknown")
    cases = (
        [inputs]
        if inputs is not None
        else [
            dict(zip(columns, row, strict=True))
            for row in product(values, repeat=len(columns))
        ]
    )
    rows = []
    for case in cases:
        facts = []
        for name, dep in columns.items():
            value = case[name]
            facts.append(
                FinalFactRecord(
                    fact_id=name,
                    execution_ref="workbench-attempt",
                    status="UNKNOWN" if value == "unknown" else "KNOWN",
                    value=None if value == "unknown" else value == "true",
                    fact_ref=ResolvedFactRef(
                        source="observation",
                        image_execution_id="workbench-trial",
                        target_instance_id=target.target_instance_id,
                        scope="TARGET",
                        question_ref=dep.question_ref,
                        field_key=dep.field_key,
                    ),
                )
            )
        snapshot = FinalFactSnapshot(
            image_execution_id="workbench-trial",
            target_instance_id=target.target_instance_id,
            n04_final_attempt_id="workbench-attempt",
            n05_execution_id=None,
            facts=facts,
        )
        rows.append(TrialRow(inputs=case, result=evaluate_rule(rule, target, snapshot)))
    return rows
