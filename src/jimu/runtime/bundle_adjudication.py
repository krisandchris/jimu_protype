"""Project a sealed bundle and one image plan onto M1's target closure."""

from collections.abc import Callable

from pydantic import ValidationError

from jimu.contracts import (
    AssetVersionRef,
    BundleImagePlan,
    ComparatorPolicyLock,
    ComparisonProtocolFailure,
    CompiledBundle,
    CompiledRuleSpec,
    FinalFactRecord,
    FinalFactSnapshot,
    FinalToolOutcome,
    IndexedEvidence,
    N06RequestContext,
    RuleToolEntryBinding,
    RuntimeTargetReferenceCatalog,
    TargetASTExecution,
    TargetComparisonResult,
)
from jimu.contracts.base import require_unique, revalidate

from .bindings import policy_matches
from .bundle_planner import _project_image_plan, _target_bindings
from .target_adjudication import adjudicate_target

__all__ = ["adjudicate_bundle_target"]


def _target_snapshot(
    plan: BundleImagePlan,
    target: str,
    bindings: list[RuleToolEntryBinding],
    n04: str | None,
    n05: str | None,
    facts: list[FinalFactRecord],
    outcomes: list[FinalToolOutcome],
    global_issued: set[AssetVersionRef],
    global_local: set[AssetVersionRef],
) -> FinalFactSnapshot:
    """Select final image records by target and its bound physical entries."""
    image = plan.target_catalog.image_execution_id
    physical = {
        (e.entry_id, e.tool_ref, e.target_instance_id) for e in plan.tool_plan.entries
    }
    observations = {
        (t.target_instance_id, t.question_ref) for t in plan.observation_tasks
    }
    selected = {b.entry_id for b in bindings}
    require_unique((o.entry_id for o in outcomes), "final tool outcome")
    for o in outcomes:
        if (o.image_execution_id, o.n05_execution_id) != (image, n05) or (
            o.entry_id,
            o.tool_ref,
            o.target_instance_id,
        ) not in physical:
            raise ValueError(
                "final tool outcome differs from the image plan or execution"
            )
    local = []
    for row in facts:
        ref = row.fact_ref
        if ref.image_execution_id != image:
            raise ValueError("final fact belongs to another image")
        if ref.source == "observation":
            if ref.scope == "GLOBAL":
                if row.execution_ref != n04 or ref.question_ref not in global_issued:
                    raise ValueError(
                        "global observation exceeds the locked rule coverage"
                    )
                if ref.question_ref in global_local:
                    local.append(row)
                continue
            if (
                row.execution_ref != n04
                or (ref.target_instance_id, ref.question_ref) not in observations
            ):
                raise ValueError(
                    "observation differs from the planned task or final attempt"
                )
            if ref.target_instance_id == target:
                local.append(row)
        else:
            if (
                row.execution_ref != n05
                or (row.entry_id, ref.tool_ref, ref.target_instance_id) not in physical
            ):
                raise ValueError(
                    "tool fact differs from the physical entry or final execution"
                )
            if row.entry_id in selected:
                local.append(row)
    return FinalFactSnapshot(
        image_execution_id=image,
        target_instance_id=target,
        n04_final_attempt_id=n04,
        n05_execution_id=n05,
        facts=local,
        tool_outcomes=[o for o in outcomes if o.entry_id in selected],
        tool_bindings=bindings,
    )


def prepare_target_snapshot(
    bundle: CompiledBundle,
    plan: BundleImagePlan,
    target_instance_id: str,
    n04_final_attempt_id: str | None,
    n05_execution_id: str | None,
    facts: list[FinalFactRecord],
    tool_outcomes: list[FinalToolOutcome],
) -> tuple[list[CompiledRuleSpec], FinalFactSnapshot]:
    selected = {
        e.rule_ref
        for e in plan.active_evaluations
        if e.target_instance_id == target_instance_id
    }
    rules = [r for r in bundle.rules if r.rule_ref in selected]
    evaluated = {e.rule_ref for e in plan.active_evaluations}
    global_by_rule = {
        r.rule_ref: {
            b.question_ref for b in r.question_bindings if b.target_scope == "GLOBAL"
        }
        for r in bundle.rules
        if r.rule_ref in evaluated
    }
    bindings = _target_bindings(bundle, plan, target_instance_id, rules)
    snapshot = _target_snapshot(
        plan,
        target_instance_id,
        bindings,
        n04_final_attempt_id,
        n05_execution_id,
        facts,
        tool_outcomes,
        {q for refs in global_by_rule.values() for q in refs},
        {q for rule in rules for q in global_by_rule[rule.rule_ref]},
    )
    return rules, snapshot


