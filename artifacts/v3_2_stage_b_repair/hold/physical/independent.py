import asyncio
import json
from dataclasses import replace
from pathlib import Path

from examples.m3_2_parking.create_release import parking_release
from jimu.control_plane import DeclarativeSnapshot, QuestionDefinition, RuleDefinition, ScenarioReleaseSpec, seal_declaration
from jimu.runtime.adapters import AdapterRegistry
from jimu.runtime.bindings import bind_deployment
from jimu_host.physical import PhysicalExchange
from jimu_host.replay import recorded_observation_revision
from jimu_host.vllm_observation import OfflineChatSample
from tests.host import test_parking_observation as fixture
from tests.graph_samples import pin


def authored(template, model, **changes):
    return seal_declaration(model, template.model_dump(exclude={"content_hash"}) | changes)


def multi_release():
    base = parking_release()
    original = next(a for a in base.assets if a.asset_type == "question")
    rule = next(a for a in base.assets if a.asset_type == "rule")
    questions = [
        authored(original, QuestionDefinition,
                 question_id="review_question_" + suffix,
                 observation_definition="Observe wheel position " + suffix,
                 structured_prompt={
                     "inspection_criteria": "REQUIRED: discard painted seams as false boundaries " + suffix,
                     "text": "REQUIRED: distinguish cable shadows from boundary paint " + suffix,
                     "instruction": "Known instruction " + suffix,
                     "editor_notes": "PLATFORM-ONLY: release review queue " + suffix,
                 })
        for suffix in ("a", "b", "z")
    ]
    rules = []
    for i, question in enumerate(questions):
        ref = question.asset_ref.model_dump()
        ast = rule.ast_definition.model_dump()
        ast["root"]["declaration"]["fact_ref"]["question_ref"] = ref
        rules.append(authored(
            rule, RuleDefinition, rule_id=f"review_rule_{i}", category_id=f"review_category_{i}",
            question_dependencies=[{"question_ref": ref, "target_scope": "OBJECT"}], ast_definition=ast,
        ))
    release = authored(
        base.release, ScenarioReleaseSpec,
        question_refs=[q.asset_ref for q in questions],
        categories=[{"category_id": r.category_id, "rule_ref": r.asset_ref} for r in rules],
        active_category_ids=[r.category_id for r in rules],
    )
    return DeclarativeSnapshot(release=release, assets=[
        *[a for a in base.assets if a.asset_type not in ("question", "rule")], *questions, *rules
    ])


def capture_n04(root, version):
    sample = json.loads(fixture.SAMPLE.read_bytes())
    message = sample["choices"][0]["message"]
    old = json.loads(message["content"])
    old["results"] = [dict(row, question_index=i) for row in old["results"] for i in (0, 1)]
    message["content"] = json.dumps(old)
    host, renderer = fixture.parking_host(root / ("multi-" + version), OfflineChatSample(200, json.dumps(sample).encode()), wire_version=version)
    host.override["n02"] = lambda _, reply: reply.model_copy(
        update={"matched": reply.matched.model_copy(update={
            "matches": [m for m in reply.matched.matches if m.rule_ref.asset_id != "review_rule_2"]
        })}
    )
    result = asyncio.run(host.run())
    print("outcome", version, result.execution_outcome)
    one, = (renderer.archive.root / "dispatches").iterdir()
    row = PhysicalExchange.model_validate_json(one.read_bytes())
    assert recorded_observation_revision(renderer.archive, row) == renderer.revision
    wire = renderer.archive.read(row.request_digest)
    (root / ("multi-v" + version + "-wire.json")).write_bytes(wire)
    projection = json.loads(json.loads(wire)["messages"][0]["content"][-1]["text"].split("\n", 1)[1])
    assert [q["question_index"] for q in projection["questions"]] == [0, 1]
    assert len(projection["tasks"]) == 4
    for q in projection["questions"]:
        print(version, q["question_index"], json.dumps(q, ensure_ascii=False))
    stage = "n04"
    slot = host.registry.slots[(stage, stage)]
    other = pin("alternate_renderer", "2" if version == "1" else "1")
    wrong = slot.descriptor.model_copy(update={"renderer_ref": other})
    altered = AdapterRegistry("offline-parking", "1", [
        replace(s, descriptor=wrong) if s is slot else s for s in host.registry.slots.values()
    ])
    rejected = bind_deployment(host.bundle, expected_bundle_digest=host.bundle.bundle_hash,
                               policy_lock=host.bundle.policy_lock, registry=altered)
    assert not hasattr(rejected, "deployment_digest")
    print("wrong renderer admission", rejected)


if __name__ == "__main__":
    root = Path(__file__).parent
    fixture.parking_release = multi_release
    for ver in ("1", "2"):
        capture_n04(root, ver)
