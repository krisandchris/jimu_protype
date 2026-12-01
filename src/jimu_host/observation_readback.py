"""Read physical N04 receipts from exactly one admitted task."""

import base64
import re
from collections import Counter
from dataclasses import dataclass
from typing import Literal

from pydantic import JsonValue

from jimu.contracts import (
    BoundDeployment,
    ImageExecutionProtocolFailure,
    ImageInferenceResult,
    LogicalNodeRequest,
    ModelObservationAttemptRecord,
    N04RawModelOutput,
    N04RetrySummary,
    PendingCallKey,
)
from jimu.contracts.canonical import digest
from jimu.contracts.observation_archive_view import (
    ArchivedObservationAttempt,
    ArchivedObservationDetail,
    InvocationStatus,
    ObservationArchive,
    ReconciliationStatus,
    ResponseStatus,
)
from jimu.contracts.observation_execution import (
    CompactN04RetrySummary,
    ObservationSummary,
)
from jimu.contracts.observation_question import COMPACT_OBSERVATION_PROTOCOL
from jimu.contracts.observation_shards import (
    CompactObservationInput,
    ObservationShardWire,
)
from jimu.runtime.adapters import ArchiveConflict

from .execution_tasks import ExecutionTasks, TaskError
from .physical import PhysicalArchive, PhysicalExchange, byte_digest, read_object


@dataclass(frozen=True)
class _Attempt:
    key: PendingCallKey
    logical: CompactObservationInput | None
    receipt: PhysicalExchange | None
    logical_present: bool


@dataclass(frozen=True)
class _Processing:
    invocation: InvocationStatus
    reconciliation: ReconciliationStatus | None
    issue: str | None
    index: int
    raw_response_ref: str | None
    shard: int | None = None


def _processing(
    summary: ObservationSummary | None,
) -> dict[tuple[str, str], _Processing]:
    rows: dict[tuple[str, str], _Processing] = {}
    if isinstance(summary, N04RetrySummary):
        for attempt in summary.attempts:
            if isinstance(attempt, ModelObservationAttemptRecord):
                rows[attempt.final_attempt_id, attempt.logical_request_digest] = (
                    _Processing(
                        attempt.invocation_status,
                        attempt.final_reconciliation_status,
                        next(
                            (
                                issue.code
                                for issue in attempt.issues
                                if issue.severity == "error"
                            ),
                            None,
                        ),
                        attempt.attempt_index,
                        attempt.raw_response_ref,
                    )
                )
    elif isinstance(summary, CompactN04RetrySummary):
        invocation: InvocationStatus
        reconciliation: ReconciliationStatus | None
        for shard in summary.shards:
            for shard_attempt in shard.attempts:
                issue = shard_attempt.issue
                if issue is None:
                    invocation, reconciliation = "succeeded", "completed"
                elif issue in ("request_failed", "timeout", "unavailable"):
                    invocation, reconciliation = "request_failed", "unavailable"
                elif issue in (
                    "OUTPUT_TRUNCATED",
                    "CATALOG_MISMATCH",
                    "INVALID_OBSERVATION_WIRE",
                ):
                    invocation, reconciliation = "parse_failed", "reconciliation_failed"
                else:
                    invocation, reconciliation = "processing_failed", None
                rows[shard_attempt.attempt_id, shard_attempt.logical_request_digest] = (
                    _Processing(
                        invocation,
                        reconciliation,
                        issue,
                        shard_attempt.index,
                        shard_attempt.raw_response_ref,
                        shard.shard.ordinal,
                    )
                )
    return rows


# Provider fields are untrusted diagnostics. Only publish exact audited codes
# and application-authored descriptions, never interpolate provider strings.
_UPSTREAM_BUSY = "上游服务暂时无法处理请求。"
_PROVIDER_ERRORS = {
    "review_upstream_busy": _UPSTREAM_BUSY,
    "upstream_busy": _UPSTREAM_BUSY,
    "service_unavailable": _UPSTREAM_BUSY,
    "server_error": "上游服务报告内部错误。",
    "internal_server_error": "上游服务报告内部错误。",
    "rate_limit_exceeded": "上游服务报告请求限流。",
    "invalid_request_error": "上游服务拒绝了请求参数。",
    "context_length_exceeded": "上游服务报告上下文长度超限。",
}


@dataclass(frozen=True)
class _Response:
    status: ResponseStatus
    text: str | None = None
    error_code: str | None = None
    description: str | None = None


def _blob(physical: PhysicalArchive, ref: str) -> bytes | None:
    try:
        return physical.read(ref)
    except (OSError, ValueError):
        return None


def _image_url(raw: bytes) -> str | None:
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        return None
    return f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")


