"""Build WP-A1 examples with stable node identities and source paths."""

from copy import deepcopy

from jimu.compiler.rule_ast import compile_rule_ast
from jimu.contracts import (
    CompiledRuleAST,
    FactFieldSchema,
    FinalFactRecord,
    FinalFactSnapshot,
    ProducerSchema,
    ResolvedFactRef,
    RuleASTDefinition,
    RuleCompileContext,
    RuleToolEntryBinding,
)
from tests.samples import sample_context, sample_ref

BOOL = {"kind": "boolean"}
INT = {"kind": "integer"}
NUM = {"kind": "number"}
STR = {"kind": "string"}
QUESTION = sample_ref("question")
TOOL = sample_ref("tool")
EVALUATION = sample_context().active_evaluations[0]
IMAGE = "fixture-image"
TARGET = EVALUATION.target_instance_id


def literal(value, kind=BOOL):
    return {"node_type": "literal", "value": value, "value_type": kind}


def observation(key="flag", required=True, producer=QUESTION):
    return {
        "node_type": "fact_ref",
        "declaration": {
            "required": required,
            "fact_ref": {
                "source": "observation",
                "question_ref": producer.model_dump(),
                "field_key": key,
            },
        },
    }


def tool_fact(key="flag", scope="GLOBAL", step="step", required=True, producer=TOOL):
    return {
        "node_type": "fact_ref",
        "declaration": {
            "required": required,
            "fact_ref": {
                "source": "tool",
                "binding": {"scope": scope},
                "tool_ref": producer.model_dump(),
                "fact_key": key,
                "step_key": step,
            },
        },
    }


def unary(op, child):
    return {"node_type": "unary", "operator": op, "operand": child}


def binary(op, left, right):
    return {"node_type": "binary", "operator": op, "left": left, "right": right}


def array(items, element_type=STR):
    return {"node_type": "array_literal", "element_type": element_type, "items": items}


def definition(expr) -> dict:
    def identify(node, path):
        node.update(node_id=path, source_path=path)
        if "declaration" in node:
            node["declaration"]["source_ast_path"] = path
        for key in ("left", "right", "operand"):
            if key in node:
                identify(node[key], f"{path}.{key}")
        for i, item in enumerate(node.get("items", [])):
            identify(item, f"{path}.items[{i}]")

    root = deepcopy(expr)
    identify(root, "$.root")
    return {"schema_version": "1.0", "root": root}


def field(key, kind=BOOL, nullable=False) -> FactFieldSchema:
    return FactFieldSchema.model_validate(
        dict(field_key=key, value_type=kind, nullable=nullable)
    )


def producer(ref, fields) -> ProducerSchema:
    return ProducerSchema(producer_ref=ref, fields=fields)


def context(fields=(), *, evaluation=EVALUATION, tools=(), steps=(), scope="OBJECT"):
    return RuleCompileContext(
        rule_ref=evaluation.rule_ref,
        target_scope=scope,
        questions=[producer(QUESTION, list(fields))],
        tools=list(tools),
        tool_plan_steps=list(steps),
    )


def compiled(expr, fields=(), *, evaluation=EVALUATION, **kwargs) -> CompiledRuleAST:
    ast = RuleASTDefinition.model_validate(definition(expr))
    result = compile_rule_ast(ast, context(fields, evaluation=evaluation, **kwargs))
    assert result.compiled is not None, result.errors
    return result.compiled


def fact(
    key="flag",
    status="KNOWN",
    value=None,
    *,
    target=TARGET,
    image=IMAGE,
    question=QUESTION,
):
    return FinalFactRecord(
        fact_id=f"field/{key}",
        execution_ref="attempt-2",
        status=status,
        value=value,
        fact_ref=ResolvedFactRef(
            source="observation",
            image_execution_id=image,
            target_instance_id=target,
            question_ref=question,
            field_key=key,
            scope="TARGET",
        ),
    )


def tool_binding(
    evaluation=EVALUATION,
    *,
    step="step",
    entry="entry",
    template="template",
    tool=TOOL,
    target=None,
):
    return RuleToolEntryBinding(
        rule_ref=evaluation.rule_ref,
        step_key=step,
        template_step_id=template,
        entry_id=entry,
        tool_ref=tool,
        target_instance_id=target,
    )


def tool_record(
    status="KNOWN",
    value=True,
    *,
    key="flag",
    scope="GLOBAL",
    step="step",
    entry="entry",
    run="run",
    tool=TOOL,
    image=IMAGE,
    target=TARGET,
):
    return FinalFactRecord(
        fact_id=f"tool/{entry}/{run}/{key}",
        entry_id=entry,
        tool_run_id=run,
        execution_ref="execution-1",
        status=status,
        value=value,
        fact_ref=ResolvedFactRef(
            source="tool",
            image_execution_id=image,
            target_instance_id=target if scope == "TARGET" else None,
            scope=scope,
            step_key=step,
            tool_ref=tool,
            fact_key=key,
        ),
    )


def snapshot(
    *facts,
    target=TARGET,
    image=IMAGE,
    n04="attempt-2",
    n05="execution-1",
    bindings=(),
    outcomes=(),
):
    return FinalFactSnapshot(
        image_execution_id=image,
        target_instance_id=target,
        n04_final_attempt_id=n04,
        n05_execution_id=n05,
        facts=list(facts),
        tool_bindings=list(bindings),
        tool_outcomes=list(outcomes),
    )


def round_trip(model):
    assert type(model).model_validate_json(model.model_dump_json()) == model
