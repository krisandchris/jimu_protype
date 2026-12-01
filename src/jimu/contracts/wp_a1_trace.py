"""Data exchanged between final fact resolution, A1 evaluation and A4 aggregation."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Literal, Self, TypeAlias

from pydantic import AfterValidator, Field, JsonValue, model_validator

from .base import AssetVersionRef, StrictModel, require_unique
from .evaluation import ResolvedFactRef, RuleTargetEvaluation
from .wp_a1_ast import BinaryOperator, RegistryVersion, UnaryOperator
from .wp_a1_types import require_auditable_integer
from .wp_a3_evidence import (
    CategoryEvidenceCompleteness,
    EvidenceDependencyRef,
    FactAvailability,
)
from .wp_a4_ast import RuleJudgment, RuleJudgmentStatus, TargetASTSummary

TruthValue: TypeAlias = Literal["true", "false", "unknown"]


TRUTH_JUDGMENTS: Mapping[TruthValue, RuleJudgmentStatus] = MappingProxyType(
    {
        "true": "TRIGGERED",
        "false": "NON_TRIGGERED",
        "unknown": "UNCERTAIN",
    }
)


class TruthValueModel(StrictModel):
    value: TruthValue


def _ordered_value(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {key: _ordered_value(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_ordered_value(item) for item in value]
    if type(value) is int:
        require_auditable_integer(value)
    return value


_AuditValue: TypeAlias = Annotated[JsonValue, AfterValidator(_ordered_value)]


class RuleToolEntryBinding(StrictModel):
    """Planner's projection of a rule-local step onto one physical entry."""

    rule_ref: AssetVersionRef
    step_key: str = Field(min_length=1)
    template_step_id: str = Field(min_length=1)
    entry_id: str = Field(min_length=1)
    tool_ref: AssetVersionRef
    target_instance_id: str | None


class FinalFactRecord(StrictModel):
    fact_ref: ResolvedFactRef
    fact_id: str = Field(min_length=1)
    execution_ref: str = Field(min_length=1)
    entry_id: str | None = Field(default=None, min_length=1)
    tool_run_id: str | None = Field(default=None, min_length=1)
    status: FactAvailability
    value: _AuditValue = None

    @model_validator(mode="after")
    def validate_payload(self) -> Self:
        if self.fact_ref.source == "tool":
            if self.entry_id is None or self.tool_run_id is None:
                raise ValueError("tool fact requires its physical entry and final run")
        elif self.entry_id is not None or self.tool_run_id is not None:
            raise ValueError("observation cannot carry tool execution identity")
        if self.status != "KNOWN" and self.value is not None:
            raise ValueError("only a KNOWN fact carries a value")
        return self


class FinalToolOutcome(StrictModel):
    """Final N05 step projection for a producer that may have emitted no fact."""

    image_execution_id: str
    n05_execution_id: str
    entry_id: str = Field(min_length=1)
    tool_run_id: str = Field(min_length=1)
    tool_ref: AssetVersionRef
    step_key: str | None = None
    target_instance_id: str | None
    status: Literal[
        "succeeded",
        "succeeded_no_fact",
        "skipped_precondition_unmet",
        "failed",
        "plan_error",
    ]
    precondition_result: (
        Literal["satisfied", "not_satisfied", "unknown", "invalid"] | None
    ) = None
    not_applicable_proof_ref: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_proof(self) -> Self:
        if self.not_applicable_proof_ref is not None and (
            self.status != "skipped_precondition_unmet"
            or self.precondition_result != "not_satisfied"
        ):
            raise ValueError(
                "inapplicability proof requires a deterministically unmet precondition"
            )
        return self


