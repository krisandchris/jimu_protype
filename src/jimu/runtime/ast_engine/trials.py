"""Boolean observation trials over the same compiled AST and final fact resolver."""

from itertools import product

from pydantic import Field

from jimu.contracts import (
    AssetVersionRef,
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
from jimu.contracts.wp_a1_types import matches_canonical_value

from .evaluator import evaluate_rule


class TrialRow(StrictModel):
    inputs: dict[str, TruthValue]
    result: RuleEvaluationResult


class ObservationTrialAnswer(StrictModel):
    question_ref: AssetVersionRef
    field_key: str
    value: bool | str | None


class ObservationTrialTarget(StrictModel):
    image_execution_id: str = Field(min_length=1)
    target_instance_id: str = Field(min_length=1)
    answers: list[ObservationTrialAnswer]


def observation_trial(
    rule: CompiledRuleAST,
    target: RuleTargetEvaluation,
    sample: ObservationTrialTarget,
) -> RuleEvaluationResult:
    """Evaluate a single target with typed, explicitly supplied observation answers."""
    if sample.target_instance_id != target.target_instance_id:
        raise ValueError("sample and evaluation target differ")
    fields = {}
    for binding in rule.bindings:
        dep = binding.dependency
        if not isinstance(
            dep, CompiledRuleFieldDependency
        ) or binding.value_type.kind not in ("boolean", "enum"):
            raise ValueError("observation replay requires Boolean or enum target facts")
        fields[dep.question_ref, dep.field_key] = binding.value_type
    answers = {
        (answer.question_ref, answer.field_key): answer.value
        for answer in sample.answers
    }
    if len(answers) != len(sample.answers) or answers.keys() != fields.keys():
        raise ValueError(
            "answers must match each exact compiled observation field once"
        )
    records = []
    attempt = "offline-observation-replay"
    for (ref, field), value in sorted(
        answers.items(), key=lambda pair: (pair[0][0].asset_id, pair[0][1])
    ):
        if value is not None and not matches_canonical_value(fields[ref, field], value):
            raise ValueError(
                f"answer does not match the compiled type: {ref.asset_id}/{field}"
            )
        records.append(
            FinalFactRecord(
                fact_id=f"{ref.asset_id}:{field}",
                execution_ref=attempt,
                status="UNKNOWN" if value is None else "KNOWN",
                value=value,
                fact_ref=ResolvedFactRef(
                    source="observation",
                    image_execution_id=sample.image_execution_id,
                    target_instance_id=sample.target_instance_id,
                    scope="TARGET",
                    question_ref=ref,
                    field_key=field,
                ),
            )
        )
    return evaluate_rule(
        rule,
        target,
        FinalFactSnapshot(
            image_execution_id=sample.image_execution_id,
            target_instance_id=sample.target_instance_id,
            n04_final_attempt_id=attempt,
            n05_execution_id=None,
            facts=records,
        ),
    )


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
