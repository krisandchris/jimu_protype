"""Join a time-and-point index to verified persistent execution archives."""

from asyncio import to_thread
from datetime import UTC, datetime, timedelta
from json import loads
from typing import Literal, Self

from fastapi import HTTPException
from pydantic import AwareDatetime, model_validator

from jimu.contracts import ImageInferenceResult, StrictModel
from jimu.contracts.snapshot_values import Digest, Identifier
from jimu.runtime.wire_json import WireObject, has_duplicate

from .host_cli import ArchiveExecution, read_execution
from .operations import PointScope, _configured, _point_records
from .operations import router as router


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


class ArchivedExecution(StrictModel):
    execution_id: Identifier
    occurred_at: AwareDatetime
    outcome: str
    rule_evaluations: int | None
    ast_unknown: int | None
    jev_violation_targets: int | None


PointFeedbackStatus = Literal[
    "source_missing", "coverage_missing", "zero", "verified", "partial"
]


class PointFeedback(PointScope):
    status: PointFeedbackStatus
    covered: bool
    records: list[ArchivedExecution]
    unverifiable_ids: list[Identifier]


class Feedback(StrictModel):
    start: AwareDatetime
    end: AwareDatetime
    source: str | None
    origin: Literal["site", "controlled"] | None
    points: list[PointFeedback]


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
    result = view.result if view.state == "completed" else None
    inference = result if isinstance(result, ImageInferenceResult) else None
    jev = [c.jev_judgment for c in inference.comparisons] if inference else []
    return ArchivedExecution(
        execution_id=event.execution_id,
        occurred_at=event.occurred_at.astimezone(UTC),
        outcome=(inference.execution_outcome or inference.status)
        if inference
        else (type(result).__name__ if result else view.state),
        rule_evaluations=inference.rule_evaluation_count if inference else None,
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


@router.post("/feedback", operation_id="readRuntimeFeedback")
async def read_feedback(body: FeedbackRequest) -> Feedback:
    return await _read_feedback(body, datetime.now(UTC))


async def _read_feedback(body: FeedbackRequest, end: datetime) -> Feedback:
    start = end - timedelta(days=7)
    source = _configured("JIMU_EXECUTION_INDEX")
    root = _configured("JIMU_EXECUTION_ARCHIVE")
    index = None
    if source is not None and root is not None and root.is_dir():
        try:
            wire = source.read_bytes()
            parsed = loads(wire, object_pairs_hook=WireObject)
            if has_duplicate(parsed):
                raise HTTPException(503, "execution_index_duplicate_json_members")
            index = ExecutionIndex.model_validate_json(wire)
        except (OSError, ValueError, RecursionError) as exc:
            raise HTTPException(503, "execution_index_unreadable") from exc
    points: list[PointFeedback] = []
    for point in _point_records(_configured("JIMU_OPERATIONS_DB")):
        if point.deployment_digest != body.deployment_digest:
            continue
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
    return Feedback(
        start=start,
        end=end,
        source=index.source if index else None,
        origin=index.origin if index else None,
        points=points,
    )