class FinalFactSnapshot(StrictModel):
    image_execution_id: str
    target_instance_id: str
    n04_final_attempt_id: str | None
    n05_execution_id: str | None
    facts: list[FinalFactRecord]
    tool_bindings: list[RuleToolEntryBinding] = Field(default_factory=list)
    tool_outcomes: list[FinalToolOutcome] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_final_sources(self) -> Self:
        require_unique((r.fact_id for r in self.facts), "fact ID")
        require_unique(
            ((b.rule_ref, b.step_key) for b in self.tool_bindings), "rule tool step"
        )
        entries: dict[str, RuleToolEntryBinding] = {}
        for binding in self.tool_bindings:
            if binding.target_instance_id not in (None, self.target_instance_id):
                raise ValueError("tool binding belongs to another target")
            other = entries.setdefault(binding.entry_id, binding)
            if (
                binding.tool_ref,
                binding.target_instance_id,
                binding.template_step_id,
            ) != (other.tool_ref, other.target_instance_id, other.template_step_id):
                raise ValueError("conflicting plan locks for a shared entry")

        require_unique((o.entry_id for o in self.tool_outcomes), "final tool outcome")
        final_runs = {o.entry_id: o.tool_run_id for o in self.tool_outcomes}
        outcomes = {o.entry_id: o for o in self.tool_outcomes}
        for outcome in self.tool_outcomes:
            if (
                outcome.image_execution_id != self.image_execution_id
                or outcome.n05_execution_id != self.n05_execution_id
                or outcome.target_instance_id not in (None, self.target_instance_id)
            ):
                raise ValueError("tool outcome does not belong to the final snapshot")
            lock = entries.get(outcome.entry_id)
            if lock is None or (outcome.tool_ref, outcome.target_instance_id) != (
                lock.tool_ref,
                lock.target_instance_id,
            ):
                raise ValueError("final tool outcome disagrees with its planned entry")
        require_unique(
            (
                (r.entry_id, r.fact_ref.fact_key)
                for r in self.facts
                if r.entry_id is not None
            ),
            "entry fact",
        )
        require_unique(
            (
                (r.fact_ref.scope, r.fact_ref.question_ref, r.fact_ref.field_key)
                for r in self.facts
                if r.fact_ref.source == "observation"
            ),
            "observation identity",
        )
        for row in self.facts:
            ref = row.fact_ref
            if ref.image_execution_id != self.image_execution_id or (
                ref.scope == "TARGET"
                and ref.target_instance_id != self.target_instance_id
            ):
                raise ValueError("snapshot image or target identity mismatch")
            if row.entry_id is not None:
                lock = entries.get(row.entry_id)
                if lock is None or (ref.tool_ref, ref.target_instance_id) != (
                    lock.tool_ref,
                    lock.target_instance_id,
                ):
                    raise ValueError("tool fact disagrees with its planned entry")
                assert row.tool_run_id is not None
                if (
                    final_runs.setdefault(row.entry_id, row.tool_run_id)
                    != row.tool_run_id
                ):
                    raise ValueError(
                        "tool fact does not belong to the final run of its entry"
                    )
                outcome_row = outcomes.get(row.entry_id)
                if outcome_row is not None and outcome_row.status != "succeeded":
                    raise ValueError(
                        "an entry without output facts cannot supply a fact record"
                    )
            final = (
                self.n04_final_attempt_id
                if ref.source == "observation"
                else self.n05_execution_id
            )
            if row.execution_ref != final:
                raise ValueError("fact does not belong to the final N04/N05 execution")
        return self


class RuleTraceFact(StrictModel):
    fact_ref: ResolvedFactRef
    record: FinalFactRecord | None
    tool_binding: RuleToolEntryBinding | None = None
    tool_outcome: FinalToolOutcome | None = None
    evidence: EvidenceDependencyRef

    @model_validator(mode="after")
    def validate_reference(self) -> Self:
        if self.record is None:
            if self.tool_outcome is None and self.evidence.fact_status != "MISSING":
                raise ValueError("a fact absent from the snapshot must be MISSING")
        ref, binding, outcome = self.fact_ref, self.tool_binding, self.tool_outcome
        if ref.source == "tool":
            if binding is None or (
                binding.tool_ref,
                binding.target_instance_id,
                binding.step_key,
            ) != (ref.tool_ref, ref.target_instance_id, ref.step_key):
                raise ValueError("trace lacks the rule's locked tool step")
            if outcome is not None and (
                outcome.image_execution_id,
                outcome.entry_id,
                outcome.tool_ref,
                outcome.target_instance_id,
            ) != (
                ref.image_execution_id,
                binding.entry_id,
                ref.tool_ref,
                ref.target_instance_id,
            ):
                raise ValueError("final tool outcome disagrees with the bound entry")
            if self.record is not None:
                # A shared producer can have a different local name in each rule.
                physical_ref = self.record.fact_ref.model_copy(
                    update={"step_key": ref.step_key}
                )
                if (
                    self.record.entry_id != binding.entry_id
                    or physical_ref != ref
                    or (
                        outcome is not None
                        and (
                            outcome.status != "succeeded"
                            or self.record.tool_run_id != outcome.tool_run_id
                        )
                    )
                ):
                    raise ValueError(
                        "tool fact disagrees with its bound entry or final run"
                    )
        elif (
            binding is not None
            or outcome is not None
            or (self.record is not None and self.record.fact_ref != ref)
        ):
            raise ValueError("trace fact and observation identity disagree")
        if (self.evidence.source, self.evidence.producer_ref) != (
            ref.source,
            ref.question_ref or ref.tool_ref,
        ):
            raise ValueError("trace fact and evidence producer disagree")
        return self


