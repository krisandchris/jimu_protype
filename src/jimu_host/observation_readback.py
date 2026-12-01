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
    PendingCallKey,
)
from jimu.contracts.canonical import digest
from jimu.contracts.observation_archive_view import (
    ArchivedObservationAttempt,
    ArchivedObservationDetail,
    ObservationArchive,
)
from jimu.contracts.observation_execution import CompactN04RetrySummary
from jimu.contracts.observation_question import COMPACT_OBSERVATION_PROTOCOL
from jimu.contracts.observation_shards import CompactObservationInput
from jimu.runtime.adapters import ArchiveConflict

from .execution_tasks import ExecutionTasks, TaskError
from .physical import PhysicalArchive, PhysicalExchange, read_object


@dataclass(frozen=True)
class _Attempt:
    key: PendingCallKey
    logical: CompactObservationInput | None
    receipt: PhysicalExchange | None
    logical_present: bool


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


def _response(raw: bytes) -> str | None:
    try:
        content = read_object(raw)["choices"][0]["message"]["content"]
    except (IndexError, KeyError, TypeError, ValueError):
        return None
    return content if isinstance(content, str) else None


def _detail(
    physical: PhysicalArchive, item: _Attempt, image_digest: str
) -> ArchivedObservationDetail:
    row, body = item.receipt, item.logical
    unavailable: list[
        Literal["exchange", "image", "request", "response", "logical"]
    ] = []
    image, request, system, tasks, reply = None, None, None, None, None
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
        if row.response_digest is not None:
            raw = _blob(physical, row.response_digest)
            if raw is None:
                unavailable.append("response")
            elif row.http_status is not None and 200 <= row.http_status < 300:
                reply = _response(raw)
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
        response_text=reply,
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
            completed = await tasks._completed(store, admission)
        except FileNotFoundError:
            completed = None
        if isinstance(completed, ImageExecutionProtocolFailure):
            completed = completed.sealed_inference
        if isinstance(completed, ImageInferenceResult) and isinstance(
            completed.archive.n04, CompactN04RetrySummary
        ):
            summary = completed.archive.n04
        issues = (
            {
                attempt.attempt_id: attempt.issue
                for shard in summary.shards
                for attempt in shard.attempts
            }
            if summary
            else {}
        )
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
            attempts.append(
                ArchivedObservationAttempt(
                    archive_id=archive_id,
                    attempt_id=key.attempt_id,
                    logical_request_digest=key.logical_request_digest,
                    shard=body.shard.ordinal if body else None,
                    attempt=count[key.logical_request_digest],
                    origin=receipt.origin if receipt else None,
                    outcome=receipt.outcome if receipt else None,
                    http_status=receipt.http_status if receipt else None,
                    request_digest=receipt.request_digest if receipt else None,
                    response_digest=receipt.response_digest if receipt else None,
                    issue=issues.get(key.attempt_id),
                )
            )
            if selected == archive_id:
                detail = _detail(
                    store.physical,
                    _Attempt(key, body, receipt, logical is not None),
                    task.image_digest,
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
