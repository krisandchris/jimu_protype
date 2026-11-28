"""Execute independent N05 entries concurrently after their physical predecessors."""

import asyncio
from collections import defaultdict
from typing import Literal, cast

from pydantic import JsonValue

from jimu.contracts import (
    ExecutionIssue,
    FactAvailability,
    FinalFactRecord,
    FinalToolOutcome,
    GraphImagePlan,
    N05ExecutionSummary,
    ResolvedFactRef,
    ScoringToolExecution,
    ToolCapabilityProjection,
    ToolEntryRecord,
    ToolExecutionEnvelope,
    ToolInput,
    ToolOutputValue,
    ToolPlanEntry,
    ToolReply,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.wp_a1_types import matches_canonical_value

from .conditions import ConditionEvaluator, data_inputs
from .dispatch import CallFailure, Dispatch


def _output_facts(
    reply: ToolReply,
    cap: ToolCapabilityProjection,
    e: ToolPlanEntry,
    image: str,
    execution: str,
    run: str,
    step_key: str,
) -> list[FinalFactRecord]:
    by_key: dict[str, list[ToolOutputValue]] = defaultdict(list)
    for output in reply.outputs:
        by_key[output.fact_key].append(output)
    if by_key.keys() - {f.field_key for f in cap.output_fields}:
        raise CallFailure("UNKNOWN_TOOL_OUTPUT")
    rows = []
    for field in cap.output_fields:
        values = by_key[field.field_key]
        v = values[0] if values else None
        status: FactAvailability
        if v is None:
            status = "MISSING"
        elif len(values) != 1:
            status = "ERROR"
        elif v.status == "unknown":
            status = "UNKNOWN" if v.value is None else "ERROR"
        elif v.value is None:
            status = "NULL" if field.nullable else "ERROR"
        else:
            status = (
                "KNOWN"
                if matches_canonical_value(field.value_type, v.value)
                else "ERROR"
            )
        ref = ResolvedFactRef(
            source="tool",
            scope=e.tool_scope,
            image_execution_id=image,
            target_instance_id=e.target_instance_id,
            tool_ref=e.tool_ref,
            step_key=step_key,
            fact_key=field.field_key,
        )
        rows.append(
            FinalFactRecord(
                fact_ref=ref,
                fact_id="tool-fact:" + digest([run, field.field_key]),
                execution_ref=execution,
                entry_id=e.entry_id,
                tool_run_id=run,
                status=status,
                value=v.value if v and status == "KNOWN" else None,
            )
        )
    return rows


def _arguments(
    entry: ToolPlanEntry, plan: GraphImagePlan, done: dict[str, ToolEntryRecord]
) -> dict[str, JsonValue]:
    args = entry.model_dump()["input_binding"]
    for path, read in data_inputs(plan, entry, done, "argument").items():
        if not read.available:
            raise CallFailure("PREDECESSOR_UNAVAILABLE")
        parts = path.removeprefix("/").split("/")
        target = args
        for key in parts[:-1]:
            target = target.get(key) if isinstance(target, dict) else None
        if not isinstance(target, dict) or not parts[-1]:
            raise CallFailure("INVALID_INPUT_PATH")
        target[parts[-1]] = read.value
    return cast(dict[str, JsonValue], args)


def verify_tool_execution(
    d: Dispatch, plan: GraphImagePlan, execution: ToolExecutionEnvelope
) -> None:
    """Replay the gate against the immutable physical plan without invoking a tool."""
    if d.bound.requires_score_tool_proof != isinstance(execution, ScoringToolExecution):
        raise ValueError("INVALID_TOOL_EXECUTION")
    if isinstance(execution, ScoringToolExecution):
        run: ToolExecutionEnvelope = revalidate(ScoringToolExecution, execution)
        if execution.issued_bundle.bundle_hash != d.bundle.bundle_hash:
            raise ValueError("INVALID_TOOL_EXECUTION")
    else:
        run = revalidate(ToolExecutionEnvelope, execution)
    physical = plan.base.tool_plan
    if (
        physical.compiled_tool_plan_digest
        != d.bundle.n05_plan.compiled_tool_plan_digest
    ):
        raise ValueError("INVALID_TOOL_EXECUTION")
    image = d.image.image_execution_id
    if (
        run.summary.image_execution_id,
        run.summary.execution_id,
        run.summary.compiled_tool_plan_digest,
        run.summary.runtime_tool_plan_hash,
    ) != (
        image,
        "n05:" + digest([image, plan.plan_digest, physical.runtime_tool_plan_hash]),
        physical.compiled_tool_plan_digest,
        physical.runtime_tool_plan_hash,
    ):
        raise ValueError("INVALID_TOOL_EXECUTION")
    entries = {row.outcome.entry_id: row for row in run.entries}
    if set(entries) != {e.entry_id for e in physical.entries}:
        raise ValueError("INVALID_TOOL_EXECUTION")
    examiner = cast(
        ConditionEvaluator, d.registry.slots["condition", "condition"].adapter
    )
    for entry in physical.entries:
        row = entries[entry.entry_id]
        if (
            row.outcome.tool_ref,
            row.outcome.target_instance_id,
            row.outcome.tool_run_id,
        ) != (
            entry.tool_ref,
            entry.target_instance_id,
            "tool-run:" + digest(["M3.1/tool-run/1", image, entry.entry_id, 1]),
        ):
            raise ValueError("INVALID_TOOL_EXECUTION")
        examiner.verify(
            row.proof, plan, entry, {k: entries[k] for k in entry.dependency_entry_ids}
        )


async def execute_tools(d: Dispatch, plan: GraphImagePlan) -> ToolExecutionEnvelope:
    image = d.image.image_execution_id
    physical = plan.base.tool_plan
    execution = "n05:" + digest(
        [image, plan.plan_digest, physical.runtime_tool_plan_hash]
    )
    templates = {t.template_step_id: t for t in d.bundle.n05_plan.steps}
    caps = {t.tool_ref: t for t in d.manifest.tool_capabilities}
    evaluator = cast(
        ConditionEvaluator, d.registry.slots["condition", "condition"].adapter
    )
    jobs: dict[str, asyncio.Task[ToolEntryRecord]] = {}

    async def execute(e: ToolPlanEntry) -> ToolEntryRecord:
        done = {parent: await jobs[parent] for parent in e.dependency_entry_ids}
        proof = evaluator.evaluate(plan, e, done)
        run = "tool-run:" + digest(["M3.1/tool-run/1", image, e.entry_id, 1])
        facts: list[FinalFactRecord] = []
        issues = []
        called = False
        status: Literal[
            "failed",
            "plan_error",
            "skipped_precondition_unmet",
            "succeeded",
            "succeeded_no_fact",
        ]
        if proof.result == "not_satisfied":
            status = "skipped_precondition_unmet"
        elif proof.result == "invalid":
            status = "plan_error"
        elif proof.result == "unknown":
            status = "failed"
        else:
            try:
                args = _arguments(e, plan, done)
                req = d.request(
                    ToolInput(
                        plan_digest=plan.plan_digest,
                        entry=e,
                        capability=caps[e.tool_ref],
                        arguments=args,
                        proof=proof,
                    ),
                    slot_id=e.tool_ref.asset_id,
                    entry_id=e.entry_id,
                    run=run,
                )
                called = True
                reply = await d.call(req, ToolReply)
                if reply.proof is not None:
                    try:
                        evaluator.verify(reply.proof, plan, e, done)
                    except ValueError as exc:
                        raise CallFailure("INVALID_PRECONDITION_PROOF") from exc
                if reply.status == "skipped_precondition_unmet":
                    raise CallFailure("INVALID_PRECONDITION_PROOF")
                status = reply.status
                if status == "succeeded":
                    active = {
                        ev.rule_ref
                        for ev in plan.base.active_evaluations
                        if e.target_instance_id in (None, ev.target_instance_id)
                    }
                    step = next(
                        s.step_key
                        for s in templates[e.template_step_id].sources
                        if s.rule_ref in active
                    )
                    facts = _output_facts(
                        reply, caps[e.tool_ref], e, image, execution, run, step
                    )
            except CallFailure as exc:
                status = (
                    "plan_error" if exc.reason == "INVALID_INPUT_PATH" else "failed"
                )
                issues.append(
                    ExecutionIssue(
                        stage="n05",
                        code=exc.reason,
                        entry_id=e.entry_id,
                        target_instance_id=e.target_instance_id,
                        source_ref=run,
                    )
                )
        if not issues and status in ("failed", "plan_error"):
            issues.append(
                ExecutionIssue(
                    stage="n05",
                    code="INVALID_CONDITION"
                    if status == "plan_error"
                    else "PRECONDITION_UNKNOWN",
                    entry_id=e.entry_id,
                    source_ref=run,
                )
            )
        outcome = FinalToolOutcome(
            image_execution_id=image,
            n05_execution_id=execution,
            entry_id=e.entry_id,
            tool_run_id=run,
            tool_ref=e.tool_ref,
            target_instance_id=e.target_instance_id,
            status=status,
            precondition_result=proof.result,
            not_applicable_proof_ref="precondition-proof:" + proof.proof_digest
            if status == "skipped_precondition_unmet"
            else None,
        )
        return ToolEntryRecord(
            outcome=outcome,
            provider_called=called,
            proof=proof,
            facts=facts,
            issues=issues,
        )

    async with asyncio.TaskGroup() as group:
        for entry in physical.entries:
            jobs[entry.entry_id] = group.create_task(execute(entry))
    entries = [jobs[k].result() for k in sorted(jobs)]
    n = sum(r.outcome.status in ("failed", "plan_error") for r in entries)
    summary = N05ExecutionSummary(
        image_execution_id=image,
        execution_id=execution,
        compiled_tool_plan_digest=physical.compiled_tool_plan_digest,
        runtime_tool_plan_hash=physical.runtime_tool_plan_hash,
        final_status="skipped"
        if not entries
        else "completed"
        if n == 0
        else "failed"
        if n == len(entries)
        else "partial_failed",
    )
    return ToolExecutionEnvelope(summary=summary, entries=entries)
