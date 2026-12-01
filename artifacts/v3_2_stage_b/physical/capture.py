"""Collect physical serializer and archive evidence without calling external models."""

import asyncio
import base64
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.m3_2_parking.grounding_profile import parking_grounding
from jimu.contracts import LogicalNodeRequest, NodeAdapterRequest
from jimu.contracts.canonical import canonical_bytes, digest
from jimu_host.grounding import GroundingCodec
from jimu_host.grounding_adapter import (
    GROUND_LOAD_MANIFEST_DIGEST,
    GroundAnythingAdapter,
)
from jimu_host.physical import LocalModelExchange, PhysicalArchive, byte_digest
from jimu_host.stage1_trigger import PARKING_APPROVAL
from tests.host.test_parking_observation import (
    SAMPLE,
    OfflineChatSample,
    parking_host,
    png,
)


def write(name, data):
    Path(__file__).with_name(name).write_bytes(data)


def n03(root, protocol, version):
    lock = PARKING_APPROVAL.bindings[0]
    profile = parking_grounding(lock.subject_ref)
    codec = GroundingCodec(profile, protocol, prompt_version=version)
    output = json.loads(
        Path("examples/m3_2_parking/physical_samples/n03_parking.json").read_text()
    )["model_result"]["raw_output"]
    mock_ready = dict(
        load_manifest_digest=GROUND_LOAD_MANIFEST_DIGEST,
        model_hash=profile.model_ref.content_hash,
        parser_hash=profile.parser_ref.content_hash,
        source_revision=profile.parser_ref.version,
        decoding=profile.decoder,
        dtype="bfloat16",
    )
    calls = []

    class OfflineCapture:
        origin = "offline_sample"
        ready = mock_ready
        prompt_version = version
        comma_digest = byte_digest(
            Path("examples/m3_2_parking/ground_worker_comma.py").read_bytes()
        )

        def infer(self, key, raw):
            calls.append(raw)
            return canonical_bytes(
                {
                    "dispatch": [key, byte_digest(raw)],
                    "result": {"raw_output": output, "finish_reason": "stop"},
                }
            )

    archive = PhysicalArchive(root)
    adapter = GroundAnythingAdapter(codec, OfflineCapture(), archive)
    image = png()
    logical = LogicalNodeRequest.model_validate(
        {
            "image": dict(
                image_execution_id="controlled-n03",
                image_ref="synthetic:png",
                content_base64=base64.b64encode(image).decode(),
                image_input_digest=byte_digest(image),
            ),
            "deployment_digest": digest("controlled"),
            "role_ref": adapter.binding.implementation_ref,
            "prompts": [],
            "payload": {
                "stage": "n03",
                "matched": {
                    "matches": [
                        {"rule_ref": lock.rule_ref, "subject_refs": [lock.subject_ref]}
                    ]
                },
                "profiles": [
                    {"subject_ref": lock.subject_ref, "profile": profile.model_dump()}
                ],
            },
        }
    )
    request = NodeAdapterRequest.model_validate(
        {
            "logical": logical,
            "rendered": codec.render(logical),
            "key": dict(
                stage="n03",
                image_execution_id="controlled-n03",
                deployment_digest=logical.deployment_digest,
                attempt_id="controlled-capture",
                entry_id=None,
                tool_run_id=None,
                logical_request_digest=digest(logical),
            ),
        }
    )
    reply = asyncio.run(adapter.ground(request))
    assert reply.grounding.rows
    row = LocalModelExchange.model_validate_json(
        next((root / "native").iterdir()).read_bytes()
    )
    assert row.origin == "offline_sample" and len(calls) == 1
    raw = archive.read(row.request_digest)
    assert raw == calls[0]
    prompt = json.loads(raw)["prompt"]
    if version == "1":
        assert (
            prompt
            == "Locate all the instances that match the following categories: bicycle</c>electric bicycle."
        )
    else:
        assert prompt == "bicycle, electric bicycle"
    write(f"n03-v{version}-request.json", raw)
    write(
        f"n03-v{version}-receipt.json",
        canonical_bytes(
            {
                "archive": row,
                "binding": adapter.binding,
                "terms": profile.terms,
                "profile_digest": digest(profile),
                "controlled_worker_saw_request": True,
            }
        ),
    )


def n04(root, version):
    host, renderer = parking_host(
        root, OfflineChatSample(200, SAMPLE.read_bytes()), wire_version=version
    )
    result = asyncio.run(host.run())
    assert result.execution_outcome == "evaluated"
    archive = renderer.archive
    receipt = next((root / "dispatches").iterdir()).read_bytes()
    row = json.loads(receipt)
    assert row["origin"] == "offline_sample"
    raw = archive.read(row["request_digest"])
    write(f"n04-v{version}-request.json", raw)
    write(f"n04-v{version}-receipt.json", receipt)
    encoding = archive.encoding(row["key"]["logical_request_digest"], renderer.revision)
    write(f"n04-v{version}-encoding.json", canonical_bytes(encoding))


with TemporaryDirectory(prefix="jimu-b-physical-") as temp:
    root = Path(temp)
    for version in ("1", "2"):
        n03(root / f"n03-{version}", Path(sys.argv[1]), version)
        n04(root / f"n04-{version}", version)