def _request(
    raw: bytes, receipt: PhysicalExchange
) -> tuple[dict[str, JsonValue], str | None, str | None]:
    source = read_object(raw)
    result: dict[str, JsonValue] = {
        key: source[key]
        for key in (
            "model",
            "max_tokens",
            "temperature",
            "chat_template_kwargs",
            "structured_outputs",
            "response_format",
        )
        if key in source
    }
    model = result.get("model")
    if isinstance(model, str) and re.match(r"^(?:[/\\]|[A-Za-z]:[/\\]|file:)", model):
        result["model"] = "[local model path hidden]"
    messages: list[JsonValue] = []
    system = tasks = None
    attachments = iter(receipt.attachment_digests)
    for message in source["messages"]:
        role, content = message["role"], message["content"]
        if isinstance(content, str):
            if role == "system":
                system = content
            messages.append({"role": role, "content": content})
            continue
        parts: list[JsonValue] = []
        for part in content:
            if part["type"] == "image_url":
                parts.append(
                    {"type": "image_url", "attachment_digest": next(attachments)}
                )
            elif part["type"] == "text":
                tasks = part["text"]
                parts.append({"type": "text", "text": tasks})
        messages.append({"role": role, "content": parts})
    result["messages"] = messages
    return result, system, tasks


def _response(
    physical: PhysicalArchive, row: PhysicalExchange, processing: _Processing | None
) -> _Response:
    if row.response_digest is None or row.http_status is None:
        return _Response("not_recorded")
    try:
        raw = physical.read(row.response_digest)
    except FileNotFoundError:
        return _Response("missing")
    except (OSError, ValueError):
        return _Response("unverifiable")
    try:
        payload = read_object(raw)
    except (RecursionError, ValueError):
        if processing and processing.raw_response_ref:
            return _Response("unverifiable")
        return _Response("undisplayable")
    try:
        content = payload["choices"][0]["message"]["content"]
    except (IndexError, KeyError, TypeError):
        content = None
    if processing and processing.raw_response_ref:
        try:
            reply_ref = (
                byte_digest(content.encode()) if isinstance(content, str) else None
            )
        except UnicodeEncodeError:
            reply_ref = None
        if reply_ref != processing.raw_response_ref:
            return _Response("unverifiable")
    error = payload.get("error")
    if error is None and (
        payload.get("object") == "error" or not 200 <= row.http_status < 300
    ):
        error = payload
    if isinstance(error, dict):
        code = error.get("code")
        if isinstance(code, str) and code in _PROVIDER_ERRORS:
            return _Response(
                "displayable", error_code=code, description=_PROVIDER_ERRORS[code]
            )
    if "error" in payload or error is not None:
        return _Response("undisplayable")
    if processing and processing.invocation == "request_failed":
        return _Response("undisplayable")
    if not isinstance(content, str) or not content.strip():
        return _Response("undisplayable")
    if processing is None:
        return _Response("undisplayable")
    if processing.invocation == "succeeded" and processing.raw_response_ref is None:
        return _Response("unverifiable")
    if processing.invocation != "succeeded":
        # A failed response can carry a free-form diagnostic in the model slot.
        # Publish only structured observation output from such an attempt.
        model = N04RawModelOutput if processing.shard is None else ObservationShardWire
        try:
            model.model_validate(read_object(content))
        except (RecursionError, ValueError):
            return _Response("undisplayable")
    return _Response("displayable", text=content)


def _detail(
    physical: PhysicalArchive,
    item: _Attempt,
    image_digest: str,
    processing: _Processing | None,
) -> ArchivedObservationDetail:
    row, body = item.receipt, item.logical
    unavailable: list[
        Literal["exchange", "image", "request", "response", "logical"]
    ] = []
    image, request, system, tasks = None, None, None, None
    reply = _Response("not_recorded")
    if not item.logical_present:
        unavailable.append("logical")
    if row is None:
        unavailable.append("exchange")
    else:
        raw = (
            _blob(physical, image_digest)
            if image_digest in row.attachment_digests
            else None
        )
        image = _image_url(raw) if raw is not None else None
        if image is None:
            unavailable.append("image")
        raw = _blob(physical, row.request_digest)
        if raw is not None and len(raw) == row.request_bytes:
            try:
                request, system, tasks = _request(raw, row)
            except (KeyError, TypeError, ValueError, StopIteration):
                pass
        if request is None:
            unavailable.append("request")
        reply = _response(physical, row, processing)
        if reply.status in ("missing", "unverifiable"):
            unavailable.append("response")
    fixed, _, catalog = (
        system.partition("\n") if body is not None and system else ("", "", "")
    )
    return ArchivedObservationDetail(
        archive_id=digest(item.key),
        image=image,
        image_digest=image_digest,
        request=request,
        fixed_instructions=fixed or None,
        question_catalog=catalog or None,
        shard_tasks=tasks if body is not None else None,
        response_text=reply.text,
        response_status=reply.status,
        response_error_code=reply.error_code,
        response_error_description=reply.description,
        questions=body.catalog if body else {},
        targets=body.shard.owners if body else [],
        unavailable=unavailable,
    )


