"""Serialize N04 through the production renderer on the browser's exact Bundle."""

import argparse
import asyncio
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from serve import observation_renderer

from jimu.api.prompt_previews import scene_observation_preview
from jimu.api.scenes import bundle_directory, read_bundle
from jimu.contracts import AssetVersionRef, ImageExecutionInput, WireReply
from jimu.control_plane import AssetLibrary
from jimu.runtime.adapters import AdapterRegistry, InstalledSlot
from jimu_host.physical import byte_digest
from tests.host.test_parking_observation import png
from tests.runtime.graph_host import Host


class OfflineHost(Host):
    def __init__(self, bundle, renderer, *, only_shared):
        self.renderer = renderer
        self.only_shared = only_shared
        self.payloads = []
        super().__init__(bundle)
        raw = png()
        self.image = ImageExecutionInput(
            image_execution_id="prompt-review-frame",
            image_ref="offline:png",
            content_base64=base64.b64encode(raw).decode(),
            image_input_digest=byte_digest(raw),
        )

    @property
    def revision(self):
        graph = self.bundle.engineering_manifest.graph
        return next(
            binding.renderer_ref
            for binding in graph.bindings
            if binding.stage != "n04" and binding.renderer_ref
        )

    async def select(self, request):
        reply = await super().select(request)
        if not self.only_shared:
            return reply
        matches = [
            match
            for match in reply.matched.matches
            if match.rule_ref.asset_id != "parking_boundary_review_rule"
        ]
        return reply.model_copy(
            update={
                "matched": reply.matched.model_copy(update={"matches": matches}),
            }
        )

    def install(self):
        base = super().install()
        return AdapterRegistry(
            "offline-prompt-review",
            "1",
            [
                InstalledSlot(slot.descriptor, self, self.renderer)
                if slot.descriptor.stage == "n04"
                else slot
                for slot in base.slots.values()
            ],
        )

    async def observe(self, request):
        assert request.rendered
        self.payloads.append(request.rendered.text)
        body = request.logical.payload
        rows = []
        for task in body.tasks:
            entry = body.question_catalog.entries[task.question_index]
            rows.append(
                {
                    "target_index": task.target_index,
                    "question_index": task.question_index,
                    "fields": [
                        {
                            "field_key": field.field_key,
                            "status": "known",
                            "value": field.value_type.values[0]
                            if field.value_type.kind == "enum"
                            else True,
                        }
                        for field in entry.output_fields
                    ],
                }
            )
        return WireReply(
            key=request.key,
            catalog_digest=body.question_catalog.catalog_digest,
            raw_text=json.dumps({"results": rows}),
            operations=self.operations,
        )


def capture(bundle, renderer, *, only_shared):
    host = OfflineHost(bundle, renderer, only_shared=only_shared)
    result = asyncio.run(host.run())
    assert result.execution_outcome == "evaluated", result
    assert host.payloads
    assert len(set(host.payloads)) == 1
    wire = json.loads(host.payloads[0])
    (message,) = wire["messages"]
    assert message["role"] == "user"
    parts = message["content"]
    content_types = [part["type"] for part in parts]
    assert content_types == ["image_url", "image_url", "text"]
    instruction, raw = parts[2]["text"].split("\n", 1)
    payload = json.loads(raw)
    catalog = bundle.n04_plan.question_catalog.entries
    issued = {task["question_index"] for task in payload["tasks"]}
    assert payload["questions"] == [
        entry.model_dump(mode="json")
        for entry in catalog
        if entry.question_index in issued
    ]
    assert len(issued) == (1 if only_shared else 2)
    return {
        "roles": ["user"],
        "content_types": content_types,
        "wire_instruction": instruction,
        "wire_projection": payload,
        "request_digest": byte_digest(host.payloads[0].encode()),
        "request_bytes": len(host.payloads[0].encode()),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("state", type=Path)
    args = parser.parse_args()
    library = AssetLibrary(args.state / "assets.sqlite")
    ref = AssetVersionRef.model_validate_json(
        (args.state / "identity.json").read_bytes()
    )
    (path,) = bundle_directory(library, ref).glob("*.json")
    bundle = read_bundle(path, ref)
    snapshot = library.read_release(ref).snapshot
    assert snapshot
    with TemporaryDirectory(prefix="jimu-prompt-rework-wire-") as tmp:
        renderer = observation_renderer(Path(tmp))
        full = capture(bundle, renderer, only_shared=False)
        subset = capture(bundle, renderer, only_shared=True)
    preview = scene_observation_preview(snapshot, bundle)
    assert len(preview.question_groups) == 2
    assert full["wire_instruction"] != preview.system_prompt
    survey = next(
        q
        for q in full["wire_projection"]["questions"]
        if q["question_ref"]["asset_id"] == "parking_boundary_review"
    )
    assert survey["prompt_template"]["task"] in preview.text
    assert survey["prompt_template"]["internal_only"] not in preview.text
    assert {field["description"] != "" for field in survey["output_fields"]} == {
        True,
        False,
    }
    source = "production ObservationRenderer with offline replies and zero model calls"
    print(
        json.dumps(
            {
                "source": source,
                "bundle_hash": bundle.bundle_hash,
                "preview": preview.model_dump(mode="json"),
                "both_questions_active": full,
                "one_question_active": subset,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
