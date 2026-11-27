"""Bind compiled dependency identities to the final, category-local fact view."""

from dataclasses import dataclass

from jimu.contracts import (
    CompiledRuleFieldDependency,
    EvidenceDependencyRef,
    FactAvailability,
    ResolvedFactRef,
    RuleTargetEvaluation,
)
from jimu.contracts.wp_a1_ast import CompiledFactBinding, CompiledRuleAST
from jimu.contracts.wp_a1_trace import (
    FinalFactRecord,
    FinalFactSnapshot,
    FinalToolOutcome,
    RuleTraceFact,
)
from jimu.contracts.wp_a1_types import matches_canonical_value


@dataclass(frozen=True)
class BoundFact:
    binding: CompiledFactBinding
    trace: RuleTraceFact


def _availability(
    record: FinalFactRecord | None,
    binding: CompiledFactBinding,
    outcome: FinalToolOutcome | None,
) -> FactAvailability:
    if outcome is not None and outcome.status != "succeeded":
        if record is not None:
            raise ValueError("a step without output facts cannot supply a fact record")
        if outcome.status == "succeeded_no_fact":
            return "UNKNOWN"
        if outcome.status == "plan_error":
            return "ERROR"
        if outcome.not_applicable_proof_ref is not None:
            return "NOT_APPLICABLE"
        return "UNAVAILABLE"
    if record is None:
        return "MISSING"
    if record.status == "NULL" or (record.status == "KNOWN" and record.value is None):
        return "NULL" if binding.nullable else "ERROR"
    if record.status == "KNOWN" and not matches_canonical_value(
        binding.value_type, record.value
    ):
        return "ERROR"
    return record.status


def _address(ref: ResolvedFactRef) -> tuple[str, str, str, str | None, str | None]:
    producer = ref.question_ref or ref.tool_ref
    assert producer is not None
    return (
        ref.source,
        producer.asset_id,
        ref.scope,
        ref.step_key,
        ref.field_key if ref.source == "observation" else ref.fact_key,
    )


def resolve_facts(
    compiled: CompiledRuleAST,
    evaluation: RuleTargetEvaluation,
    snapshot: FinalFactSnapshot,
) -> list[BoundFact]:
    if (
        compiled.rule_ref != evaluation.rule_ref
        or evaluation.target_instance_id != snapshot.target_instance_id
        or compiled.target_scope not in ("BOTH", evaluation.target_kind)
    ):
        raise ValueError("rule, evaluation and final snapshot identities disagree")
    by_address = {}
    for record in snapshot.facts:
        address = _address(record.fact_ref)
        if address in by_address:
            raise ValueError("ambiguous producer versions for the same snapshot fact")
        by_address[address] = record
    outcomes = {
        (o.tool_ref.asset_id, o.step_key, o.target_instance_id): o
        for o in snapshot.tool_outcomes
    }
    result = []
    for binding in compiled.bindings:
        dep = binding.dependency
        outcome = None
        if isinstance(dep, CompiledRuleFieldDependency):
            ref = ResolvedFactRef(
                source="observation",
                scope="TARGET",
                image_execution_id=snapshot.image_execution_id,
                target_instance_id=snapshot.target_instance_id,
                question_ref=dep.question_ref,
                field_key=dep.field_key,
            )
            producer = dep.question_ref
        else:
            ref = ResolvedFactRef(
                source="tool",
                scope=dep.target_scope,
                image_execution_id=snapshot.image_execution_id,
                target_instance_id=snapshot.target_instance_id
                if dep.target_scope == "TARGET"
                else None,
                tool_ref=dep.tool_ref,
                step_key=dep.step_key,
                fact_key=dep.fact_key,
            )
            outcome = outcomes.get(
                (dep.tool_ref.asset_id, dep.step_key, ref.target_instance_id)
            )
            if outcome is not None and outcome.tool_ref != dep.tool_ref:
                raise ValueError(
                    "final tool outcome differs from the locked producer revision"
                )
            producer = dep.tool_ref
        row = by_address.get(_address(ref))
        if row is not None and row.fact_ref != ref:
            raise ValueError("resolved fact differs from the locked producer identity")
        evidence = EvidenceDependencyRef(
            source=ref.source,
            dependency_id=binding.evidence_key[1],
            source_ast_paths=dep.source_ast_paths,
            fact_status=_availability(row, binding, outcome),
            required=dep.required,
            target_scope=dep.target_scope,
            producer_ref=producer,
        )
        result.append(
            BoundFact(
                binding,
                RuleTraceFact(
                    fact_ref=ref, record=row, tool_outcome=outcome, evidence=evidence
                ),
            )
        )
    return sorted(
        result, key=lambda b: (b.trace.evidence.source, b.trace.evidence.dependency_id)
    )
