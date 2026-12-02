"""Join a time-and-point index to verified persistent execution archives."""

from asyncio import to_thread
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from json import loads
from pathlib import Path
from typing import Literal, Self

from fastapi import HTTPException
from pydantic import AwareDatetime, Field, model_validator

from jimu.contracts import FiniteScore, ImageInferenceResult, RuleMatch, StrictModel
from jimu.contracts.base import NonNegativeInt
from jimu.contracts.execution_archive import ImageObjectRuleResult
from jimu.contracts.image_execution import N02JointSelection, N02SubjectSelection
from jimu.contracts.observation_archive_view import ObservationArchive
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.runtime.wire_json import WireObject, has_duplicate

from .host_cli import (
    ArchiveExecution,
    HostCommandError,
    NativeSubjectGate,
    read_execution,
    read_execution_observation,
)
from .operations import PointScope, _configured, _point_records
from .operations import router as router
from .workbench import Unavailable


class Coverage(PointScope):
    start: AwareDatetime
    end: AwareDatetime

    @model_validator(mode="after")
    def ordered_window(self) -> Self:
        if self.start >= self.end:
            raise ValueError("invalid execution coverage window")
        return self


class IndexedExecution(PointScope):
    execution_id: Identifier
    occurred_at: AwareDatetime


class ExecutionIndex(StrictModel):
    source: Identifier
    origin: Literal["site", "controlled"]
    coverage: list[Coverage]
    events: list[IndexedExecution]

    @model_validator(mode="after")
    def unique_executions(self) -> Self:
        if len({event.execution_id for event in self.events}) != len(self.events):
            raise ValueError("execution index contains duplicate execution IDs")
        return self


class FeedbackRequest(StrictModel):
    deployment_digest: Digest
    additional_deployments: list[Digest] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def unique_deployments(self) -> Self:
        if len({self.deployment_digest, *self.additional_deployments}) != 1 + len(
            self.additional_deployments
        ):
            raise ValueError("feedback deployment scope contains duplicates")
        return self


class ObservationArchiveRequest(PointScope):
    execution_id: Identifier
    attempt: Digest | None = None


@router.post("/feedback/n04", operation_id="readRuntimeObservation")
async def read_runtime_observation(
    body: ObservationArchiveRequest,
) -> ObservationArchive:
    source = _configured("JIMU_EXECUTION_INDEX")
    root = _configured("JIMU_EXECUTION_ARCHIVE")
    index = await to_thread(_load_index, source, root) if source and root else None
    points = await to_thread(_point_records, _configured("JIMU_OPERATIONS_DB"))
    end = datetime.now(UTC)
    if (
        not root
        or not index
        or not any(_scope(point) == _scope(body) for point in points)
        or not any(
            event.execution_id == body.execution_id
            and _scope(event) == _scope(body)
            and end - timedelta(days=7) <= event.occurred_at < end
            for event in index.events
        )
    ):
        raise HTTPException(404, "indexed_execution_not_found")
    try:
        return await to_thread(
            read_execution_observation,
            root,
            body.execution_id,
            body.deployment_digest,
            body.attempt,
        )
    except HostCommandError as exc:
        if exc.code == "N04_ATTEMPT_NOT_FOUND":
            raise HTTPException(404, "indexed_attempt_not_found") from exc
        if exc.code in ("EXECUTION_NOT_FOUND", "FileNotFoundError"):
            return ObservationArchive(
                execution_id=body.execution_id,
                deployment_digest=body.deployment_digest,
                protocol=None,
                status="missing",
                attempts=[],
            )
        raise HTTPException(503, "observation_archive_unavailable") from exc
    except (ValueError, OSError) as exc:
        raise HTTPException(503, "observation_archive_unavailable") from exc


class N02RoutingReadback(StrictModel):
    mode: Literal["subject", "rule_probability"] | None
    matched_rules: NonNegativeInt
    routed_subject_assignments: NonNegativeInt
    detected_subjects: NonNegativeInt | None
    matches: list[RuleMatch]
    subject_threshold: FiniteScore | None = None
    rule_threshold: FiniteScore | None = None
    native_subject_gates: list[NativeSubjectGate] | None = None


