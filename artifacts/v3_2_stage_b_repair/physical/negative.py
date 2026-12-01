import asyncio
import json
from pathlib import Path

from jimu.api.prompt_previews import scene_observation_preview
from jimu_host.vllm_observation import OfflineChatSample
from tests.host import test_parking_observation as fixture

root = Path(__file__).resolve().parent
snapshot = fixture.multi_release(invalid=True)
fixture.parking_release = lambda: snapshot
host, renderer = fixture.parking_host(
    root / "negative", OfflineChatSample(200, fixture.SAMPLE.read_bytes())
)
host.override["n02"] = lambda _, reply: reply.model_copy(
    update={
        "matched": reply.matched.model_copy(
            update={
                "matches": [
                    m
                    for m in reply.matched.matches
                    if m.rule_ref.asset_id != "review_rule_2"
                ]
            }
        )
    }
)
result = asyncio.run(host.run())
summary = result.archive.n04
preview = scene_observation_preview(snapshot, host.bundle)
assert summary.preparation_issue.code == "N04_UNMAPPED_PROMPT"
assert not list((renderer.archive.root / "dispatches").iterdir())
assert not summary.attempts and not host.calls["n04"]
payload = {
    "execution_outcome": result.execution_outcome,
    "n04_calls": host.calls["n04"],
    "prep_issue": summary.preparation_issue.model_dump(),
    "preview_diagnostics": [
        d.model_dump() for d in preview.question_groups[1].diagnostics
    ],
}
(root / "negative-diagnostic.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
)
print(json.dumps(payload, ensure_ascii=False))
