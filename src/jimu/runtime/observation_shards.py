"""Run coordinate shards and commit only a fully reconciled frame."""

import asyncio
import json
from collections import defaultdict
from math import ceil, floor

from jimu.contracts import (
    CompiledBundle,
    ExecutionIssue,
    FinalFactRecord,
    GraphImagePlan,
    ImageQualityAssessment,
    NodeAdapterRequest,
    ResolvedFactRef,
    WireReply,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.graph_engineering import CompactExecutionConfig
from jimu.contracts.image_execution import member_union
from jimu.contracts.observation_execution import (
    CompactN04RetrySummary,
    CompactShardRun,
    GlobalObservationFact,
    GlobalObservationFactRef,
    coordinate_global_rules,
)
from jimu.contracts.observation_question import (
    COMPACT_OBSERVATION_PROTOCOL,
    UNKNOWN_OBSERVATION_ANSWER,
)
from jimu.contracts.observation_shards import (
    CompactObservationInput,
    CoordinateBox,
    ObservationOwner,
    ObservationShardAttempt,
    ObservationShardPlan,
    ObservationShardWire,
)

from .dispatch import CallFailure, Dispatch
from .wire_json import WireObject, has_duplicate


def quantize(box: list[int | float], width: int, height: int) -> CoordinateBox:
    x1, y1, x2, y2 = box
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError("N04_BOX_OUTSIDE_IMAGE")
    return (
        floor(x1 / width * 1000),
        floor(y1 / height * 1000),
        ceil(x2 / width * 1000),
        ceil(y2 / height * 1000),
    )


def shard_inputs(
    bundle: CompiledBundle,
    plan: GraphImagePlan,
    width: int,
    height: int,
    config: CompactExecutionConfig,
) -> list[CompactObservationInput]:
    compiled = bundle.n04_plan.question_catalog
    catalog = compiled.coordinate_questions()
    keys = {owner.ref: key for key, owner in catalog.items()}
    demands: dict[str, set[str]] = defaultdict(set)
    seen: set[tuple[str, str, str]] = set()
    for task in plan.base.observation_tasks:
        ref = task.question_ref
        identity = (task.target_instance_id, ref.asset_id, ref.version)
        if identity in seen:
            raise ValueError("N04_DUPLICATE_TARGET_QUESTION")
        seen.add(identity)
        demands[task.target_instance_id].add(keys[ref])
    global_keys = sorted(coordinate_global_rules(bundle, plan))
    rows = {row.target_instance_id: row for row in plan.grounding_catalog.rows}
    geometry = {}
    for target in demands:
        row = rows[target]
        box: list[int | float] | None = row.bbox
        if row.target_kind == "OBJECT_GROUP":
            members = [rows[member].bbox for member in row.member_target_ids]
            if any(box is None for box in members):
                raise ValueError("N04_GROUP_MEMBER_WITHOUT_BOX")
            box = member_union([box for box in members if box is not None])
        if box is None:
            raise ValueError("N04_MISSING_BOX")
        geometry[target] = box
    ordered = sorted(
        geometry,
        key=lambda target: (
            geometry[target][1] + geometry[target][3],
            geometry[target][0] + geometry[target][2],
            target,
        ),
    )
    owners = [
        ObservationOwner(
            i=i,
            target_instance_id=target,
            target_kind=rows[target].target_kind,
            box=quantize(geometry[target], width, height),
            q=tuple(sorted(demands[target])),
        )
        for i, target in enumerate(ordered, 1)
    ]
    size = config.max_targets_per_shard
    partitions = [owners[index : index + size] for index in range(0, len(owners), size)]
    if global_keys:
        if not partitions:
            partitions.append([])
        partitions[0].insert(
            0,
            ObservationOwner(
                i=0,
                target_instance_id=None,
                target_kind="GLOBAL",
                box=None,
                q=tuple(global_keys),
            ),
        )
    return [
        CompactObservationInput(
            plan_digest=plan.plan_digest,
            catalog_digest=compiled.catalog_digest,
            catalog=catalog,
            shard=ObservationShardPlan(ordinal=i, owners=owners),
        )
        for i, owners in enumerate(partitions)
    ]


def reconcile_shard(body: CompactObservationInput, text: str) -> ObservationShardWire:
    try:
        parsed = json.loads(text, object_pairs_hook=WireObject)
    except RecursionError as exc:
        raise ValueError("N04 wire exceeds JSON nesting limit") from exc
    if not isinstance(parsed, WireObject) or has_duplicate(parsed):
        raise ValueError("N04 requires unique JSON members")
    decoded = ObservationShardWire.model_validate(parsed)
    rows = parsed["results"]
    assert isinstance(rows, list)
    if any(list(row) != ["i", "q", "evidence", "answer"] for row in rows):
        raise ValueError("N04 wire members must be ordered i, q, evidence, answer")
    actual = [(row.i, row.q) for row in decoded.results]
    expected = body.shard.pairs
    if (
        len(actual) != len(expected)
        or set(actual) != set(expected)
        or actual != expected
    ):
        raise ValueError("N04 response does not match ordered shard assignments")
    if any(row.answer not in body.answer_domain(row.q) for row in decoded.results):
        raise ValueError("N04 answer is outside its question domain")
    return decoded


def _facts(
    image: str,
    frame_attempt: str,
    body: CompactObservationInput,
    wire: ObservationShardWire,
) -> list[FinalFactRecord | GlobalObservationFact]:
    owners = {owner.i: owner for owner in body.shard.owners}
    facts: list[FinalFactRecord | GlobalObservationFact] = []
    for answer in wire.results:
        owner, question = owners[answer.i], body.catalog[answer.q]
        unknown = answer.answer == UNKNOWN_OBSERVATION_ANSWER
        if owner.target_instance_id is None:
            global_ref = GlobalObservationFactRef(
                image_execution_id=image,
                question_ref=question.ref,
                field_key=question.field_key,
            )
            facts.append(
                GlobalObservationFact(
                    fact_ref=global_ref,
                    execution_ref=frame_attempt,
                    fact_id="obs:" + digest([frame_attempt, global_ref]),
                    status="UNKNOWN" if unknown else "KNOWN",
                    value=None if unknown else answer.answer,
                )
            )
            continue
        ref = ResolvedFactRef(
            source="observation",
            image_execution_id=image,
            scope="TARGET",
            target_instance_id=owner.target_instance_id,
            question_ref=question.ref,
            field_key=question.field_key,
        )
        facts.append(
            FinalFactRecord(
                fact_ref=ref,
                execution_ref=frame_attempt,
                fact_id="obs:" + digest([frame_attempt, ref]),
                status="UNKNOWN" if unknown else "KNOWN",
                value=None if unknown else answer.answer,
            )
        )
    return facts


async def _run_shard(
    d: Dispatch,
    body: CompactObservationInput,
    prepared: NodeAdapterRequest,
    config: CompactExecutionConfig,
    slots: asyncio.Semaphore,
) -> tuple[CompactShardRun, ObservationShardWire | None]:
    attempts = []
    wire = None
    async with slots:
        for index in range(1, config.n04_max_attempts + 1):
            req = d.request(body, index=index)
            attempt_id = req.key.attempt_id
            assert attempt_id is not None
            issue, raw_ref, retryable = None, None, False
            try:
                reply = await d.call(
                    NodeAdapterRequest(
                        key=req.key,
                        logical=req.logical,
                        rendered=prepared.rendered,
                    ),
                    WireReply,
                )
                try:
                    raw_ref = d.archive.put_wire(reply.raw_text.encode())
                except UnicodeEncodeError as exc:
                    raise CallFailure(
                        "INVALID_OBSERVATION_WIRE", retryable=True
                    ) from exc
                except Exception as exc:
                    raise CallFailure("N04_WIRE_ARCHIVE_FAILED") from exc
                if (
                    reply.output_truncated
                    or reply.catalog_digest != body.catalog_digest
                ):
                    raise CallFailure(
                        "OUTPUT_TRUNCATED"
                        if reply.output_truncated
                        else "CATALOG_MISMATCH",
                        retryable=True,
                    )
                wire = reconcile_shard(body, reply.raw_text)
            except CallFailure as exc:
                issue, retryable = exc.reason, exc.retryable
            except ValueError:
                issue, retryable = "INVALID_OBSERVATION_WIRE", True
            attempts.append(
                ObservationShardAttempt(
                    attempt_id=attempt_id,
                    index=index,
                    logical_request_digest=req.key.logical_request_digest,
                    raw_response_ref=raw_ref,
                    issue=issue,
                    retryable=retryable,
                )
            )
            if not retryable:
                break
    return CompactShardRun(shard=body.shard, attempts=attempts), wire


async def execute_shards(
    d: Dispatch,
    plan: GraphImagePlan,
    quality: ImageQualityAssessment,
    config: CompactExecutionConfig,
) -> CompactN04RetrySummary | None:
    image, deployment = d.image.image_execution_id, d.bound.deployment_digest
    exhausted = False
    runs: list[CompactShardRun] = []
    facts: list[FinalFactRecord | GlobalObservationFact] = []
    final = None
    issue = None
    try:
        bodies = shard_inputs(d.bundle, plan, quality.width, quality.height, config)
        if not bodies:
            return None
        prepared = [d.render(d.request(body)) for body in bodies]
        for body, req in zip(bodies, prepared, strict=True):
            assert req.rendered is not None
            size = len(req.rendered.text.encode())
            if size > config.n04_capacity_bytes:
                raise CallFailure(
                    "N04_CAPACITY_EXCEEDED",
                    details=[
                        f"shard={body.shard.ordinal}",
                        f"bytes={size}",
                        f"limit_bytes={config.n04_capacity_bytes}",
                        f"logical_request_digest={req.key.logical_request_digest}",
                    ],
                )
    except (ValueError, CallFailure) as exc:
        issue = ExecutionIssue(
            stage="n04",
            source_ref=plan.plan_digest,
            code=exc.reason
            if isinstance(exc, CallFailure)
            else "INVALID_COORDINATE_PLAN",
            details=exc.details if isinstance(exc, CallFailure) else [str(exc)],
        )
    else:
        slots = asyncio.Semaphore(config.max_concurrent_shards)
        returned = await asyncio.gather(
            *(
                _run_shard(d, body, req, config, slots)
                for body, req in zip(bodies, prepared, strict=True)
            )
        )
        runs = [run for run, _ in returned]
        finals = [run.attempts[-1] for run in runs]
        final = CompactN04RetrySummary.identity(
            image, deployment, plan.plan_digest, [row.attempt_id for row in finals]
        )
        exhausted = any(
            row.retryable and row.index == config.n04_max_attempts for row in finals
        )
        if all(row.issue is None for row in finals):
            for body, (_, wire) in zip(bodies, returned, strict=True):
                assert wire is not None
                facts.extend(_facts(image, final, body, wire))
    global_rules = coordinate_global_rules(d.bundle, plan) if runs else {}
    return CompactN04RetrySummary(
        protocol=COMPACT_OBSERVATION_PROTOCOL,
        image_execution_id=image,
        deployment_digest=deployment,
        plan_digest=plan.plan_digest,
        preparation_issue=issue,
        catalog=bodies[0].catalog if runs else {},
        global_rules=global_rules,
        global_bundle=d.bundle,
        shards=runs,
        final_attempt_id=final,
        retry_state="capacity_exceeded"
        if issue and issue.code == "N04_CAPACITY_EXCEEDED"
        else "converged"
        if facts
        else "exhausted",
        retry_exhausted=exhausted,
        final_facts=facts,
    )


def admit_shards(
    d: Dispatch,
    plan: GraphImagePlan,
    quality: ImageQualityAssessment,
    config: CompactExecutionConfig,
    summary: CompactN04RetrySummary,
) -> None:
    summary = revalidate(CompactN04RetrySummary, summary)
    bodies = shard_inputs(d.bundle, plan, quality.width, quality.height, config)
    final = summary.final_attempt_id
    if (
        summary.image_execution_id != d.image.image_execution_id
        or summary.deployment_digest != d.bound.deployment_digest
        or summary.plan_digest != plan.plan_digest
        or not bodies
        or summary.catalog != bodies[0].catalog
        or summary.global_rules != coordinate_global_rules(d.bundle, plan)
        or (summary.global_bundle is not None and summary.global_bundle != d.bundle)
        or [body.shard for body in bodies] != [row.shard for row in summary.shards]
        or not final
    ):
        raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")
    summary.global_views(d.bound, plan)
    facts = []
    for body, shard in zip(bodies, summary.shards, strict=True):
        if len(shard.attempts) > config.n04_max_attempts:
            raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")
        for attempt in shard.attempts:
            request = d.request(body, index=attempt.index, archive_request=False)
            if (request.key.attempt_id, request.key.logical_request_digest) != (
                attempt.attempt_id,
                attempt.logical_request_digest,
            ):
                raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")
        raw_ref = shard.attempts[-1].raw_response_ref
        raw = d.archive.get_wire(raw_ref) if raw_ref else None
        if raw is None:
            raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")
        wire = reconcile_shard(body, raw.decode())
        facts.extend(_facts(d.image.image_execution_id, final, body, wire))
    if facts != summary.final_facts:
        raise ValueError("INVALID_MODEL_OBSERVATION_ATTEMPT")
