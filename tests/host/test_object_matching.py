"""One native joint dispatch, including physical corruption at known pairs."""

import asyncio
import base64
import json
import struct
import sys
import zlib

import pytest

from jimu.contracts import ImageExecutionInput, NodeAdapterRequest
from jimu.contracts.canonical import canonical_bytes
from jimu.runtime.object_matching import MatchImageFailure, reconcile_scores
from jimu_host.native import NativeProcess
from jimu_host.object_matching import (
    ObjectMatchRenderer,
    Stage1ObjectMatcher,
    Stage1ScoreProcess,
)
from jimu_host.physical import (
    LocalModelExchange,
    PhysicalArchive,
    byte_digest,
    read_object,
)
from tests.runtime.test_object_matching import ScoreHost, bundle, run


def png():
    def chunk(tag, body):
        return (
            struct.pack(">I", len(body))
            + tag
            + body
            + struct.pack(">I", zlib.crc32(tag + body))
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 640, 480, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(641 * 480)))
        + chunk(b"IEND", b"")
    )


@pytest.fixture(scope="module")
def issued():
    h = ScoreHost(bundle())
    data = png()
    h.image = ImageExecutionInput.model_validate(
        h.image.model_dump()
        | {
            "image_input_digest": byte_digest(data),
            "content_base64": base64.b64encode(data).decode(),
        }
    )
    assert run(h).execution_outcome == "object_rule_matching"
    original = next(r for r in h.requests if r.key.stage == "n06")
    renderer = ObjectMatchRenderer()
    return NodeAdapterRequest(
        key=original.key,
        logical=original.logical,
        rendered=renderer.render(original.logical),
    )


class LocalScorer:
    origin = "offline_sample"

    def __init__(self, mode):
        self.rows = []
        self.mode = mode

    def infer(self, key, raw):
        payload = read_object(raw)
        self.rows.append(payload)
        questions = payload["questions"]
        answers = {
            k: {"noul": float(i % 2), "latency_s": 0.2} for i, k in enumerate(questions)
        }
        first = next(iter(answers))
        if self.mode == "missing":
            del answers[first]
        if self.mode == "bad_value":
            answers[first]["noul"] = False
        if self.mode == "unknown":
            answers['["foreign",0,0]'] = answers.pop(first)
        echo = [key if self.mode != "wrong_dispatch" else "another", byte_digest(raw)]
        items = [
            json.dumps(k) + ":" + json.dumps(v) for k, v in reversed(answers.items())
        ]
        if self.mode == "duplicate":
            items.append(items[-1])
        return (
            '{"dispatch":' + json.dumps(echo) + ',"result":{' + ",".join(items) + "}}"
        ).encode()


@pytest.mark.parametrize(
    "mode,code",
    [
        ("ok", None),
        ("missing", "missing_score"),
        ("bad_value", "invalid_score"),
        ("duplicate", "duplicate_score"),
        ("wrong_dispatch", "response_identity_mismatch"),
        ("unknown", "unknown_object"),
    ],
)
def test_stage1_joint_request_anchor_scope_original_scores_and_physical_reply(
    tmp_path, issued, mode, code
):
    client = LocalScorer(mode)
    store = PhysicalArchive(tmp_path)
    task = issued.logical.payload
    reply = asyncio.run(
        Stage1ObjectMatcher(client, ObjectMatchRenderer(), store).invoke(issued)
    )
    assert len(client.rows) == 1
    physical = client.rows[0]
    assert physical["rule_set"] == [r.model_dump() for r in task.rule_set]
    assert physical["objects"] == [o.model_dump() for o in task.objects]
    assert set(physical["questions"]) == {
        canonical_bytes([o.object_id, o.target_index, i]).decode()
        for o in task.objects
        for i in o.rule_set_index
    }
    for k, q in physical["questions"].items():
        name, _, idx = json.loads(k)
        obj = next(t for t in task.objects if t.object_id == name)
        assert q["type"] == "noul" and q["region"]["box"] == [
            round(v * 1000 / (639 if n % 2 == 0 else 479))
            for n, v in enumerate(obj.box)
        ]
        assert (
            "reasoning" not in q["instructions"]
            and "min_candidate_score" not in q["instructions"]
        )
        assert (
            canonical_bytes(task.rule_set[idx].candidate_definition).decode()
            in q["instructions"]
        )
    (path,) = (tmp_path / "native").iterdir()
    exchange = LocalModelExchange.model_validate_json(path.read_bytes())
    assert exchange.key == issued.key and exchange.origin == "offline_sample"
    assert store.read(exchange.request_digest) == issued.rendered.text.encode()
    assert (
        store.read(exchange.response_digest)
        and store.read(exchange.interpretation_digest) == reply.raw_text.encode()
    )
    context = issued.key.logical_request_digest
    if mode in ("wrong_dispatch", "unknown"):
        with pytest.raises(MatchImageFailure) as err:
            reconcile_scores(reply.raw_text, task, context)
        assert err.value.code == code
    else:
        first, second = reconcile_scores(reply.raw_text, task, context)
        assert second.status == "evaluated" and [
            s.score for s in second.raw_scores
        ] == [0.0, 1.0]
        assert first.error_codes == ([code] if code else [])
        assert (first.matched_rules is None) == bool(code)


def test_stdio_transport_retains_ambiguous_bytes_and_retires_failed_worker():
    worker = """
import json,sys
print('{"revision": "1"}', flush=True)
for line in sys.stdin:
    m=json.loads(line)
    echo=json.dumps(m['dispatch'])
    if m['input'].get('fail'):
        print('{"dispatch":' + echo + ',"error":"device unavailable"}', flush=True)
    else:
        print('{"dispatch":' + echo + ',"result":{"x":1,"x":2}}', flush=True)
"""

    class Worker(Stage1ScoreProcess):
        def __init__(self):
            NativeProcess.__init__(
                self, [sys.executable, "-I", "-c", worker], restart_after_failure=True
            )

    with Worker() as client:
        original = client.process
        assert b'"x":1,"x":2' in client.infer("one", b"{}")
        assert b"device unavailable" in client.infer("two", b'{"fail":true}')
        assert original.poll() is not None
        assert b'"x":1,"x":2' in client.infer("three", b"{}")
        assert client.process.pid != original.pid and client.ready == {"revision": "1"}
