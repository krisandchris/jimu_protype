"""Declarative graph variants, compiled through the real publication gate."""

from tests.ast_samples import binary, definition, literal, observation, tool_fact
from tests.bundle_samples import release_sample, select_rules
from tests.control_plane.samples import asset, revise


def paired_release(*, split=False, reverse_edge=False, condition=None, predicate=None):
    release = release_sample(variant="aliased", tool_scope="TARGET")
    rules = {}
    for category, name in (("blocked", "detect"), ("parking", "scan")):
        old = asset(release, "rule-" + category)
        target = old.tool_plan_steps[0].model_dump()
        parent = "prime-" + category
        global_step = dict(
            step_key=parent,
            tool_ref=target["tool_ref"],
            tool_scope="GLOBAL",
            input_binding={},
            depends_on_step_keys=[],
        )
        target["input_binding"] = {"source": category if split else "same"}
        target["precondition_expression"] = condition
        if reverse_edge:
            global_step["depends_on_step_keys"] = [name]
        else:
            target["depends_on_step_keys"] = [parent]
        if predicate is not None:
            global_step["precondition_expression"] = predicate
        rules[old.rule_id] = revise(old, tool_plan_steps=[target, global_step])
    return select_rules(release, rules)


def no_observations(mode):
    release = release_sample(variant="aliased")
    rules = {}
    for category in ("blocked", "parking"):
        old = asset(release, "rule-" + category)
        step = old.tool_plan_steps[0]
        expr = (
            literal(True)
            if mode == "constant"
            else tool_fact(step=step.step_key, producer=step.tool_ref)
        )
        rules[old.rule_id] = revise(
            old,
            ast_definition=definition(expr),
            question_dependencies=[],
            tool_plan_steps=[] if mode == "constant" else [step],
        )
    return select_rules(release, rules)


def optional_rule():
    release = release_sample(variant="aliased")
    old = asset(release, "rule-blocked")
    step = old.tool_plan_steps[0]
    q = old.question_dependencies[0].question_ref
    expr = binary(
        "and",
        observation("visible", producer=q),
        tool_fact(step=step.step_key, producer=step.tool_ref, required=False),
    )
    return select_rules(
        release, {old.rule_id: revise(old, ast_definition=definition(expr))}
    )


def data_edge(release, category="blocked", use="argument"):
    old = asset(release, "rule-" + category)
    return dict(
        rule_ref=old.asset_ref,
        step_key="detect" if category == "blocked" else "scan",
        predecessor_step="prime-" + category,
        reads=[
            dict(
                fact_key="flag",
                consumer_input_path="/source",
                use=use,
                value_type={"kind": "boolean"},
            )
        ],
    )
