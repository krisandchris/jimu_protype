"""Versioned, deterministic N05 predicate interpreter and actual read-set proof."""

from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import JsonValue

from jimu.contracts import (
    AssetVersionRef,
    GraphImagePlan,
    PreconditionEvaluationProof,
    PreconditionInput,
    PredecessorRun,
    ToolEntryRecord,
    ToolPlanEntry,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.tool_execution import PreconditionResult


@dataclass(frozen=True)
class DataInput:
    value: JsonValue
    available: bool
    sources: list[PreconditionInput]


def data_inputs(
    plan: GraphImagePlan,
    entry: ToolPlanEntry,
    completed: Mapping[str, ToolEntryRecord],
    use: str,
) -> dict[str, DataInput]:
    groups: dict[str, list[DataInput]] = {}
    for edge in plan.edges:
        if edge.successor_entry_id != entry.entry_id or edge.kind != "data":
            continue
        record = completed[edge.predecessor_entry_id]
        for read in edge.reads:
            if read.use != use:
                continue
            fact = next(
                (r for r in record.facts if r.fact_ref.fact_key == read.fact_key), None
            )
            o = record.outcome
            source = PreconditionInput(
                input_path=read.consumer_input_path,
                source="predecessor",
                source_ref=fact.fact_id if fact else o.tool_run_id,
                content_digest=digest(fact or o),
                predecessor_run=PredecessorRun(
                    entry_id=o.entry_id,
                    tool_run_id=o.tool_run_id,
                    fact_key=read.fact_key,
                ),
            )
            groups.setdefault(read.consumer_input_path, []).append(
                DataInput(
                    fact.value if fact else None,
                    bool(fact and fact.status in ("KNOWN", "NULL")),
                    [source],
                )
            )
    return {
        path: DataInput(
            items[0].value if len(items) == 1 else [i.value for i in items],
            all(i.available for i in items),
            [s for i in items for s in i.sources],
        )
        for path, items in groups.items()
    }


class _Unknown(Exception):
    pass


class ConditionEvaluator:
    """The installation ID names this interpreter, not a provider assertion."""

    __slots__ = ()
    revision = AssetVersionRef(
        asset_id="condition", version="1", content_hash=digest(["condition", "1"])
    )

    def evaluate(
        self,
        plan: GraphImagePlan,
        entry: ToolPlanEntry,
        completed: Mapping[str, ToolEntryRecord],
    ) -> PreconditionEvaluationProof:
        inputs = data_inputs(plan, entry, completed, "condition")
        used: dict[tuple[str, ...], PreconditionInput] = {}

        def remember(item: PreconditionInput) -> None:
            used[item.key] = item

        def operand(expr: JsonValue, path: str) -> JsonValue:
            if not isinstance(expr, dict):
                remember(
                    PreconditionInput(
                        input_path=path,
                        source="literal",
                        source_ref=entry.precondition_digest,
                        content_digest=digest(expr),
                        predecessor_run=None,
                    )
                )
                return expr
            if len(expr) != 1:
                raise ValueError("one predicate operator expected")
            op, arg = next(iter(expr.items()))
            if op == "input" and isinstance(arg, str):
                if arg not in inputs:
                    raise ValueError("undeclared condition input")
                item = inputs[arg]
                for source in item.sources:
                    remember(source)
                if not item.available:
                    raise _Unknown()
                return item.value
            if op in ("literal", "enabled"):
                if isinstance(arg, (list, dict)):
                    raise ValueError("literal condition requires a scalar")
                return operand(arg, path + "/" + op)
            if op == "subject_type" and isinstance(arg, str):
                rows = [
                    r
                    for r in plan.grounding_catalog.rows
                    if entry.target_instance_id in (None, r.target_instance_id)
                ]
                for row in rows:
                    remember(
                        PreconditionInput(
                            input_path=path,
                            source="grounding",
                            source_ref=row.source_ref,
                            content_digest=digest(row),
                            predecessor_run=None,
                        )
                    )
                return any(r.subject_ref.asset_id == arg for r in rows)
            if op == "image_digest":
                remember(
                    PreconditionInput(
                        input_path=path,
                        source="image",
                        source_ref=plan.image_input_digest,
                        content_digest=plan.image_input_digest,
                        predecessor_run=None,
                    )
                )
                return plan.image_input_digest == arg
            if op == "eq" and isinstance(arg, list) and len(arg) == 2:
                return digest(operand(arg[0], path + "/0")) == digest(
                    operand(arg[1], path + "/1")
                )
            if op == "not":
                return not boolean(arg, path + "/not")
            if op in ("all", "any") and isinstance(arg, list) and arg:
                unknown = False
                for i, child in enumerate(arg):
                    try:
                        value = boolean(child, f"{path}/{i}")
                    except _Unknown:
                        unknown = True
                    else:
                        if value == (op == "any"):
                            return value
                if unknown:
                    raise _Unknown()
                return op == "all"
            raise ValueError("invalid precondition expression")

        def validate_syntax(expr: JsonValue, *, predicate: bool = True) -> None:
            if not isinstance(expr, dict):
                if predicate and not isinstance(expr, bool):
                    raise ValueError("predicate requires a boolean")
                return
            if len(expr) != 1:
                raise ValueError("one condition operator is required")
            op, arg = next(iter(expr.items()))
            if op == "input" and isinstance(arg, str) and arg in inputs:
                return
            if op in ("subject_type", "image_digest") and isinstance(arg, str):
                return
            if op in ("literal", "enabled") and not isinstance(arg, (list, dict)):
                validate_syntax(arg, predicate=predicate)
                return
            if op == "not":
                validate_syntax(arg)
                return
            if (
                op in ("all", "any", "eq")
                and isinstance(arg, list)
                and arg
                and (op != "eq" or len(arg) == 2)
            ):
                for child in arg:
                    validate_syntax(child, predicate=op != "eq")
                return
            raise ValueError("invalid precondition expression")

        def boolean(expr: JsonValue, path: str) -> bool:
            value = operand(expr, path)
            if not isinstance(value, bool):
                raise ValueError("condition must have boolean type")
            return value

        result: PreconditionResult
        try:
            expr = entry.precondition_expression
            if expr is not None:
                validate_syntax(expr)
            result = (
                "satisfied" if expr is None or boolean(expr, "$") else "not_satisfied"
            )
        except _Unknown:
            result = "unknown"
        except ValueError:
            result = "invalid"
        payload = dict(
            image_execution_id=plan.grounding_catalog.image_execution_id,
            image_plan_digest=plan.plan_digest,
            entry_id=entry.entry_id,
            precondition_digest=entry.precondition_digest,
            evaluator_version_ref=self.revision,
            inputs=[used[k] for k in sorted(used)],
            result=result,
        )
        return PreconditionEvaluationProof.model_validate(
            payload | {"proof_digest": digest(payload)}
        )

    def verify(
        self,
        proof: PreconditionEvaluationProof,
        plan: GraphImagePlan,
        entry: ToolPlanEntry,
        completed: Mapping[str, ToolEntryRecord],
    ) -> None:
        checked = revalidate(PreconditionEvaluationProof, proof)
        if self.evaluate(plan, entry, completed) != checked:
            raise ValueError("INVALID_PRECONDITION_PROOF")
