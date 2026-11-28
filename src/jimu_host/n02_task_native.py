"""Native evidence decoding for the dual-capability N02 slot."""

from collections.abc import Sequence
from typing import Literal

from jimu.contracts import (
    AssetVersionRef,
    FiniteScore,
    N02JointSelection,
    N02RuleScore,
    N02SubjectScore,
    RuleMatch,
)
from jimu.contracts.base import require_unique
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.graph_engineering import RuleSelectionSemantics

from .jev_trial import NativeProposition
from .stage1_trigger import NativeRouting, RouteUnavailable


class MissingPropositionScore(ValueError):
    def __init__(
        self, kind: Literal["n02_missing_subject_score", "n02_missing_rule_score"]
    ):
        self.kind = kind
        super().__init__(kind)


def proposition_questions(
    rules: list[RuleSelectionSemantics],
    labels: dict[AssetVersionRef, str],
    *,
    joint: bool,
) -> dict[str, dict[str, str]]:
    questions = {
        digest((["rule"] if joint else []) + [r.rule_ref, r.applicable_subject_refs]): {
            "type": "noul",
            "instructions": (
                "In the whole image, is there at least one applicable subject "
                "showing visible signs of this candidate condition, worth sending "
                "to localization for closer inspection? Applicable subjects: "
                + ", ".join(
                    labels.get(s, s.asset_id) for s in r.applicable_subject_refs
                )
                + ". Candidate condition: "
                + canonical_bytes(r.candidate_definition).decode()
            ),
        }
        for r in rules
    }
    if joint:
        for subject in sorted(
            {s for r in rules for s in r.applicable_subject_refs},
            key=lambda ref: ref.asset_id,
        ):
            questions[digest(["subject", subject])] = {
                "type": "noul",
                "instructions": "Does the whole image contain at least one visible "
                + labels.get(subject, subject.asset_id).replace("_", " ")
                + "?",
            }
    return questions


def router_subjects(
    answer: object,
    audit: dict[str, object],
    ready: dict[str, object],
    policy_ref: AssetVersionRef,
    model_ref: AssetVersionRef,
    subject_map: dict[AssetVersionRef, str],
    allowed_reasons: Sequence[str],
) -> set[AssetVersionRef]:
    raw = NativeRouting.model_validate(answer)
    gates = ready["gates"]
    margin = ready["margin"]
    if not isinstance(gates, dict) or type(margin) not in (int, float):
        raise ValueError("malformed installed presence calibration")
    require_unique((row.target_type for row in raw.objects), "native subject")
    if raw.policy_version != policy_ref.version or (
        "sha256:" + raw.model_id != model_ref.content_hash
    ):
        raise ValueError("unexpected native model revision")
    observed = {row.target_type for row in raw.objects}
    if observed - gates.keys():
        raise ValueError("unexpected native subject labels")
    labels = set(subject_map.values())
    if not labels <= gates.keys() or not labels <= observed:
        raise RouteUnavailable("required subject labels outside model coverage")
    detected = set()
    observations: list[dict[str, object]] = []
    audit["presence"] = observations
    for row in raw.objects:
        threshold = gates[row.target_type]["threshold"]
        reason = (
            "insufficient_evidence"
            if gates[row.target_type]["fallback"]
            else "threshold"
            if row.presence_probability >= threshold
            else "conservative_margin"
            if row.presence_probability >= max(0, threshold - margin)
            else "below_threshold"
        )
        if row.selection_reason != reason or row.route_enabled != (
            reason != "below_threshold"
        ):
            raise ValueError("invalid calibrated subject disposition")
        if row.target_type not in labels:
            continue
        observations.append(
            dict(
                label=row.target_type,
                score=row.presence_probability,
                threshold=threshold,
                margin=margin,
                reason=reason,
            )
        )
        if reason == "insufficient_evidence":
            raise RouteUnavailable("insufficient calibrated subject evidence")
        if reason in allowed_reasons:
            detected.add(row.target_type)
        elif row.route_enabled:
            raise RouteUnavailable("unsupported calibrated subject gate")
    subjects = {ref for ref, label in subject_map.items() if label in detected}
    audit["detected_subjects"] = sorted(subjects, key=lambda s: s.asset_id)
    return subjects


def joint_scores(
    rules: list[RuleSelectionSemantics],
    answer: dict[str, object],
    request_ref: str,
    response_ref: str,
    subject_threshold: FiniteScore,
    threshold: FiniteScore,
) -> N02JointSelection:
    subjects = sorted(
        {s for r in rules for s in r.applicable_subject_refs},
        key=lambda s: s.asset_id,
    )
    subject_keys = {s: digest(["subject", s]) for s in subjects}
    rule_keys = {
        r.rule_ref: digest(["rule", r.rule_ref, r.applicable_subject_refs])
        for r in rules
    }
    if not set(subject_keys.values()) <= answer.keys():
        raise MissingPropositionScore("n02_missing_subject_score")
    if not set(rule_keys.values()) <= answer.keys():
        raise MissingPropositionScore("n02_missing_rule_score")
    if set(answer) != set(subject_keys.values()) | set(rule_keys.values()):
        raise ValueError("unexpected N02 proposition answer")
    subject_scores = [
        N02SubjectScore(
            subject_ref=subject,
            question_id=qid,
            score=NativeProposition.model_validate(answer[qid]).noul,
        )
        for subject, qid in subject_keys.items()
    ]
    rule_scores = [
        N02RuleScore(
            rule_ref=rule.rule_ref,
            applicable_subject_refs=rule.applicable_subject_refs,
            question_id=rule_keys[rule.rule_ref],
            score=NativeProposition.model_validate(
                answer[rule_keys[rule.rule_ref]]
            ).noul,
        )
        for rule in sorted(rules, key=lambda rule: rule.rule_ref.asset_id)
    ]
    detected = [s.subject_ref for s in subject_scores if s.score >= subject_threshold]
    matches, unassigned = [], []
    for row in rule_scores:
        if row.score >= threshold:
            eligible = [s for s in row.applicable_subject_refs if s in detected]
            if eligible:
                matches.append(RuleMatch(rule_ref=row.rule_ref, subject_refs=eligible))
            else:
                unassigned.append(row.rule_ref)
    return N02JointSelection(
        protocol="stage1-n02-selection/3",
        mode="rule_probability",
        matches=matches,
        subject_threshold=subject_threshold,
        rule_threshold=threshold,
        subject_calibration="uncalibrated",
        rule_calibration="uncalibrated",
        request_ref=request_ref,
        response_ref=response_ref,
        subject_scores=subject_scores,
        rule_scores=rule_scores,
        detected_subjects=detected,
        rules_without_detected_subject=unassigned,
    )
