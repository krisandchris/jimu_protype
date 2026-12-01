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
    observations = {}
    tool_facts = {}
    outcomes = {o.entry_id: o for o in snapshot.tool_outcomes}
    final_runs = {o.entry_id: o.tool_run_id for o in snapshot.tool_outcomes}
    planned_steps = {(b.rule_ref, b.step_key): b for b in snapshot.tool_bindings}
    for record in snapshot.facts:
        source = record.fact_ref
        if source.question_ref is not None:
            key = (source.scope, source.question_ref.asset_id, source.field_key)
            if key in observations:
                raise ValueError("ambiguous producer versions for an observation")
            observations[key] = record
        else:
            assert record.entry_id is not None and record.tool_run_id is not None
            if (
                final_runs.setdefault(record.entry_id, record.tool_run_id)
                != record.tool_run_id
            ):
                raise ValueError("fact refers to another run of the locked entry")
            tool_facts[record.entry_id, record.tool_run_id, source.fact_key] = record
    result = []
    for binding in compiled.bindings:
        dep = binding.dependency
        outcome = None
        step = None
        if isinstance(dep, CompiledRuleFieldDependency):
            global_scope = dep.target_scope == "GLOBAL"
            ref = ResolvedFactRef(
                source="observation",
                scope="GLOBAL" if global_scope else "TARGET",
                image_execution_id=snapshot.image_execution_id,
                target_instance_id=None
                if global_scope
                else snapshot.target_instance_id,
                question_ref=dep.question_ref,
                field_key=dep.field_key,
            )
            producer = dep.question_ref
            row = (
                observations.get((ref.scope, producer.asset_id, dep.field_key))
                if dep.target_scope in ("BOTH", "GLOBAL", evaluation.target_kind)
                else None
            )
            if row is not None and row.fact_ref != ref:
                raise ValueError(
                    "resolved fact differs from the locked producer identity"
                )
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
            step = planned_steps.get((evaluation.rule_ref, dep.step_key))
            if step is None:
                raise ValueError("missing locked binding for rule-local tool step")
            if (step.tool_ref, step.target_instance_id) != (
                dep.tool_ref,
                ref.target_instance_id,
            ):
                raise ValueError(
                    "planned entry differs from the locked tool or target scope"
                )
            outcome = outcomes.get(step.entry_id)
            run = final_runs.get(step.entry_id)
            row = (
                tool_facts.get((step.entry_id, run, dep.fact_key))
                if run is not None
                else None
            )
            producer = dep.tool_ref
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
                    fact_ref=ref,
                    record=row,
                    tool_binding=step,
                    tool_outcome=outcome,
                    evidence=evidence,
                ),
            )
        )
    return sorted(
        result, key=lambda b: (b.trace.evidence.source, b.trace.evidence.dependency_id)
    )