class ArchivedExecution(StrictModel):
    execution_id: Identifier
    occurred_at: AwareDatetime
    outcome: str
    protocol: Literal["object_rule_matching", "legacy_jev"] | None
    rule_evaluations: NonNegativeInt | None
    ast_unknown: NonNegativeInt | None
    jev_violation_targets: NonNegativeInt | None
    routing: N02RoutingReadback | None = None


PointFeedbackStatus = Literal[
    "source_missing", "coverage_missing", "zero", "verified", "partial"
]


class PointFeedback(PointScope):
    status: PointFeedbackStatus
    covered: bool
    records: list[ArchivedExecution]
    unverifiable_ids: list[Identifier]


class FeedbackTotals(StrictModel):
    complete: bool
    verified_executions: NonNegativeInt | None
    rule_evaluations: NonNegativeInt | None
    ast_unknown: NonNegativeInt | None
    jev_violation_targets: NonNegativeInt | None


class Feedback(StrictModel):
    start: AwareDatetime
    end: AwareDatetime
    source: str | None
    origin: Literal["site", "controlled"] | None
    deployment_digests: list[Digest]
    points: list[PointFeedback]
    totals: FeedbackTotals | None


def _scope(row: PointScope) -> tuple[str, str, str]:
    return (row.deployment_digest, row.project, row.point)


def _covered(
    index: ExecutionIndex, point: PointScope, start: datetime, end: datetime
) -> bool:
    reached = start
    windows = sorted(
        (window.start, window.end)
        for window in index.coverage
        if _scope(window) == _scope(point)
    )
    for lower, upper in windows:
        if lower > reached:
            break
        reached = max(reached, upper)
    return reached >= end


def _summarize(event: IndexedExecution, view: ArchiveExecution) -> ArchivedExecution:
    if (view.execution_id, view.deployment_digest) != (
        event.execution_id,
        event.deployment_digest,
    ):
        raise ValueError("execution index identity does not match archive admission")
    if view.state != "completed" or view.result is None:
        raise ValueError("execution archive has no verified final result")
    result = view.result
    inference = result if isinstance(result, ImageInferenceResult) else None
    matched = inference.archive.matched if inference else None
    scored = (
        matched
        if isinstance(matched, (N02JointSelection, N02SubjectSelection))
        else None
    )
    jev = (
        [
            row.jev_judgment if row.jev_availability == "AVAILABLE" else None
            for row in inference.comparisons
        ]
        if inference
        else []
    )
    return ArchivedExecution(
        routing=N02RoutingReadback(
            mode=scored.mode if scored is not None else view.native_mode,
            matched_rules=len(matched.matches),
            routed_subject_assignments=sum(
                len(row.subject_refs) for row in matched.matches
            ),
            detected_subjects=len(scored.detected_subjects)
            if scored is not None
            else None,
            matches=matched.matches,
            subject_threshold=matched.subject_threshold
            if isinstance(matched, N02JointSelection)
            else None,
            rule_threshold=matched.rule_threshold
            if isinstance(matched, N02JointSelection)
            else view.native_rule_threshold,
            native_subject_gates=view.native_subject_gates,
        )
        if matched is not None
        else None,
        execution_id=event.execution_id,
        occurred_at=event.occurred_at.astimezone(UTC),
        outcome=(inference.execution_outcome or inference.status)
        if inference
        else type(result).__name__,
        protocol=(
            "object_rule_matching"
            if isinstance(inference, ImageObjectRuleResult)
            else "legacy_jev"
            if inference
            else None
        ),
        rule_evaluations=(
            inference.rule_evaluation_count
            if inference
            and (inference.archive.plan or inference.execution_outcome == "clean_frame")
            else None
        ),
        ast_unknown=sum(
            row.judgment.status == "UNCERTAIN"
            for target in view.ast
            for row in target.rule_results
        )
        if view.ast or (inference and inference.execution_outcome == "clean_frame")
        else None,
        jev_violation_targets=(
            sum(j is not None and j.top_verdict == "VIOLATION" for j in jev)
            if jev and all(j is not None for j in jev)
            else 0
            if inference and inference.execution_outcome == "clean_frame"
            else None
        ),
    )


