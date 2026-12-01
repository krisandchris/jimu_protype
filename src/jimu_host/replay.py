"""Replay a recorded N04 physical dispatch without a rasterizer or a network client."""

import argparse
import asyncio
import base64
import json
from pathlib import Path

from jimu.contracts import (
    AdapterFailure,
    AssetVersionRef,
    LogicalNodeRequest,
    NodeAdapterRequest,
    PendingCallKey,
    RenderedRequest,
    WireReply,
)
from jimu.contracts.adapter_io import ObservationInput
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest

from .observation_renderer import ChatSettings
from .physical import PhysicalArchive, PhysicalExchange
from .vllm_observation import VllmObservationAdapter


class RecordedRenderer:
    def __init__(
        self,
        source: PhysicalArchive,
        output: PhysicalArchive,
        revision: AssetVersionRef,
        settings: ChatSettings,
    ) -> None:
        if source.root.resolve() == output.root.resolve():
            raise ValueError("replay output must be separate from source evidence")
        self.source, self.archive = source, output
        self.settings = revalidate(ChatSettings, settings)
        self._revision = revalidate(AssetVersionRef, revision)

    @property
    def revision(self) -> AssetVersionRef:
        return self._revision

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        logical = revalidate(LogicalNodeRequest, request)
        body = logical.payload
        if not isinstance(body, ObservationInput):
            raise ValueError("recorded renderer requires N04 input")
        logical_ref = digest(logical)
        enc = self.source.encoding(logical_ref, self.revision)
        if (enc.source_image, enc.som_svg) != (
            logical.image.image_input_digest,
            body.visual.artifact_ref,
        ):
            raise ValueError(
                "recorded source image or SoM differs from logical request"
            )
        for ref in (enc.source_image, enc.som_svg, enc.marked_png, enc.request_digest):
            self.archive.put(self.source.read(ref))
        wire = self.archive.read(enc.request_digest)
        content = json.loads(wire)
        if (
            content["model"] != self.settings.model
            or content["max_tokens"] != self.settings.max_tokens
        ):
            raise ValueError("recorded model or token budget differs")
        urls = [
            v["image_url"]["url"]
            for v in content["messages"][0]["content"]
            if v["type"] == "image_url"
        ]
        expected = [self.source.read(ref) for ref in (enc.source_image, enc.marked_png)]
        if (
            len(wire) != enc.request_bytes
            or enc.attachment_bytes != list(map(len, expected))
            or urls
            != [
                "data:image/png;base64," + base64.b64encode(blob).decode()
                for blob in expected
            ]
        ):
            raise ValueError("recorded attachments differ from encoded request")
        self.archive.save_encoding(enc)
        return RenderedRequest(
            logical_request_digest=logical_ref,
            renderer_ref=self.revision,
            text=wire.decode("utf-8"),
        )


async def replay(
    key: PendingCallKey,
    renderer: RecordedRenderer,
) -> WireReply | AdapterFailure:
    row = renderer.source.lookup(key)
    logical = LogicalNodeRequest.model_validate_json(
        renderer.source.read(key.logical_request_digest)
    )
    rendered = renderer.render(logical)
    if row.renderer_digest != renderer.revision.content_hash:
        raise ValueError("unexpected renderer revision in recorded dispatch")
    adapter = VllmObservationAdapter(renderer, renderer.source)
    return await adapter.observe(
        NodeAdapterRequest(key=key, logical=logical, rendered=rendered)
    )


def recorded_observation_revision(
    source: PhysicalArchive, row: PhysicalExchange
) -> AssetVersionRef:
    matches = []
    for version in ("1", "2"):
        ref = AssetVersionRef(
            asset_id="n04-vllm-double-png",
            version=version,
            content_hash=row.renderer_digest,
        )
        try:
            encoding = source.encoding(row.key.logical_request_digest, ref)
        except FileNotFoundError:
            continue
        if encoding.request_digest == row.request_digest:
            matches.append(ref)
    if len(matches) != 1:
        raise ValueError("expected one recorded N04 wire version for this dispatch")
    return matches[0]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--dispatch",
        type=Path,
        required=True,
        help="pending call's dispatch row in the source archive",
    )
    args = parser.parse_args()
    row = PhysicalExchange.model_validate_json(args.dispatch.read_bytes())
    source = PhysicalArchive(args.source)
    if source.lookup(row.key) != row:
        raise ValueError("dispatch not present in source archive")
    cfg = json.loads(source.read(row.request_digest))
    renderer = RecordedRenderer(
        source,
        PhysicalArchive(args.output),
        recorded_observation_revision(source, row),
        ChatSettings(model=cfg["model"], max_tokens=cfg["max_tokens"]),
    )
    reply = asyncio.run(replay(row.key, renderer))
    print(reply.model_dump_json())


if __name__ == "__main__":
    main()
