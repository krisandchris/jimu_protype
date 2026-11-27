"""Lock and merge D05 templates after the release integrity gate."""

from collections import defaultdict

from jimu.contracts import (
    AssetVersionRef,
    BundleCompileIssue,
    CompiledN05Plan,
    CompiledRuleAST,
    CompiledRuleToolDependency,
    CompiledToolBinding,
    CompiledToolPlanStep,
    RuleStepSource,
    ToolScope,
)
from jimu.contracts._bundle_values import PROTOCOL
from jimu.contracts._canonical import digest
from jimu.control_plane import (
    RuleDefinition,
    ToolCapabilityDefinition,
    ToolPlanStepDefinition,
)


def _cycle_members(edges: dict[str, set[str]]) -> list[list[str]]:
    """Iterative strongly connected components, including self-dependencies."""
    reverse: dict[str, set[str]] = {k: set() for k in edges}
    for node, parents in edges.items():
        for parent in parents:
            reverse[parent].add(node)
    seen: set[str] = set()
    order: list[str] = []
    for start in edges:
        stack = [(start, False)]
        while stack:
            node, finished = stack.pop()
            if finished:
                order.append(node)
            elif node not in seen:
                seen.add(node)
                stack.append((node, True))
                stack.extend((p, False) for p in edges[node])
    seen.clear()
    cycles = []
    for start in reversed(order):
        if start in seen:
            continue
        component = []
        pending = [start]
        seen.add(start)
        while pending:
            node = pending.pop()
            component.append(node)
            for child in reverse[node] - seen:
                seen.add(child)
                pending.append(child)
        if len(component) > 1 or start in edges[start]:
            cycles.append(sorted(component))
    return sorted(cycles)


def _orphan_steps(rule: RuleDefinition, ast: CompiledRuleAST) -> list[str]:
    # A step in a declared chain can produce N06 evidence or supply an A1 prerequisite.
    neighbors = {s.step_key: set(s.depends_on_step_keys) for s in rule.tool_plan_steps}
    for step in rule.tool_plan_steps:
        for parent in step.depends_on_step_keys:
            neighbors[parent].add(step.step_key)
    pending = [
        b.dependency.step_key
        for b in ast.bindings
        if isinstance(b.dependency, CompiledRuleToolDependency)
    ]
    used = set(pending)
    while pending:
        for neighbor in neighbors[pending.pop()] - used:
            used.add(neighbor)
            pending.append(neighbor)
    return sorted(neighbors.keys() - used)


def _plan_tools(
    rules: list[RuleDefinition],
    compiled: dict[AssetVersionRef, CompiledRuleAST],
    tools: dict[AssetVersionRef, ToolCapabilityDefinition],
) -> tuple[
    CompiledN05Plan | None,
    dict[AssetVersionRef, list[CompiledToolBinding]],
    list[BundleCompileIssue],
]:
    groups: dict[
        tuple[str, ToolScope, str, str],
        list[tuple[AssetVersionRef, ToolPlanStepDefinition]],
    ] = defaultdict(list)
    local: dict[AssetVersionRef, dict[str, str]] = defaultdict(dict)
    issues: list[BundleCompileIssue] = []
    for rule in rules:
        ref = rule.asset_ref
        if ref in compiled:
            for key in _orphan_steps(rule, compiled[ref]):
                issues.append(
                    BundleCompileIssue(
                        stage="planning",
                        code="orphan_tool_step",
                        asset_type="rule",
                        asset_id=rule.rule_id,
                        version=rule.version,
                        path=f"tool_plan_steps[{key}]",
                        detail="tool chain has no rule fact consumer",
                    )
                )
        for step in rule.tool_plan_steps:
            params, pre = (
                digest(step.input_binding),
                digest(step.precondition_expression),
            )
            key_tuple = (step.tool_ref.asset_id, step.tool_scope, params, pre)
            groups[key_tuple].append((ref, step))
            local[ref][step.step_key] = CompiledToolPlanStep.identity(
                step.tool_ref, step.tool_scope, params, pre
            )

    steps = []
    edges: dict[str, set[str]] = {}
    bindings: dict[AssetVersionRef, list[CompiledToolBinding]] = defaultdict(list)
    for (_, scope, params, pre), rows in groups.items():
        rows.sort(key=lambda row: (row[0].asset_id, row[1].step_key))
        ref, first = rows[0]
        template = local[ref][first.step_key]
        parents = edges[template] = set()
        for rule_ref, step in rows:
            parents.update(local[rule_ref][p] for p in step.depends_on_step_keys)
            bindings[rule_ref].append(
                CompiledToolBinding(
                    step_key=step.step_key,
                    template_step_id=template,
                    depends_on_step_keys=sorted(step.depends_on_step_keys),
                )
            )
        steps.append(
            CompiledToolPlanStep(
                template_step_id=template,
                tool_ref=first.tool_ref,
                tool_scope=scope,
                input_binding=first.input_binding,
                param_digest=params,
                precondition_expression=first.precondition_expression,
                precondition_digest=pre,
                dependency_template_step_ids=sorted(parents),
                expected_output_fact_keys=sorted(
                    f.fact_key for f in tools[first.tool_ref].output_schema
                ),
                sources=[
                    RuleStepSource(rule_ref=r, step_key=s.step_key) for r, s in rows
                ],
            )
        )
    for component in _cycle_members(edges):
        issues.append(
            BundleCompileIssue(
                stage="planning",
                code="TOOL_PLAN_CYCLE",
                asset_type=None,
                asset_id=None,
                version=None,
                path="n05_plan.steps",
                detail=", ".join(component),
            )
        )
    if issues:
        return None, bindings, issues
    steps.sort(key=lambda s: s.template_step_id)
    plan = CompiledN05Plan(
        compiler_version=PROTOCOL,
        steps=steps,
        compiled_tool_plan_digest=digest([PROTOCOL, steps]),
    )
    return plan, bindings, []
