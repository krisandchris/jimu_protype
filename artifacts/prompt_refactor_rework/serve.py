"""Serve an isolated, locally seeded FastAPI for the prompt review."""

import argparse
import json
import os
from pathlib import Path

import uvicorn

from examples.m3_2_parking.create_release import parking_release
from jimu.api.scenes import SceneEngineering
from jimu.api.workbench import Trial, trials
from jimu.contracts import (
    AssetVersionRef,
    BundleEngineeringManifest,
    GraphCompilationSettings,
)
from jimu.contracts.canonical import digest
from jimu.control_plane import (
    AssetLibrary,
    DeclarativeSnapshot,
    QuestionDefinition,
    RuleDefinition,
    ScenarioReleaseSpec,
    seal_declaration,
)
from jimu.control_plane.offline_gate import OfflineEvidence, OfflineRun
from jimu_host.observation_renderer import ChatSettings, ObservationRenderer
from jimu_host.physical import PhysicalArchive
from tests.bundle_samples import engineering_locks
from tests.graph_samples import graph_settings


def replace_ref(value, before, after):
    if value == before:
        return after
    if isinstance(value, list):
        return [replace_ref(item, before, after) for item in value]
    if isinstance(value, dict):
        return {key: replace_ref(item, before, after) for key, item in value.items()}
    return value


def observation_renderer(path):
    return ObservationRenderer(
        ChatSettings(model="Qwen3_5-9B", max_tokens=512),
        PhysicalArchive(path),
        raster_python=Path("/usr/bin/python3"),
    )


def engineering(snapshot, state):
    renderer = observation_renderer(state / "renderer-setup")
    locks = engineering_locks()
    graph = graph_settings(snapshot, manifest=locks).model_dump()
    for binding in graph["bindings"]:
        if binding["stage"] == "n04":
            binding["renderer_ref"] = renderer.revision.model_dump()
    data = locks.model_dump()
    data["renderer_refs"].append(renderer.revision.model_dump())
    return SceneEngineering(
        compiler_version="M3.1/2",
        engineering_manifest=BundleEngineeringManifest.model_validate(data),
        graph_settings=GraphCompilationSettings.model_validate(graph),
    )


def seed(state):
    base = parking_release()
    original = next(a for a in base.assets if isinstance(a, QuestionDefinition))
    field_key = "outside_marked_bay"
    guidance = "审核哨兵：先观察车轮下方的白线。"
    values = ['遮挡"左侧"', "横跨\n可见边界", "未见边界"]
    survey = seal_declaration(
        QuestionDefinition,
        {
            "question_id": "parking_boundary_review",
            "name": "停车线复核",
            "description": "局部边界的独立复核。",
            "version": "1",
            "observation_definition": "查看地面白线是否在接地点附近连续可见。",
            "structured_prompt": {"internal_only": "平台声明占位", "task": guidance},
            "output_fields": [
                {
                    "field_key": field_key,
                    "name": "独立边界关系",
                    "data_type": {"kind": "boolean"},
                    "required": True,
                    "description": "看到两侧接地点都落在清晰白线外时为 true。",
                },
                {
                    "field_key": "boundary_visibility",
                    "name": "边界可辨状态",
                    "data_type": {"kind": "enum", "values": values},
                    "required": False,
                    "unknown_allowed": False,
                    "description": "",
                },
            ],
        },
    )
    draft = seal_declaration(
        QuestionDefinition,
        survey.model_dump(exclude={"content_hash", "version", "lifecycle_status"})
        | {
            "version": "2",
            "lifecycle_status": "draft",
            "structured_prompt": {"internal_only": "平台声明修订", "task": guidance},
            "output_fields": [
                field.model_dump() | {"description": field.description + "核对接地点。"}
                if field.field_key == "boundary_visibility"
                else field.model_dump()
                for field in survey.output_fields
            ],
        },
    )
    prompt_only = seal_declaration(
        QuestionDefinition,
        survey.model_dump(exclude={"content_hash", "version", "lifecycle_status"})
        | {
            "version": "3",
            "lifecycle_status": "draft",
            "structured_prompt": {
                "internal_only": "平台声明占位",
                "task": "审核哨兵：再观察车轮上方的白线。",
            },
        },
    )
    rules = [asset for asset in base.assets if isinstance(asset, RuleDefinition)]
    source = next(rule for rule in rules if rule.category_id == field_key)
    body = replace_ref(
        source.model_dump(exclude={"content_hash"}),
        original.asset_ref.model_dump(),
        survey.asset_ref.model_dump(),
    )
    rebuilt = seal_declaration(
        RuleDefinition,
        body
        | {
            "rule_id": "parking_boundary_review_rule",
            "category_id": "parking_boundary_review_category",
            "name": "独立停车线复核",
        },
    )
    rules.append(rebuilt)
    release = seal_declaration(
        ScenarioReleaseSpec,
        base.release.model_dump(exclude={"content_hash"})
        | {
            "scenario_id": "prompt_review_joint",
            "metadata": {"name": "停车场 · 联合观察复核"},
            "question_refs": [original.asset_ref, survey.asset_ref],
            "categories": [
                {"category_id": rule.category_id, "rule_ref": rule.asset_ref}
                for rule in rules
            ],
            "active_category_ids": [rule.category_id for rule in rules],
        },
    )
    snapshot = DeclarativeSnapshot(
        release=release, assets=[*base.assets, survey, rebuilt]
    )
    library = AssetLibrary(state / "assets.sqlite")
    library.import_json(
        json.dumps([asset.model_dump(mode="json") for asset in snapshot.assets])
    )
    library.import_json(
        json.dumps([draft.model_dump(mode="json"), prompt_only.model_dump(mode="json")])
    )
    published = library.publish_json(release.model_dump_json())

    controls = ["true", "false"]
    labels = AssetVersionRef(
        asset_id="prompt_review_controls", version="1", content_hash=digest(controls)
    )
    runs = []
    for rule in rules:
        dep = rule.ast_definition.root.declaration.fact_ref
        assert dep.source == "observation"
        samples = []
        for expected in controls:
            (trial,) = trials(
                Trial(
                    snapshot_json=snapshot.model_dump_json(),
                    rule_ref=rule.asset_ref,
                    inputs={f"{dep.question_ref.asset_id}:{dep.field_key}": expected},
                )
            )
            assert trial.result.trace
            observed = trial.result.trace.nodes[-1].truth.value
            samples.append(
                {"sample_id": expected, "expected": expected, "observed": observed}
            )
        runs.append(
            OfflineRun(
                rule_ref=rule.asset_ref,
                dataset_ref=labels,
                minimum_precision=1,
                minimum_recall=1,
                samples=samples,
            )
        )
    (state / "evaluation.json").write_text(OfflineEvidence(runs=runs).model_dump_json())
    (state / "engineering.json").write_text(
        engineering(snapshot, state).model_dump_json()
    )
    (state / "identity.json").write_text(published.model_dump_json())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("state", type=Path)
    parser.add_argument("--port", type=int, default=18122)
    args = parser.parse_args()
    args.state.mkdir(parents=True, exist_ok=True)
    if not (args.state / "identity.json").exists():
        seed(args.state)
    os.environ["JIMU_ASSET_DB"] = str(args.state / "assets.sqlite")
    os.environ["JIMU_OFFLINE_EVIDENCE"] = str(args.state / "evaluation.json")
    os.environ["JIMU_SCENE_ENGINEERING"] = str(args.state / "engineering.json")
    uvicorn.run("jimu.api.app:app", host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
