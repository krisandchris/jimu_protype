"""N05 proof, terminal run and fact identities."""

from typing import Literal, Self, TypeAlias

from pydantic import model_validator

from .base import AssetVersionRef, require_unique
from .bundle import CompiledBundle
from .canonical import digest
from .graph_engineering import valid_digest
from .image_execution import ExecutionIssue
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier
from .wp_a1_trace import FinalFactRecord, FinalToolOutcome

PreconditionResult: TypeAlias = Literal[
    "satisfied", "not_satisfied", "unknown", "invalid"
]


class PredecessorRun(Record):
    entry_id: Identifier
    tool_run_id: Identifier
    fact_key: Identifier | None


class PreconditionInput(Record):
    input_path: Identifier
    source: Literal["literal", "image", "grounding", "predecessor"]
    source_ref: Identifier
    content_digest: Digest
    predecessor_run: PredecessorRun | None

    @model_validator(mode="after")
    def check_source(self) -> Self:
        if (self.source == "predecessor") != (self.predecessor_run is not None):
            raise ValueError("predecessor proof input must lock its actual run")
        return self

    @property
    def key(self) -> tuple[str, ...]:
        r = self.predecessor_run
        return (
            self.input_path,
            self.source,
            self.source_ref,
            r.entry_id if r else "",
            r.tool_run_id if r else "",
            (r.fact_key or "") if r else "",
        )


class PreconditionEvaluationProof(Record):
    image_execution_id: Identifier
    image_plan_digest: Digest
    entry_id: Identifier
    precondition_digest: Digest
    evaluator_version_ref: AssetVersionRef
    inputs: list[PreconditionInput]
    result: PreconditionResult
    proof_digest: Digest

    @model_validator(mode="after")
    def check_seal(self) -> Self:
        keys = [r.key for r in self.inputs]
        if keys != sorted(set(keys)) or not valid_digest(
            self.evaluator_version_ref.content_hash
        ):
            raise ValueError("invalid proof inputs or evaluator lock")
        if digest(self.model_dump(exclude={"proof_digest"})) != self.proof_digest:
            raise ValueError("precondition proof digest mismatch")
        return self


class ToolEntryRecord(Record):
    outcome: FinalToolOutcome
    proof: PreconditionEvaluationProof
    provider_called: bool
    facts: list[FinalFactRecord]
    issues: list[ExecutionIssue]

    @model_validator(mode="after")
    def check_output(self) -> Self:
        o = self.outcome
        if (self.proof.entry_id, self.proof.image_execution_id, self.proof.result) != (
            o.entry_id,
            o.image_execution_id,
            o.precondition_result,
        ):
            raise ValueError("terminal outcome differs from its proof")
        if o.status == "skipped_precondition_unmet" and (
            self.proof.result != "not_satisfied"
            or self.provider_called
            or o.not_applicable_proof_ref
            != "precondition-proof:" + self.proof.proof_digest
        ):
            raise ValueError("invalid skipped entry proof")
        if self.facts and o.status != "succeeded":
            raise ValueError("only successful tool execution emits facts")
        for f in self.facts:
            if (
                f.entry_id,
                f.tool_run_id,
                f.execution_ref,
                f.fact_ref.tool_ref,
                f.fact_ref.image_execution_id,
                f.fact_ref.target_instance_id,
            ) != (
                o.entry_id,
                o.tool_run_id,
                o.n05_execution_id,
                o.tool_ref,
                o.image_execution_id,
                o.target_instance_id,
            ):
                raise ValueError("tool fact identity mismatch")
        return self


class N05ExecutionSummary(Record):
    image_execution_id: Identifier
    execution_id: Identifier
    compiled_tool_plan_digest: Digest
    runtime_tool_plan_hash: Digest
    final_status: Literal["completed", "partial_failed", "failed", "skipped"]


class ToolExecutionEnvelope(Record):
    summary: N05ExecutionSummary
    entries: list[ToolEntryRecord]

    @model_validator(mode="after")
    def check_summary(self) -> Self:
        ids = [r.outcome.entry_id for r in self.entries]
        if ids != sorted(set(ids)):
            raise ValueError("entries must be in physical order")
        require_unique((r.outcome.tool_run_id for r in self.entries), "physical run")
        if any(
            (r.outcome.image_execution_id, r.outcome.n05_execution_id)
            != (self.summary.image_execution_id, self.summary.execution_id)
            for r in self.entries
        ):
            raise ValueError("foreign tool execution")
        failures = sum(
            r.outcome.status in ("failed", "plan_error") for r in self.entries
        )
        status = (
            "skipped"
            if not ids
            else "completed"
            if not failures
            else "failed"
            if failures == len(ids)
            else "partial_failed"
        )
        if status != self.summary.final_status:
            raise ValueError("incorrect N05 terminal status")
        return self


class ScoringToolExecution(ToolExecutionEnvelope):
    """Authenticate the scored bundle's rule-to-template assignments."""

    # M2.2 hashes the entire bundle JSON. Standalone readback needs that preimage
    # to authenticate template sources against the independently bound bundle.
    issued_bundle: CompiledBundle

    @model_validator(mode="after")
    def check_compiled_plan(self) -> Self:
        if (
            not self.issued_bundle.n05_plan.steps
            or self.issued_bundle.compiler_version != "M3.1/2"
            or self.issued_bundle.n05_plan.compiled_tool_plan_digest
            != self.summary.compiled_tool_plan_digest
        ):
            raise ValueError(
                "score tool assignments differ from the compiled plan lock"
            )
        return self