async def read_observation_archive(
    tasks: ExecutionTasks,
    execution_id: str,
    deployment_digest: str,
    selected: str | None,
) -> ObservationArchive:
    store = tasks._existing(execution_id)
    async with store.task_guard():
        admission = tasks._admission(store, execution_id)
        task = admission.task
        if task.deployment_digest != deployment_digest:
            raise TaskError("EXECUTION_NOT_FOUND", execution_id)
        bound = admission.sources[0].binding.outcome
        if not isinstance(bound, BoundDeployment):
            raise ArchiveConflict("execution binding missing")
        slot = next((row for row in bound.bindings if row.stage == "n04"), None)
        protocol = slot.io_version if slot else None
        compact = protocol == COMPACT_OBSERVATION_PROTOCOL
        summary = None
        try:
            completed = await tasks._read_completed_record(store, admission)
        except FileNotFoundError as exc:
            raise ArchiveConflict(
                "stored execution summary cannot be verified"
            ) from exc
        if isinstance(completed, ImageExecutionProtocolFailure):
            completed = completed.sealed_inference
        if isinstance(completed, ImageInferenceResult):
            summary = completed.archive.n04
        processing = _processing(summary)
        attempts = []
        count: Counter[str] = Counter()
        detail = None
        for key in store.calls():
            if key.stage != "n04":
                continue
            if (
                key.deployment_digest != deployment_digest
                or slot is None
                or key.attempt_id is None
            ):
                raise ArchiveConflict("foreign N04 journal entry")
            raw = _blob(store.physical, key.logical_request_digest)
            logical = store.decode(LogicalNodeRequest, raw) if raw is not None else None
            body = None
            if logical is not None:
                if (
                    logical.image.image_execution_id != execution_id
                    or logical.image.image_input_digest != task.image_digest
                    or logical.image.image_ref != task.image_ref
                    or logical.deployment_digest != deployment_digest
                    or logical.role_ref != slot.implementation_ref
                    or logical.payload.stage != "n04"
                ):
                    raise ArchiveConflict("foreign N04 request")
                if isinstance(logical.payload, CompactObservationInput):
                    body = logical.payload
                if compact != (body is not None):
                    raise ArchiveConflict("N04 protocol differs from admission")
            try:
                receipt = store.physical.lookup_receipt(key)
            except FileNotFoundError:
                receipt = None
            if receipt is not None and (
                slot.renderer_ref is None
                or receipt.renderer_digest != slot.renderer_ref.content_hash
                or task.image_digest not in receipt.attachment_digests
                or (compact and receipt.attachment_digests != [task.image_digest])
            ):
                raise ArchiveConflict("N04 receipt differs from admission")
            count[key.logical_request_digest] += 1
            archive_id = digest(key)
            status = processing.get((key.attempt_id, key.logical_request_digest))
            if status and body and status.shard != body.shard.ordinal:
                raise ArchiveConflict("N04 processing belongs to a different shard")
            attempts.append(
                ArchivedObservationAttempt(
                    archive_id=archive_id,
                    attempt_id=key.attempt_id,
                    logical_request_digest=key.logical_request_digest,
                    shard=body.shard.ordinal
                    if body
                    else status.shard
                    if status
                    else None,
                    attempt=status.index
                    if status
                    else count[key.logical_request_digest],
                    origin=receipt.origin if receipt else None,
                    outcome=receipt.outcome if receipt else None,
                    http_status=receipt.http_status if receipt else None,
                    request_digest=receipt.request_digest if receipt else None,
                    response_digest=receipt.response_digest if receipt else None,
                    issue=status.issue if status else None,
                    invocation_status=status.invocation if status else None,
                    reconciliation_status=status.reconciliation if status else None,
                )
            )
            if selected == archive_id:
                detail = _detail(
                    store.physical,
                    _Attempt(key, body, receipt, logical is not None),
                    task.image_digest,
                    status,
                )
        if selected is not None and detail is None:
            raise TaskError("N04_ATTEMPT_NOT_FOUND", selected)
        return ObservationArchive(
            execution_id=execution_id,
            deployment_digest=deployment_digest,
            protocol=protocol,
            status="legacy_protocol"
            if protocol and not compact
            else "recorded"
            if attempts
            else "no_attempts",
            preparation_issue=summary.preparation_issue.code
            if summary and summary.preparation_issue
            else "N04_CAPACITY_EXCEEDED"
            if summary and summary.retry_state == "capacity_exceeded"
            else None,
            attempts=sorted(
                attempts,
                key=lambda row: (
                    row.shard if row.shard is not None else -1,
                    row.attempt,
                ),
            ),
            detail=detail,
        )