@router.post(
    "/feedback",
    operation_id="readRuntimeFeedback",
    responses={503: {"model": Unavailable}},
)
async def read_feedback(body: FeedbackRequest) -> Feedback:
    return await _read_feedback(body, datetime.now(UTC))


async def _read_feedback(body: FeedbackRequest, end: datetime) -> Feedback:
    deployments = {body.deployment_digest, *body.additional_deployments}
    points = await to_thread(_point_records, _configured("JIMU_OPERATIONS_DB"))
    return await read_point_feedback(
        [point for point in points if point.deployment_digest in deployments],
        end,
        deployments,
    )


def _load_index(source: Path, root: Path) -> ExecutionIndex | None:
    if not root.is_dir():
        return None
    try:
        wire = source.read_bytes()
        parsed = loads(wire, object_pairs_hook=WireObject)
        if has_duplicate(parsed):
            raise HTTPException(503, "execution_index_duplicate_json_members")
        return ExecutionIndex.model_validate_json(wire)
    except (OSError, ValueError, RecursionError) as exc:
        raise HTTPException(503, "execution_index_unreadable") from exc


def _totals(points: list[PointFeedback], deployments: set[str]) -> FeedbackTotals:
    observed = {point.deployment_digest for point in points}
    complete = (
        bool(points)
        and observed == deployments
        and all(point.status in ("zero", "verified") for point in points)
    )
    records = [record for point in points for record in point.records]

    def total(values: Iterable[int | None]) -> int | None:
        if not complete:
            return None
        result = 0
        for value in values:
            if value is None:
                return None
            result += value
        return result

    return FeedbackTotals(
        complete=complete,
        verified_executions=len(records) if records or complete else None,
        rule_evaluations=total(row.rule_evaluations for row in records),
        ast_unknown=total(row.ast_unknown for row in records),
        jev_violation_targets=total(row.jev_violation_targets for row in records),
    )


async def read_point_feedback(
    scopes: Sequence[PointScope], end: datetime, deployments: set[str] | None = None
) -> Feedback:
    """Resolve the whole window from a single read of the configured index."""
    start = end - timedelta(days=7)
    source = _configured("JIMU_EXECUTION_INDEX")
    root = _configured("JIMU_EXECUTION_ARCHIVE")
    index = await to_thread(_load_index, source, root) if source and root else None
    points: list[PointFeedback] = []
    for point in scopes:
        scope = point.model_dump(include={"deployment_digest", "project", "point"})
        records = []
        missing = []
        covered = False
        if index is None or root is None:
            status: PointFeedbackStatus = "source_missing"
        else:
            covered = _covered(index, point, start, end)
            events = sorted(
                (
                    event
                    for event in index.events
                    if _scope(event) == _scope(point)
                    and start <= event.occurred_at < end
                ),
                key=lambda event: (event.occurred_at, event.execution_id),
            )
            for event in events:
                try:
                    execution = await to_thread(
                        read_execution, root, event.execution_id
                    )
                    records.append(_summarize(event, execution))
                except (ValueError, OSError):
                    missing.append(event.execution_id)
            if missing or records and not covered:
                status = "partial"
            elif records:
                status = "verified"
            else:
                status = "zero" if covered else "coverage_missing"
        points.append(
            PointFeedback(
                **scope,
                status=status,
                covered=covered,
                records=records,
                unverifiable_ids=missing,
            )
        )
    identities = (
        deployments
        if deployments is not None
        else {point.deployment_digest for point in points}
    )
    return Feedback(
        start=start,
        end=end,
        source=index.source if index else None,
        origin=index.origin if index else None,
        deployment_digests=sorted(identities),
        points=points,
        totals=_totals(points, identities) if index else None,
    )
