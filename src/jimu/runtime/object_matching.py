"""Dispatch a single image's assigned object/rule pairs and reconcile by identity."""

import hashlib
import json
from collections import defaultdict

from jimu.contracts import (
    GraphImagePlan,
    ToolExecutionEnvelope,
    WireReply,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.execution_archive import (
    ObjectMatchObservation,
    ObjectMatchWireArchiveFailure,
    ScopedObjectMatchObservation,
    ScopedObjectMatchWireArchiveFailure,
)
from jimu.contracts.image_execution import member_union
from jimu.contracts.object_matching import (
    MATCH_VERSION,
    MatchError,
    MatchToolResult,
    ObjectMatchRequest,
    ObjectMatchResult,
    ObjectMatchRule,
    ObjectMatchTask,
    ObjectRuleCitations,
    ObjectRuleScore,
    ObjectScoreWireFailure,
    ResolvedObjectRuleScore,
    ScopedObjectMatchRequest,
    ScopedObjectRuleScore,
    ScoreWireArchiveCode,
)
from jimu.contracts.observation_execution import (
    CompactN04RetrySummary,
    ObservationSummary,
    rule_observation_evidence,
)
from jimu.contracts.observation_visual import SoMMember

from .adapters import ExecutionArchive
from .ast_engine.facts import resolve_facts
from .bundle_adjudication import prepare_target_snapshot
from .dispatch import CallFailure, Dispatch
from .observation_executor import final_observations, with_global_views
from .wire_json import WireObject, has_duplicate


def build_match_request(
    d: Dispatch,
    plan: GraphImagePlan,
    n04: ObservationSummary,
    n05: ToolExecutionEnvelope,
) -> ObjectMatchRequest:
    evaluations = plan.base.active_evaluations
    semantics = {s.category_id: s for s in d.manifest.selection}
    catalog = [
        ObjectMatchRule(
            rule_index=i,
            rule_ref=semantics[c].rule_ref,
            category_id=c,
            candidate_definition=semantics[c].candidate_definition,
        )
        for i, c in enumerate(sorted({e.category_id for e in evaluations}))
    ]
    indices = {rule.rule_ref: rule.rule_index for rule in catalog}
    grounding = {row.target_instance_id: row for row in plan.grounding_catalog.rows}
    facts = final_observations(n04) + [f for entry in n05.entries for f in entry.facts]
    outcomes = [entry.outcome for entry in n05.entries]
    assert n04.final_attempt_id is not None
    tasks = []
    views = (
        n04.global_views(d.bound, plan)
        if isinstance(n04, CompactN04RetrySummary)
        else {}
    )
    for entry in plan.n06_request_catalog.entries:
        target = entry.target_instance_id
        rules, snapshot = prepare_target_snapshot(
            d.bundle,
            plan.base,
            target,
            n04.final_attempt_id,
            n05.summary.execution_id,
            facts,
            outcomes,
        )
        by_rule = {e.rule_ref: e for e in evaluations if e.target_instance_id == target}
        unavailable = set()
        for rule in rules:
            resolved = resolve_facts(
                rule.compiled_ast,
                by_rule[rule.rule_ref],
                with_global_views(snapshot, views.get((target, rule.rule_ref), [])),
            )
            if any(
                f.trace.evidence.required
                and f.trace.evidence.fact_status in ("UNAVAILABLE", "ERROR", "MISSING")
                for f in resolved
            ):
                unavailable.add(indices[rule.rule_ref])
        tool_rows = [
            MatchToolResult(
                rule_set_index=sorted(
                    {
                        indices[b.rule_ref]
                        for b in snapshot.tool_bindings
                        if b.entry_id == o.entry_id
                    }
                ),
                outcome=o,
                facts=sorted(
                    (f for f in snapshot.facts if f.entry_id == o.entry_id),
                    key=lambda f: f.fact_id,
                ),
            )
            for o in sorted(snapshot.tool_outcomes, key=lambda o: o.entry_id)
        ]
        for tool in tool_rows:
            if tool.outcome.status in ("failed", "plan_error"):
                unavailable.update(tool.rule_set_index)
        row = grounding[target]
        members = [SoMMember.from_object(grounding[m]) for m in row.member_target_ids]
        tasks.append(
            ObjectMatchTask(
                object_id=target,
                target_index=entry.target_ref_index,
                target_kind=row.target_kind,
                visual_anchor=row.visual_anchor,
                box=row.bbox or member_union([m.bbox for m in members]),
                members=members,
                evidence=[]
                if d.bound.rule_scoped_n06
                else sorted(
                    [f for f in snapshot.facts if f.fact_ref.source == "observation"],
                    key=lambda f: f.fact_id,
                ),
                tool_res=tool_rows,
                rule_set_index=sorted(indices[r] for r in by_rule),
                unavailable_rule_indices=sorted(unavailable),
            )
        )
    request = ObjectMatchRequest(
        protocol_version=MATCH_VERSION,
        image_execution_id=d.image.image_execution_id,
        image_digest=d.image.image_input_digest,
        bundle_digest=d.bundle.bundle_digest,
        plan_digest=plan.plan_digest,
        category_catalog_digest=d.bundle.category_catalog.catalog_digest,
        rule_set_digest=digest(catalog),
        ranking_policy=d.bundle.ranking_policy,
        n04_final_attempt_id=n04.final_attempt_id,
        n05_execution_id=n05.summary.execution_id,
        rule_set=catalog,
        objects=tasks,
    )
    if not d.bound.rule_scoped_n06:
        return request
    return ScopedObjectMatchRequest(
        **request.model_dump(),
        rule_observations=rule_observation_evidence(n04, d.bound, plan),
    )


class MatchImageFailure(ValueError):
    def __init__(self, code: MatchError) -> None:
        super().__init__(code)
        self.code = code


class ScoreWireArchiveError(ValueError):
    def __init__(self, code: ScoreWireArchiveCode, expected_digest: str) -> None:
        super().__init__(code)
        self.code = code
        self.expected_digest = expected_digest


def _wire_digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def verify_score_wire(store: ExecutionArchive, expected: str) -> None:
    try:
        stored = store.get_wire(expected)
    except Exception as exc:
        raise ScoreWireArchiveError(
            "score_wire_archive_write_failed", expected
        ) from exc
    if stored is None:
        raise ScoreWireArchiveError("score_wire_archive_write_failed", expected)
    if not isinstance(stored, bytes) or _wire_digest(stored) != expected:
        raise ScoreWireArchiveError("score_wire_archive_digest_mismatch", expected)


def _store_score_wire(store: ExecutionArchive, data: bytes) -> str:
    expected = _wire_digest(data)
    try:
        ref = store.put_wire(data)
    except Exception as exc:
        raise ScoreWireArchiveError(
            "score_wire_archive_write_failed", expected
        ) from exc
    if ref != expected:
        raise ScoreWireArchiveError("score_wire_archive_digest_mismatch", expected)
    verify_score_wire(store, expected)
    return expected


def _object_result(
    task: ObjectMatchTask,
    scores: list[ResolvedObjectRuleScore],
    issues: set[MatchError],
    threshold: float,
) -> ObjectMatchResult:
    return ObjectMatchResult(
        object_id=task.object_id,
        target_index=task.target_index,
        rule_set_index=task.rule_set_index,
        status="undetermined" if issues else "evaluated",
        raw_scores=sorted(scores, key=lambda s: s.rule_index),
        matched_rules=None
        if issues
        else sorted(
            (s for s in scores if s.score >= threshold),
            key=lambda s: (-s.score, s.category_id),
        ),
        error_codes=sorted(issues),
    )


def _score_object(
    task: ObjectMatchTask,
    rows: list[WireObject],
    req: ObjectMatchRequest,
    citations: list[ObjectRuleCitations],
) -> ObjectMatchResult:
    issues: set[MatchError] = (
        {"input_unavailable"} if task.unavailable_rule_indices else set()
    )
    scores: list[ResolvedObjectRuleScore] = []
    by_rule: dict[int, list[WireObject]] = defaultdict(list)
    if len(rows) != 1:
        issues.add("duplicate_object" if rows else "object_missing")
    else:
        row = rows[0]
        values = row.get("scores")
        if (
            type(row.get("target_index")) is not int
            or row["target_index"] != task.target_index
        ):
            issues.add("object_index_mismatch")
        elif (
            row.duplicates
            or row.keys() != {"object_id", "target_index", "scores"}
            or not isinstance(values, list)
        ):
            issues.add("invalid_object")
        else:
            for item in values:
                if (
                    not isinstance(item, WireObject)
                    or type(index := item.get("rule_index")) is not int
                ):
                    issues.add("invalid_score")
                elif index not in task.rule_set_index:
                    issues.add("unassigned_rule")
                else:
                    by_rule[index].append(item)
            for i in task.rule_set_index:
                candidates = by_rule[i]
                if len(candidates) != 1:
                    issues.add("duplicate_score" if candidates else "missing_score")
                    continue
                try:
                    if has_duplicate(candidates[0]):
                        raise ValueError("ambiguous score")
                    rule = req.rule_set[i]
                    if isinstance(req, ScopedObjectMatchRequest):
                        scoped = ScopedObjectRuleScore.model_validate(candidates[0])
                        if not set(scoped.observation_fact_ids) <= req.observation_ids(
                            task.object_id, rule.rule_ref
                        ):
                            raise ValueError(
                                "score cites an observation outside its rule"
                            )
                        citations.append(
                            ObjectRuleCitations(
                                target_instance_id=task.object_id,
                                rule_index=i,
                                observation_fact_ids=scoped.observation_fact_ids,
                            )
                        )
                        score: ObjectRuleScore = scoped
                    else:
                        score = ObjectRuleScore.model_validate(candidates[0])
                except ValueError:
                    issues.add("invalid_score")
                    continue
                rule = req.rule_set[i]
                scores.append(
                    ResolvedObjectRuleScore(
                        rule_index=i,
                        score=score.score,
                        rule_ref=rule.rule_ref,
                        category_id=rule.category_id,
                    )
                )
    return _object_result(task, scores, issues, req.ranking_policy.min_candidate_score)


def reconcile_scores(
    raw: str, req: ObjectMatchRequest, request_digest: str
) -> list[ObjectMatchResult]:
    return _reconcile_scores(raw, revalidate(ObjectMatchRequest, req), request_digest)[
        0
    ]


def _reconcile_scores(
    raw: str,
    req: ObjectMatchRequest,
    request_digest: str,
) -> tuple[list[ObjectMatchResult], list[ObjectRuleCitations]]:
    try:
        body = json.loads(raw, object_pairs_hook=WireObject)
    except (ValueError, RecursionError) as exc:
        raise MatchImageFailure("response_invalid") from exc
    if isinstance(body, WireObject) and not body.duplicates and "error" in body:
        try:
            rejected = ObjectScoreWireFailure.model_validate(body)
        except ValueError as exc:
            raise MatchImageFailure("response_invalid") from exc
        if (rejected.image_execution_id, rejected.request_digest) != (
            req.image_execution_id,
            request_digest,
        ):
            raise MatchImageFailure("response_identity_mismatch")
        raise MatchImageFailure(rejected.error)
    if (
        not isinstance(body, WireObject)
        or body.duplicates
        or body.keys()
        != {"protocol_version", "image_execution_id", "request_digest", "objects"}
        or not isinstance(body["objects"], list)
    ):
        raise MatchImageFailure("response_invalid")
    if (
        body["protocol_version"],
        body["image_execution_id"],
        body["request_digest"],
    ) != (MATCH_VERSION, req.image_execution_id, request_digest):
        raise MatchImageFailure("response_identity_mismatch")
    allowed = {t.object_id for t in req.objects}
    rows: dict[str, list[WireObject]] = defaultdict(list)
    for obj in body["objects"]:
        if not isinstance(obj, WireObject) or not isinstance(
            name := obj.get("object_id"), str
        ):
            raise MatchImageFailure("response_invalid")
        if name not in allowed:
            raise MatchImageFailure("unknown_object")
        rows[name].append(obj)
    citations: list[ObjectRuleCitations] = []
    objects = [_score_object(t, rows[t.object_id], req, citations) for t in req.objects]
    return objects, citations


async def execute_object_matching(
    d: Dispatch,
    plan: GraphImagePlan,
    n04: ObservationSummary,
    n05: ToolExecutionEnvelope,
) -> ObjectMatchObservation:
    task = build_match_request(d, plan, n04, n05)
    req = d.request(task)
    preflight = None
    raw_ref = None
    error: MatchError | None = None
    reason = None
    citations: list[ObjectRuleCitations] = []
    try:
        rendered = d.render(req)
        preflight = d.capacity(rendered)
        if preflight.exceeded:
            raise MatchImageFailure("capacity_exceeded")
        wire = await d.call(rendered, WireReply)
        raw_ref = _store_score_wire(d.archive, wire.raw_text.encode("utf-8"))
        if wire.output_truncated:
            raise MatchImageFailure("output_truncated")
        if isinstance(task, ScopedObjectMatchRequest):
            objects, citations = _reconcile_scores(
                wire.raw_text,
                revalidate(ScopedObjectMatchRequest, task),
                req.key.logical_request_digest,
            )
        else:
            objects = reconcile_scores(
                wire.raw_text, task, req.key.logical_request_digest
            )
    except (CallFailure, MatchImageFailure, ScoreWireArchiveError) as exc:
        if isinstance(exc, CallFailure):
            error, reason = "dispatch_failed", exc.reason
        else:
            error = exc.code
        objects = [
            _object_result(t, [], {error}, task.ranking_policy.min_candidate_score)
            for t in task.objects
        ]
        if isinstance(exc, ScoreWireArchiveError):
            failure = (
                ScopedObjectMatchWireArchiveFailure
                if isinstance(task, ScopedObjectMatchRequest)
                else ObjectMatchWireArchiveFailure
            )
            return failure.model_validate(
                dict(
                    task=task,
                    objects=objects,
                    key=req.key,
                    preflight=preflight,
                    subcode=exc.code,
                    expected_wire_digest=exc.expected_digest,
                )
            )
    observation = dict(
        task=task,
        objects=objects,
        key=req.key,
        preflight=preflight,
        raw_response_ref=raw_ref,
        failure_code="n06_capacity_exceeded"
        if error == "capacity_exceeded"
        else "n06_failed"
        if error
        else None,
        subcode=error,
        transport_reason=reason,
    )
    if isinstance(task, ScopedObjectMatchRequest):
        return ScopedObjectMatchObservation.model_validate(
            observation | {"citations": citations}
        )
    return ObjectMatchObservation.model_validate(observation)
