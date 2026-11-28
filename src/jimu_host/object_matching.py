"""Stage1 system_one host for the versioned object/rule scoring protocol."""

import asyncio
import json
from pathlib import Path
from typing import Any, Literal

from jimu.contracts import (
    AdapterFailure,
    AssetVersionRef,
    LogicalNodeRequest,
    NodeAdapterRequest,
    RenderedRequest,
    WireReply,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.object_matching import (
    MATCH_VERSION,
    ObjectMatchRequest,
    ObjectScoreWireFailure,
)

from .grounding import original_size
from .jev_trial import NativeProposition
from .native import (
    NativeClient,
    NativeExecutionError,
    NativeProcess,
    NativeWorkerUnavailable,
)
from .physical import LocalModelExchange, PhysicalArchive, byte_digest, read_object


def _pair_key(obj: str, target: int, rule: int) -> str:
    return canonical_bytes([obj, target, rule]).decode()


class ObjectMatchRenderer:
    io_version = MATCH_VERSION

    @property
    def revision(self) -> AssetVersionRef:
        return AssetVersionRef(
            asset_id="stage1-object-rule-renderer",
            version="1",
            content_hash=byte_digest(Path(__file__).read_bytes()),
        )

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        task = req.payload
        if not isinstance(task, ObjectMatchRequest):
            raise ValueError("requires object-rule-match/v1")
        width, height = original_size(req.image.content_base64)
        questions = {}
        for obj in task.objects:
            grid = [
                min(
                    1000,
                    round(1000 * v / max(1, (width if i % 2 == 0 else height) - 1)),
                )
                for i, v in enumerate(obj.box)
            ]
            geometry = {
                "bbox_xyxy": obj.box,
                "image_size": [width, height],
                "members": [{"label": m.label, "bbox": m.bbox} for m in obj.members],
            }
            facts = [
                {"field": f.fact_ref.field_key, "status": f.status, "value": f.value}
                for f in obj.evidence
            ]
            for i in obj.rule_set_index:
                rule = task.rule_set[i]
                criteria = rule.candidate_definition
                tools = [
                    {
                        "status": t.outcome.status,
                        "facts": [
                            {
                                "field": f.fact_ref.fact_key,
                                "status": f.status,
                                "value": f.value,
                            }
                            for f in t.facts
                        ],
                    }
                    for t in obj.tool_res
                    if i in t.rule_set_index
                ]
                questions[_pair_key(obj.object_id, obj.target_index, i)] = {
                    "type": "noul",
                    "region": {"box": grid},
                    "instructions": (
                        "Evaluate the issued rule for this target only. "
                        "Original image geometry: "
                        + canonical_bytes(geometry).decode()
                        + ". Final observations: "
                        + canonical_bytes(facts).decode()
                        + ". Final tools: "
                        + canonical_bytes(tools).decode()
                        + ". Rule criterion: "
                        + canonical_bytes(criteria).decode()
                    ),
                }
        key = digest(req)
        wire = canonical_bytes(
            {
                "protocol_version": MATCH_VERSION,
                "image_execution_id": task.image_execution_id,
                "logical_request_digest": key,
                "image_digest": task.image_digest,
                "image_base64": req.image.content_base64,
                "rule_set": task.rule_set,
                "objects": task.objects,
                "questions": questions,
            }
        )
        return RenderedRequest(
            logical_request_digest=key, renderer_ref=self.revision, text=wire.decode()
        )


class _Pairs(list[tuple[str, Any]]):
    """A JSON object, including duplicate question IDs returned by a provider."""


def _unique(fields: object) -> dict[str, Any]:
    if not isinstance(fields, _Pairs) or len(dict(fields)) != len(fields):
        raise ValueError("invalid or ambiguous native object")
    return dict(fields)


class Stage1ScoreProcess(NativeProcess):
    """Retain raw scoring replies, including ambiguous or invalid per-pair data."""

    def __init__(
        self,
        python: Path,
        root: Path,
        checkpoint: Path,
        base: Path,
        calibration: Path,
        call_log: Path,
        native_lock: dict[str, str],
    ) -> None:
        expected = {
            root / "OmniJev/mso" / name: value for name, value in native_lock.items()
        }
        for name in ("score_worker.py", "stage1_worker.py"):
            script = Path(__file__).with_name(name)
            expected[script] = byte_digest(script.read_bytes())

        def verify_code() -> None:
            if any(
                byte_digest(path.read_bytes()) != value
                for path, value in expected.items()
            ):
                raise NativeWorkerUnavailable(
                    "Stage1 scoring code differs from installation lock"
                )

        super().__init__(
            [
                str(python),
                "-I",
                str(Path(__file__).with_name("score_worker.py")),
                str(call_log.resolve()),
                str(root.resolve()),
                "n06",
                str(checkpoint.resolve()),
                str(base.resolve()),
                str(calibration.resolve()),
            ],
            restart_after_failure=True,
            before_start=verify_code,
        )

    def infer(self, key: str, raw: bytes) -> bytes:
        dispatch = [key, byte_digest(raw)]
        request = canonical_bytes({"dispatch": dispatch, "input": read_object(raw)})
        with self._lock:
            if self._closed:
                raise NativeWorkerUnavailable("scoring worker is closed")
            if self.process.poll() is not None:
                self._stop_worker()
                if canonical_bytes(self._start()) != self._installation:
                    self._stop_worker()
                    raise NativeWorkerUnavailable("scoring worker installation changed")
            assert self.process.stdin and self.process.stdout
            try:
                self.process.stdin.write(request + b"\n")
                self.process.stdin.flush()
                data = self.process.stdout.readline()
            except OSError:
                self._stop_worker()
                raise
            if not data:
                self._stop_worker()
                raise NativeWorkerUnavailable("no scoring worker response")
            try:
                envelope = _unique(json.loads(data, object_pairs_hook=_Pairs))
                healthy = envelope.get("dispatch") == dispatch and envelope.keys() == {
                    "dispatch",
                    "result",
                }
            except (ValueError, RecursionError):
                healthy = False
            if not healthy:
                self._stop_worker()
            # The adapter archives these exact bytes before interpreting any pairs.
            return data


class _ForeignReply(ValueError):
    pass


def native_score_wire(
    raw: bytes,
    dispatch: str,
    physical_digest: str,
    logical_digest: str,
    task: ObjectMatchRequest,
) -> str:
    packet = _unique(json.loads(raw, object_pairs_hook=_Pairs))
    if packet.get("dispatch") != [dispatch, physical_digest]:
        raise _ForeignReply("foreign Stage1 dispatch")
    if packet.keys() == {"dispatch", "error"} and isinstance(packet["error"], str):
        raise NativeExecutionError(packet["error"])
    if packet.keys() != {"dispatch", "result"}:
        raise ValueError("invalid Stage1 result envelope")
    answers = packet["result"]
    if not isinstance(answers, _Pairs):
        raise ValueError("malformed Stage1 result")
    by_object: dict[tuple[str, int], list[tuple[int, float | int | None]]] = {
        (o.object_id, o.target_index): [] for o in task.objects
    }
    for key, answer in answers:
        pair = json.loads(key)
        if (
            not isinstance(pair, list)
            or len(pair) != 3
            or not isinstance(pair[0], str)
            or type(pair[1]) is not int
            or type(pair[2]) is not int
            or key != _pair_key(*pair)
        ):
            raise ValueError("unattributable Stage1 question identity")
        try:
            value = NativeProposition.model_validate(_unique(answer)).noul
        except ValueError:
            # A null in the untrusted wire is an explicit invalid_score, never a zero.
            value = None
        by_object.setdefault((pair[0], pair[1]), []).append((pair[2], value))
    return canonical_bytes(
        {
            "protocol_version": MATCH_VERSION,
            "image_execution_id": task.image_execution_id,
            "request_digest": logical_digest,
            "objects": [
                {
                    "object_id": name,
                    "target_index": index,
                    "scores": [
                        {"rule_index": i, "score": s}
                        for i, s in sorted(
                            scores, key=lambda row: (row[0], canonical_bytes(row[1]))
                        )
                    ],
                }
                for (name, index), scores in sorted(
                    by_object.items(), key=lambda item: (item[0][1], item[0][0])
                )
            ],
        }
    ).decode()


class Stage1ObjectMatcher:
    io_version = MATCH_VERSION

    def __init__(
        self,
        client: NativeClient,
        renderer: ObjectMatchRenderer,
        archive: PhysicalArchive,
    ):
        self.client, self.renderer, self.archive = client, renderer, archive

    async def invoke(self, request: NodeAdapterRequest) -> WireReply | AdapterFailure:
        req = revalidate(NodeAdapterRequest, request)
        task = req.logical.payload
        rendered = self.renderer.render(req.logical)
        if (
            not isinstance(task, ObjectMatchRequest)
            or req.rendered != rendered
            or req.key.stage != "n06"
            or (
                req.key.logical_request_digest,
                req.key.image_execution_id,
                req.key.deployment_digest,
            )
            != (
                rendered.logical_request_digest,
                task.image_execution_id,
                req.logical.deployment_digest,
            )
        ):
            raise ValueError("N06 score request differs from sealed dispatch")
        self.archive.put(canonical_bytes(req.logical))
        payload = rendered.text.encode()
        physical = self.archive.put(payload)
        dispatch = digest(req.key)
        response_ref = None
        response: WireReply | AdapterFailure
        try:
            raw = await asyncio.to_thread(self.client.infer, dispatch, payload)
            response_ref = self.archive.put(raw)
            try:
                wire = native_score_wire(
                    raw, dispatch, physical, rendered.logical_request_digest, task
                )
            except (ValueError, RecursionError) as exc:
                code: Literal["response_identity_mismatch", "response_invalid"] = (
                    "response_identity_mismatch"
                    if isinstance(exc, _ForeignReply)
                    else "response_invalid"
                )
                wire = ObjectScoreWireFailure(
                    protocol_version=MATCH_VERSION,
                    image_execution_id=task.image_execution_id,
                    request_digest=rendered.logical_request_digest,
                    error=code,
                ).model_dump_json()
            interpretation = self.archive.put(wire.encode())
            response = WireReply(key=req.key, raw_text=wire)
        except (ValueError, TypeError, RecursionError, OSError, RuntimeError) as exc:
            interpretation = self.archive.put(
                canonical_bytes({"protocol_version": MATCH_VERSION, "error": str(exc)})
            )
            response = AdapterFailure(
                key=req.key, failure="request_failed", retryable=False
            )
        self.archive.record_local(
            LocalModelExchange(
                origin=self.client.origin,
                key=req.key,
                request_digest=physical,
                response_digest=response_ref,
                interpretation_digest=interpretation,
            )
        )
        return response
