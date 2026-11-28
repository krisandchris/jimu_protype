"""Verify a completed object-matching image against its native request and reply."""

import argparse
import json
from pathlib import Path

from jimu.contracts import (
    BoundDeployment,
    CompiledBundle,
    ImageObjectRuleResult,
    LogicalNodeRequest,
    TargetASTExecution,
)
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.control_plane import validate_declarative_snapshot
from jimu.runtime.object_matching import reconcile_scores
from jimu_host.object_matching import ObjectMatchRenderer, native_score_wire
from jimu_host.physical import LocalModelExchange, PhysicalArchive, read_object


def check(ok, detail):
    if not ok:
        raise ValueError(detail)


def verify(directory, result_path):
    bundle = CompiledBundle.model_validate_json(
        (directory / "bundle.json").read_bytes()
    )
    deployment = BoundDeployment.model_validate_json(
        (directory / "deployment.json").read_bytes()
    )
    check(
        not validate_declarative_snapshot((directory / "release.json").read_text()),
        "invalid publication",
    )
    data = result_path.read_bytes()
    result = ImageObjectRuleResult.model_validate_json(data)
    check(canonical_bytes(result) == data, "image result differs after JSON round trip")
    archive = result.archive
    obs = archive.n06
    check(
        archive.bound == deployment
        and archive.bundle_digest == bundle.bundle_hash
        and deployment.policy_lock == bundle.policy_lock,
        "deployment or policy differs from compiled bundle",
    )
    check(
        archive.plan.base.tool_plan.compiled_tool_plan_digest
        == archive.n05.summary.compiled_tool_plan_digest
        == bundle.n05_plan.compiled_tool_plan_digest
        and (
            not deployment.requires_score_tool_proof
            or archive.n05.issued_bundle == bundle
        ),
        "archived scoring tool assignments differ from the issued bundle",
    )
    check(
        obs is not None and not obs.failure_code,
        "image has no completed scoring dispatch",
    )
    task = obs.task
    semantics = {s.rule_ref: s for s in bundle.engineering_manifest.selection}
    check(
        all(
            semantics[r.rule_ref].category_id == r.category_id
            and semantics[r.rule_ref].candidate_definition == r.candidate_definition
            for r in task.rule_set
        )
        and task.category_catalog_digest == bundle.category_catalog.catalog_digest,
        "different rule catalog",
    )
    store = PhysicalArchive(directory / "physical")
    dispatches = [
        LocalModelExchange.model_validate_json(p.read_bytes())
        for p in (store.root / "native").iterdir()
    ]
    calls = [
        e
        for e in dispatches
        if e.key.stage == "n06"
        and e.key.image_execution_id == result.image_execution_id
    ]
    check(
        len(calls) == 1 and calls[0].key == obs.key,
        "invalid physical N06 call count/identity",
    )
    call = calls[0]
    logical = LogicalNodeRequest.model_validate_json(
        store.read(call.key.logical_request_digest)
    )
    check(
        logical.payload == task
        and digest(logical) == obs.key.logical_request_digest
        and logical.image.image_execution_id == result.image_execution_id,
        "wrong logical dispatch",
    )
    rendered = ObjectMatchRenderer().render(logical)
    check(
        rendered.renderer_ref
        == next(b.renderer_ref for b in deployment.bindings if b.stage == "n06"),
        "renderer differs from the installed lock",
    )
    request = store.read(call.request_digest)
    check(rendered.text.encode() == request, "physical bytes cannot be reproduced")
    physical = read_object(request)
    raw = store.read(call.response_digest)
    wire = native_score_wire(
        raw, digest(call.key), call.request_digest, digest(logical), task
    )
    check(
        wire.encode()
        == store.read(obs.raw_response_ref)
        == store.read(call.interpretation_digest),
        "projection differs from sealed wire",
    )
    check(
        reconcile_scores(wire, task, digest(logical)) == obs.objects,
        "replayed scores differ",
    )
    events = [
        json.loads(line)
        for line in (directory / "system_one.jsonl").read_text().splitlines()
    ]
    events = [e for e in events if e["image_digest"] == task.image_digest]
    check(
        [e["phase"] for e in events] == ["start", "returned"]
        and all(e["question_ids"] == sorted(physical["questions"]) for e in events),
        "native invocation count or issued question IDs differ",
    )
    ast = {}
    for receipt in archive.receipts:
        artifact = TargetASTExecution.model_validate_json(
            store.read(receipt.content_digest)
        )
        check(
            (artifact.summary.image_execution_id, artifact.summary.target_instance_id)
            == (result.image_execution_id, receipt.target_instance_id),
            "foreign AST receipt",
        )
        ast[receipt.target_instance_id] = {
            "receipt": receipt.content_digest,
            "categories": artifact.summary.category_statuses,
        }
    return dict(
        image=result.image_execution_id,
        image_digest=task.image_digest,
        origin=call.origin,
        bundle=bundle.bundle_hash,
        deployment=deployment.deployment_digest,
        rule_set_digest=task.rule_set_digest,
        policy=task.ranking_policy.model_dump(),
        rule_set=[r.model_dump() for r in task.rule_set],
        physical_request=call.request_digest,
        physical_response=call.response_digest,
        logical_request=obs.key.logical_request_digest,
        scoring_wire=obs.raw_response_ref,
        result=digest(result),
        system_one_calls=len(events) // 2,
        objects=[
            {
                "object_id": o.object_id,
                "target_index": o.target_index,
                "box": t.box,
                "rules": o.rule_set_index,
                "observations": {
                    f.fact_ref.field_key: {"status": f.status, "value": f.value}
                    for f in t.evidence
                },
                "scores": {s.category_id: s.score for s in o.raw_scores},
                "status": o.status,
                "matched_rules": [s.category_id for s in o.matched_rules]
                if o.matched_rules is not None
                else None,
                "ast": ast[o.object_id],
            }
            for t, o in zip(task.objects, obs.objects, strict=True)
        ],
        target_count=result.target_count,
        assigned_pairs=result.rule_evaluation_count,
        n05_status=archive.n05.summary.final_status,
        n05_calls=sum(e.provider_called for e in archive.n05.entries),
        comparisons=len(result.comparisons),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_directory", type=Path)
    args = parser.parse_args()
    files = sorted(args.run_directory.rglob("image-result.json"))
    check(files, "no image results")
    print(
        json.dumps(
            [verify(args.run_directory, path) for path in files],
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
