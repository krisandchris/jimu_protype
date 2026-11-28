"""Instantiate D05 Question tasks and physical tool entries for one evaluated image."""

from collections import defaultdict

from jimu.contracts import (
    AssetVersionRef,
    BundleImagePlan,
    CompiledBundle,
    CompiledRuleSpec,
    ExecutableToolPlan,
    ImageTargetCatalog,
    ObservationTask,
    RuleTargetEvaluation,
    RuleToolEntryBinding,
    RuntimeTargetReferenceCatalog,
    ToolPlanEntry,
)
from jimu.contracts.base import require_unique, revalidate
from jimu.contracts.canonical import digest

__all__ = ["plan_bundle_image"]


def _active_rules(
    bundle: CompiledBundle,
    catalog: ImageTargetCatalog,
    evaluations: list[RuleTargetEvaluation],
) -> dict[AssetVersionRef, CompiledRuleSpec]:
    rules = {r.rule_ref: r for r in bundle.rules}
    targets = {t.target_instance_id: t.target_kind for t in catalog.entries}
    require_unique(
        ((e.target_instance_id, e.category_id) for e in evaluations),
        "planner evaluation",
    )
    for e in evaluations:
        r = rules.get(e.rule_ref)
        if (
            r is None
            or e.category_id != r.category_id
            or targets.get(e.target_instance_id) != e.target_kind
            or r.compiled_ast.target_scope not in ("BOTH", e.target_kind)
            or e.applicable_subject_ref not in r.applicable_subject_refs
        ):
            raise ValueError(
                "planner evaluation outside locked category, target or subject scope"
            )
    return rules


def _observation_tasks(
    bundle: CompiledBundle,
    catalog: ImageTargetCatalog,
    evaluations: list[RuleTargetEvaluation],
    rules: dict[AssetVersionRef, CompiledRuleSpec],
) -> list[ObservationTask]:
    groups: dict[tuple[str, str], set[AssetVersionRef]] = defaultdict(set)
    for e in evaluations:
        for q in rules[e.rule_ref].question_bindings:
            if q.target_scope in ("BOTH", e.target_kind):
                groups[e.target_instance_id, q.question_ref.asset_id].add(e.rule_ref)
    targets = {t.target_instance_id: t for t in catalog.entries}
    questions = {
        q.question_ref.asset_id: q for q in bundle.n04_plan.question_catalog.entries
    }
    tasks = []
    for (target, question), sources in sorted(groups.items()):
        t, qentry = targets[target], questions[question]
        tasks.append(
            ObservationTask(
                task_id=ObservationTask.identity(
                    catalog.image_execution_id, target, question
                ),
                target_index=t.target_ref_index,
                target_kind=t.target_kind,
                target_instance_id=target,
                question_index=qentry.question_index,
                question_ref=qentry.question_ref,
                source_rule_refs=sorted(sources, key=lambda r: r.asset_id),
            )
        )
    return tasks


