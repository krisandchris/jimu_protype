"""Read-only transport for one indexed task's physical N04 archive."""

from typing import Literal

from pydantic import JsonValue

from .base import NonNegativeInt, StrictModel
from .observation_shards import ObservationOwner, ObservationQuestionOwner
from .snapshot_values import Digest, Identifier

InvocationStatus = Literal[
    "succeeded", "request_failed", "parse_failed", "processing_failed"
]
ReconciliationStatus = Literal[
    "completed", "partial_completed", "unavailable", "reconciliation_failed"
]
ResponseStatus = Literal[
    "displayable", "undisplayable", "missing", "unverifiable", "not_recorded"
]


class ArchivedObservationAttempt(StrictModel):
    archive_id: Digest
    attempt_id: Identifier
    logical_request_digest: Digest
    shard: NonNegativeInt | None
    attempt: NonNegativeInt
    origin: Literal["live", "offline_sample", "replay"] | None
    outcome: Literal["response", "timeout", "unavailable"] | None
    http_status: int | None
    request_digest: Digest | None
    response_digest: Digest | None
    issue: str | None
    invocation_status: InvocationStatus | None = None
    reconciliation_status: ReconciliationStatus | None = None


class ArchivedObservationDetail(StrictModel):
    archive_id: Digest
    image: str | None
    image_digest: Digest
    request: dict[str, JsonValue] | None
    fixed_instructions: str | None
    question_catalog: str | None
    shard_tasks: str | None
    questions: dict[str, ObservationQuestionOwner]
    targets: list[ObservationOwner]
    response_text: str | None
    response_status: ResponseStatus
    response_error_code: str | None = None
    response_error_description: str | None = None
    unavailable: list[Literal["exchange", "image", "request", "response", "logical"]]


class ObservationArchive(StrictModel):
    execution_id: Identifier
    deployment_digest: Digest
    protocol: str | None
    status: Literal["recorded", "legacy_protocol", "no_attempts", "missing"]
    preparation_issue: str | None = None
    attempts: list[ArchivedObservationAttempt]
    detail: ArchivedObservationDetail | None = None