def adjudicate_bundle_target(
    bundle: CompiledBundle,
    *,
    plan: BundleImagePlan,
    target_instance_id: str,
    n04_final_attempt_id: str | None,
    n05_execution_id: str | None,
    facts: list[FinalFactRecord],
    tool_outcomes: list[FinalToolOutcome],
    evidence_catalog: list[IndexedEvidence],
    raw_n06: str | bytes,
    archive_ast: Callable[[TargetASTExecution], None],
    policy_lock: ComparatorPolicyLock | None = None,
    output_truncated: bool = False,
) -> TargetComparisonResult | ComparisonProtocolFailure | None:
    """Archive and adjudicate the target using only verified, materialized inputs."""
    image = plan.target_catalog.image_execution_id
    try:
        bundle = revalidate(CompiledBundle, bundle)
    except ValidationError:
        return ComparisonProtocolFailure(
            image_execution_id=image,
            target_instance_id=target_instance_id,
            error_code="PROVENANCE_MISMATCH",
            error_message="compiled bundle failed its integrity checks",
            source_refs=[plan.bundle_digest, plan.target_planning_snapshot_hash],
        )
    if policy_lock is not None and not policy_matches(policy_lock, bundle.policy_lock):
        return ComparisonProtocolFailure(
            image_execution_id=image,
            target_instance_id=target_instance_id,
            error_code="PROVENANCE_MISMATCH",
            error_message="external policy lock differs from the compiled bundle",
            source_refs=[bundle.bundle_hash, plan.target_planning_snapshot_hash],
        )
    plan = revalidate(BundleImagePlan, plan)
    if (
        plan.bundle_digest != bundle.bundle_hash
        or plan.tool_plan.compiled_tool_plan_digest
        != bundle.n05_plan.compiled_tool_plan_digest
    ):
        return ComparisonProtocolFailure(
            image_execution_id=image,
            target_instance_id=target_instance_id,
            error_code="BUNDLE_DIGEST_MISMATCH",
            error_message="image plan refers to a different bundle",
            source_refs=[
                plan.bundle_digest,
                bundle.bundle_hash,
                plan.target_planning_snapshot_hash,
            ],
        )
    expected = _project_image_plan(
        bundle, plan.target_catalog, plan.active_evaluations, plan.planner_version
    )
    if plan != expected:
        return ComparisonProtocolFailure(
            image_execution_id=image,
            target_instance_id=target_instance_id,
            error_code="PROVENANCE_MISMATCH",
            error_message="image plan differs from the bundle planner projection",
            source_refs=[
                bundle.bundle_hash,
                plan.target_planning_snapshot_hash,
                expected.target_planning_snapshot_hash,
            ],
        )
    if target_instance_id not in {
        t.target_instance_id for t in plan.target_catalog.entries
    }:
        raise ValueError("target absent from the locked image catalog")
    rules, snapshot = prepare_target_snapshot(
        bundle,
        plan,
        target_instance_id,
        n04_final_attempt_id,
        n05_execution_id,
        facts,
        tool_outcomes,
    )
    if not rules:
        return None
    context = N06RequestContext(
        bundle_digest=bundle.bundle_hash,
        category_catalog=bundle.category_catalog,
        target_catalog=RuntimeTargetReferenceCatalog.model_validate(
            plan.target_catalog.model_dump()
        ),
        active_evaluations=plan.active_evaluations,
        evidence_catalog=evidence_catalog,
        question_refs=[
            a.ref for a in bundle.source_assets if a.asset_type == "question"
        ],
        tool_refs=[a.ref for a in bundle.source_assets if a.asset_type == "tool"],
        ranking_policy=bundle.ranking_policy,
        non_violation_mapping_policy=bundle.mapping_policy,
    )
    return adjudicate_target(
        context=context,
        policy_lock=bundle.policy_lock,
        snapshot=snapshot,
        rules=[r.compiled_ast for r in rules],
        raw_n06=raw_n06,
        archive_ast=archive_ast,
        planner_version=plan.planner_version,
        target_planning_snapshot_hash=plan.target_planning_snapshot_hash,
        compiled_tool_plan_digest=bundle.n05_plan.compiled_tool_plan_digest,
        runtime_tool_plan_hash=plan.tool_plan.runtime_tool_plan_hash,
        output_truncated=output_truncated,
    )