def _physical_plan(
    bundle: CompiledBundle,
    image: str,
    evaluations: list[RuleTargetEvaluation],
    rules: dict[AssetVersionRef, CompiledRuleSpec],
) -> ExecutableToolPlan:
    templates = {s.template_step_id: s for s in bundle.n05_plan.steps}
    edges: dict[tuple[str, str | None], set[str]] = defaultdict(set)
    for e in evaluations:
        local = {
            b.step_key: b.template_step_id for b in rules[e.rule_ref].tool_bindings
        }
        for binding in rules[e.rule_ref].tool_bindings:
            step = templates[binding.template_step_id]
            target = e.target_instance_id if step.tool_scope == "TARGET" else None
            parents = edges[step.template_step_id, target]
            for key in binding.depends_on_step_keys:
                parent = templates[local[key]]
                parent_target = (
                    e.target_instance_id if parent.tool_scope == "TARGET" else None
                )
                parents.add(
                    ToolPlanEntry.identity(
                        image, parent.template_step_id, parent_target
                    )
                )
    entries = []
    for (template, target), parents in edges.items():
        step = templates[template]
        entries.append(
            ToolPlanEntry(
                entry_id=ToolPlanEntry.identity(image, template, target),
                template_step_id=template,
                tool_ref=step.tool_ref,
                tool_scope=step.tool_scope,
                target_instance_id=target,
                input_binding=step.input_binding,
                input_binding_hash=step.param_digest,
                precondition_expression=step.precondition_expression,
                precondition_digest=step.precondition_digest,
                dependency_entry_ids=sorted(parents),
            )
        )
    entries.sort(key=lambda t: t.entry_id)
    compiled_digest = bundle.n05_plan.compiled_tool_plan_digest
    return ExecutableToolPlan(
        image_execution_id=image,
        compiled_tool_plan_digest=compiled_digest,
        entries=entries,
        runtime_tool_plan_hash=digest([compiled_digest, image, entries]),
    )


def plan_bundle_image(
    bundle: CompiledBundle,
    *,
    target_catalog: ImageTargetCatalog | RuntimeTargetReferenceCatalog,
    active_evaluations: list[RuleTargetEvaluation],
    planner_version: str = "M2.2/1",
) -> BundleImagePlan:
    """Use only actual N02/N03 evaluations. A GLOBAL step activates at most once."""
    bundle = revalidate(CompiledBundle, bundle)
    catalog = revalidate(ImageTargetCatalog, target_catalog)
    active_evaluations = [
        revalidate(RuleTargetEvaluation, e) for e in active_evaluations
    ]
    return _project_image_plan(bundle, catalog, active_evaluations, planner_version)


def _project_image_plan(
    bundle: CompiledBundle,
    catalog: ImageTargetCatalog,
    active_evaluations: list[RuleTargetEvaluation],
    planner_version: str,
) -> BundleImagePlan:
    """Derive both plans and their seals from verified inputs."""
    evaluations = sorted(
        active_evaluations, key=lambda e: (e.target_instance_id, e.category_id)
    )
    rules = _active_rules(bundle, catalog, evaluations)
    payload = dict(
        bundle_digest=bundle.bundle_hash,
        planner_version=planner_version,
        target_catalog=catalog,
        active_evaluations=evaluations,
        observation_tasks=_observation_tasks(bundle, catalog, evaluations, rules),
        tool_plan=_physical_plan(
            bundle, catalog.image_execution_id, evaluations, rules
        ),
    )
    return BundleImagePlan.model_validate(
        {**payload, "target_planning_snapshot_hash": digest(payload)}
    )


def _target_bindings(
    bundle: CompiledBundle,
    plan: BundleImagePlan,
    target: str,
    rules: list[CompiledRuleSpec],
) -> list[RuleToolEntryBinding]:
    entries = {
        (e.template_step_id, e.target_instance_id): e for e in plan.tool_plan.entries
    }
    templates = {s.template_step_id: s for s in bundle.n05_plan.steps}
    bindings = []
    for rule in rules:
        for local in rule.tool_bindings:
            template = templates[local.template_step_id]
            scope_target = target if template.tool_scope == "TARGET" else None
            entry = entries.get((local.template_step_id, scope_target))
            if entry is None or (
                entry.tool_ref,
                entry.input_binding_hash,
                entry.precondition_digest,
            ) != (
                template.tool_ref,
                template.param_digest,
                template.precondition_digest,
            ):
                raise ValueError("physical tool entry differs from bundle template")
            bindings.append(
                RuleToolEntryBinding(
                    rule_ref=rule.rule_ref,
                    step_key=local.step_key,
                    template_step_id=local.template_step_id,
                    entry_id=entry.entry_id,
                    tool_ref=entry.tool_ref,
                    target_instance_id=scope_target,
                )
            )
    return bindings
