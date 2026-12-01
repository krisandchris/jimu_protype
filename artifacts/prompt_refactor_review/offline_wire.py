"""Serialize the existing production N04 request with an offline sample exchange."""

import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.m3_2_parking.create_release import parking_release
from jimu.api.prompt_previews import scene_observation_preview
from jimu_host.physical import PhysicalExchange
from jimu_host.vllm_observation import OfflineChatSample
from tests.host.test_parking_observation import SAMPLE, parking_host


def main():
    with TemporaryDirectory(prefix="jimu-prompt-wire-") as work:
        host, renderer = parking_host(
            Path(work), OfflineChatSample(200, SAMPLE.read_bytes())
        )
        result = asyncio.run(host.run())
        assert result.execution_outcome == "evaluated"
        archive = renderer.archive
        (path,) = (archive.root / "dispatches").iterdir()
        exchange = PhysicalExchange.model_validate_json(path.read_bytes())
        assert exchange.origin == "offline_sample"
        encoding = archive.encoding(
            exchange.key.logical_request_digest, renderer.revision
        )
        wire = json.loads(archive.read(encoding.request_digest))
        (message,) = wire["messages"]
        assert message["role"] == "user"
        parts = message["content"]
        assert [part["type"] for part in parts] == ["image_url", "image_url", "text"]
        instruction, projection_raw = parts[2]["text"].split("\n", 1)
        projection = json.loads(projection_raw)
        assert set(projection) == {"questions", "marks", "tasks", "prompt_assets"}
        assert all(
            {"question_ref", "prompt_template", "output_fields"}.issubset(question)
            for question in projection["questions"]
        )
        preview = scene_observation_preview(parking_release(), host.bundle)
        assert preview.system_prompt != instruction
        source = "actual ObservationRenderer with OfflineChatSample transport"
        print(
            json.dumps(
                {
                    "source": source,
                    "origin": exchange.origin,
                    "model": wire["model"],
                    "request_digest": exchange.request_digest,
                    "request_bytes": exchange.request_bytes,
                    "attachment_digests": exchange.attachment_digests,
                    "attachment_bytes": encoding.attachment_bytes,
                    "message_roles": [row["role"] for row in wire["messages"]],
                    "content_types": [part["type"] for part in parts],
                    "wire_instruction": instruction,
                    "wire_projection": projection,
                    "same_bundle_preview": preview.model_dump(mode="json"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