class ASTNodeTrace(StrictModel):
    node_id: str
    source_ast_path: str
    operator: UnaryOperator | BinaryOperator | None
    input_node_ids: list[str]
    input_fact_refs: list[ResolvedFactRef]
    state: FactAvailability | Literal["FAILED"]
    value: _AuditValue
    truth: TruthValueModel | None
    error_code: str | None

    @model_validator(mode="after")
    def validate_outcome(self) -> Self:
        if (self.state == "FAILED") != (self.error_code is not None):
            raise ValueError("only failed nodes carry an error")
        if self.state != "KNOWN" and self.value is not None:
            raise ValueError("only known nodes carry a value")
        if self.state == "KNOWN":
            if self.value is None:
                raise ValueError("KNOWN requires a non-null value")
            if isinstance(self.value, bool):
                if self.truth is None or self.truth.value != (
                    "true" if self.value else "false"
                ):
                    raise ValueError("Boolean node value and truth disagree")
            elif self.truth is not None:
                raise ValueError("a known non-Boolean has no truth result")
        elif self.truth is not None and (
            self.state == "FAILED" or self.truth.value != "unknown"
        ):
            raise ValueError("unavailable node value disagrees with truth")
        return self


class RuleTrace(StrictModel):
    ast_schema_version: Literal["1.0"]
    operator_registry_version: RegistryVersion
    evaluation: RuleTargetEvaluation
    facts: list[RuleTraceFact]
    nodes: list[ASTNodeTrace]

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        keys = [(f.evidence.source, f.evidence.dependency_id) for f in self.facts]
        if keys != sorted(set(keys)):
            raise ValueError(
                "trace facts must have unique sorted dependency identities"
            )
        require_unique((n.source_ast_path for n in self.nodes), "node trace path")
        seen: set[str] = set()
        for node in self.nodes:
            if node.node_id in seen or not seen.issuperset(node.input_node_ids):
                raise ValueError("node traces must be unique and follow their operands")
            seen.add(node.node_id)
        return self


class RuleEvaluationResult(StrictModel):
    trace: RuleTrace
    judgment: RuleJudgment
    evidence: CategoryEvidenceCompleteness

    @model_validator(mode="after")
    def validate_identity(self) -> Self:
        evaluation = self.trace.evaluation
        identity = (
            evaluation.rule_ref,
            evaluation.category_id,
            evaluation.target_instance_id,
        )
        for record in (self.judgment, self.evidence):
            if (
                record.rule_ref,
                record.category_id,
                record.target_instance_id,
            ) != identity:
                raise ValueError("rule evaluation identity mismatch")
        if self.evidence.image_execution_id != self.judgment.image_execution_id:
            raise ValueError("rule evidence and judgment image mismatch")
        for fact in self.trace.facts:
            if (
                fact.tool_binding is not None
                and fact.tool_binding.rule_ref != evaluation.rule_ref
            ):
                raise ValueError("tool step is bound to another rule revision")
            ref = fact.fact_ref
            if ref.image_execution_id != self.evidence.image_execution_id or (
                ref.scope == "TARGET"
                and ref.target_instance_id != evaluation.target_instance_id
            ):
                raise ValueError("trace fact belongs to another image or target")
            final = (
                self.evidence.n04_final_attempt_id
                if ref.source == "observation"
                else self.evidence.n05_execution_id
            )
            if (fact.record is not None and fact.record.execution_ref != final) or (
                fact.tool_outcome is not None
                and fact.tool_outcome.n05_execution_id != final
            ):
                raise ValueError("trace fact differs from the final evidence source")
        if self.evidence.status == "UNAVAILABLE":
            if (
                self.trace.nodes
                or self.judgment.error_code != "REQUIRED_FACT_UNAVAILABLE"
            ):
                raise ValueError("required failure precedes all logical evaluation")
        else:
            if not self.trace.nodes:
                raise ValueError("logical evaluation requires node traces")
            terminal = self.trace.nodes[-1]
            if self.judgment.status == "FAILED":
                if (
                    terminal.state != "FAILED"
                    or terminal.error_code != self.judgment.error_code
                ):
                    raise ValueError("judgment and failing node disagree")
            elif (
                terminal.truth is None
                or self.judgment.status != TRUTH_JUDGMENTS[terminal.truth.value]
            ):
                raise ValueError("judgment and root truth disagree")
        return self


class TargetASTExecution(StrictModel):
    """The A4 summary and the rule results addressed by its trace references."""

    summary: TargetASTSummary
    rule_results: list[RuleEvaluationResult]

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        statuses = self.summary.category_statuses
        if [r.judgment.category_id for r in self.rule_results] != sorted(statuses):
            raise ValueError("AST archive categories differ from the summary")
        if [
            r.judgment.rule_trace_ref for r in self.rule_results
        ] != self.summary.rule_judgment_refs:
            raise ValueError("AST archive trace references differ from the summary")
        for result in self.rule_results:
            judgment = result.judgment
            if (
                judgment.image_execution_id,
                judgment.target_instance_id,
                judgment.status,
            ) != (
                self.summary.image_execution_id,
                self.summary.target_instance_id,
                statuses[judgment.category_id],
            ):
                raise ValueError(
                    "archived rule judgment disagrees with the target summary"
                )
        return self

    def resolve(self, rule_trace_ref: str) -> RuleEvaluationResult:
        for result in self.rule_results:
            if result.judgment.rule_trace_ref == rule_trace_ref:
                return result
        raise KeyError(rule_trace_ref)
