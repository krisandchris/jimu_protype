"""Issued N02 policy checks and Planner projection shared across layers."""

from pydantic import TypeAdapter

from .base import FiniteScore
from .bundle import CompiledBundle
from .evaluation import RuleTargetEvaluation
from .graph_engineering import GraphEngineeringManifest
from .image_execution import (
    GroundingResult,
    MatchedRuleSet,
    N01TaskContext,
    N02JointSelection,
    N02SubjectSelection,
)

_SCORE = TypeAdapter(FiniteScore)


def check_task_selection(
    manifest: GraphEngineeringManifest,
    context: N01TaskContext,
    outcome: MatchedRuleSet | None = None,
) -> None:
    """Admit the caller mode and match the joint evidence to the signed policy."""
    policies = [
        p.prompt for p in manifest.prompts if p.prompt.get("purpose") == "n02_selection"
    ]
    if len(policies) != 1:
        raise ValueError("N02 task deployment requires one issued selection policy")
    policy = policies[0]
    if (
        policy.get("protocol") != "stage1-n02-selection/4"
        or policy.get("supported_modes") != ["subject", "rule_probability"]
        or policy.get("default_mode") != "subject"
        or policy.get("subject_calibration") != "uncalibrated"
        or policy.get("rule_calibration") != "uncalibrated"
    ):
        raise ValueError("invalid issued N02 task capabilities")
    subject_threshold = _SCORE.validate_python(policy.get("subject_threshold"))
    rule_threshold = _SCORE.validate_python(policy.get("rule_threshold"))
    if outcome is None:
        return
    if (
        not isinstance(outcome, (N02JointSelection, N02SubjectSelection))
        or outcome.mode != context.n02_mode
    ):
        raise ValueError("N02 evidence disagrees with the caller's mode")
    if not set(outcome.detected_subjects) <= {
        p.subject_ref for p in manifest.graph.grounding_profiles
    }:
        raise ValueError(
            "N02 evidence contains a subject outside the issued grounding scope"
        )
    if isinstance(outcome, N02JointSelection) and (
        outcome.subject_threshold != subject_threshold
        or outcome.rule_threshold != rule_threshold
        or outcome.subject_calibration != policy["subject_calibration"]
        or outcome.rule_calibration != policy["rule_calibration"]
        or {r.rule_ref: r.applicable_subject_refs for r in outcome.rule_scores}
        != {r.rule_ref: r.applicable_subject_refs for r in manifest.selection}
    ):
        raise ValueError("N02 joint evidence differs from the issued scoring policy")


def project_evaluations(
    bundle: CompiledBundle,
    matched: MatchedRuleSet,
    grounding: GroundingResult,
) -> list[RuleTargetEvaluation]:
    """Derive every evaluable pair from the issued Rule and actual grounding."""
    rules = {r.rule_ref: r for r in bundle.rules}
    for match in matched.matches:
        rule = rules.get(match.rule_ref)
        if rule is None or not set(match.subject_refs) <= set(
            rule.applicable_subject_refs
        ):
            raise ValueError("unlocked N02 rule or subject")
    evaluated = [
        RuleTargetEvaluation(
            target_instance_id=target.target_instance_id,
            target_kind=target.target_kind,
            category_id=rules[match.rule_ref].category_id,
            rule_ref=match.rule_ref,
            applicable_subject_ref=target.subject_ref,
        )
        for match in matched.matches
        for target in grounding.rows
        if target.subject_ref in match.subject_refs
        and rules[match.rule_ref].compiled_ast.target_scope
        in ("BOTH", target.target_kind)
    ]
    return sorted(evaluated, key=lambda row: (row.target_instance_id, row.category_id))
