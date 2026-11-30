"""Build attributed offline inputs and serve a fresh, isolated production API."""

import json
import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release
from jimu.api.workbench import Trial, trials
from jimu.contracts import AssetVersionRef
from jimu.contracts.canonical import digest
from jimu.control_plane import (
    AssetLibrary,
    DeclarativeSnapshot,
    QuestionDefinition,
    RuleDefinition,
    ScenarioReleaseSpec,
    seal_declaration,
)


def load(relative):
    return json.loads((ROOT / relative).read_bytes())


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def labelled(value):
    return "unknown" if value is None else "true" if value is True else "false"


def dataset(asset_id, name, source, scope, sample_truth):
    ref = AssetVersionRef(
        asset_id=asset_id, version="1", content_hash=digest(sample_truth)
    ).model_dump()
    return dict(ref=ref, name=name, source=source, scope=scope)


def run(key, ref, data, samples, field_key=None):
    body = {
        key: ref.model_dump(),
        "dataset_ref": data["ref"],
        "minimum_precision": 1,
        "minimum_recall": 1,
        "samples": samples,
    }
    if field_key is not None:
        body["field_key"] = field_key
    return body


def ast_observed(snapshot, rule_ref, fields):
    body = Trial(
        snapshot_json=snapshot.model_dump_json(),
        rule_ref=rule_ref,
        inputs={key: labelled(value) for key, value in fields.items()},
    )
    (row,) = trials(body)
    assert row.result.trace
    return row.result.trace.nodes[-1].truth.value


def replace_rule(snapshot, revision):
    release = snapshot.release
    return DeclarativeSnapshot(
        release=seal_declaration(
            ScenarioReleaseSpec,
            release.model_dump(exclude={"content_hash"})
            | {
                "categories": [
                    {
                        "category_id": revision.category_id,
                        "rule_ref": revision.asset_ref,
                    }
                ]
            },
        ),
        assets=[asset for asset in snapshot.assets if asset.asset_type != "rule"]
        + [revision],
    )


def repair_mask_snapshot(mask, rule, library):
    question = next(
        asset for asset in mask.assets if isinstance(asset, QuestionDefinition)
    )
    revised_question = seal_declaration(
        QuestionDefinition,
        question.model_dump(exclude={"version", "content_hash"}) | {"version": "2"},
    )
    old_ref = question.asset_ref.model_dump()
    new_ref = revised_question.asset_ref

    def replace_ref(value):
        if value == old_ref:
            return new_ref.model_dump()
        if isinstance(value, dict):
            return {key: replace_ref(child) for key, child in value.items()}
        if isinstance(value, list):
            return [replace_ref(child) for child in value]
        return value

    revised_rule = seal_declaration(
        RuleDefinition,
        replace_ref(rule.model_dump(exclude={"version", "content_hash"}))
        | {"version": "4"},
    )
    library.import_json(
        json.dumps([revised_question.model_dump(), revised_rule.model_dump()])
    )
    snapshot = replace_rule(mask, revised_rule)
    release = seal_declaration(
        ScenarioReleaseSpec,
        snapshot.release.model_dump(exclude={"content_hash"})
        | {"question_refs": [new_ref]},
    )
    assets = [asset for asset in snapshot.assets if asset.asset_type != "question"] + [
        revised_question
    ]
    return DeclarativeSnapshot(release=release, assets=assets), revised_rule


def main():
    path = Path(os.environ["JIMU_ASSET_DB"])
    output = path.parent
    mask = mask_release()[0]
    parking = parking_release()
    rule = next(asset for asset in mask.assets if isinstance(asset, RuleDefinition))
    variants = {
        version: seal_declaration(
            RuleDefinition,
            rule.model_dump(exclude={"version", "content_hash"})
            | {
                "version": version,
                "candidate_definition": rule.candidate_definition
                | {"reviewed_revision": version},
            },
        )
        for version in ("2", "3")
    }
    library = AssetLibrary(path)
    for snapshot, title in [(mask, "人员防护巡检"), (parking, "非机动车停放巡检")]:
        library.import_json(
            json.dumps([asset.model_dump() for asset in snapshot.assets])
        )
        release = snapshot.release
        library.publish_json(
            release.model_copy(update={"metadata": {"name": title}}).model_dump_json()
        )
    library.import_json(
        json.dumps([variant.model_dump() for variant in variants.values()])
    )

    truth_path = "examples/m3_2_mask/reference/visual_reference.json"
    visual = load(truth_path)
    fields = ("face_assessable", "mask_absent")
    truth = {
        row["region"]: dict(
            frame_sha256=frame,
            anchor=row["anchor"],
            fields={key: row[key] for key in fields},
            expected=labelled(row["mask_absent"]),
        )
        for frame, rows in visual.items()
        for row in rows
    }
    controls = {
        **truth,
        "covered-false-positive": truth["left"] | {"fields": truth["center"]["fields"]},
        "bare-false-negative": truth["center"] | {"fields": truth["left"]["fields"]},
    }
    labels = dataset(
        "mask_visual_anchor_labels",
        "口鼻可见性锚点标注集",
        truth_path,
        "两张合成图的三个人工锚点 · 以标注字段重放 WP-A1 AST",
        truth,
    )
    probes = dataset(
        "mask_observation_perturbations",
        "口鼻事实扰动对照集",
        f"{truth_path} + artifacts/fe3_review/serve.py",
        "WP-A1 AST 受控重放 · 两组注入错误观测，测量规则对输入错误的表现",
        controls,
    )

    def mask_samples(inputs, snapshot, ref):
        return [
            dict(
                sample_id=sample_id,
                expected=sample["expected"],
                observed=ast_observed(
                    snapshot,
                    ref,
                    {
                        f"person_mask_observation:{key}": value
                        for key, value in sample["fields"].items()
                    },
                ),
            )
            for sample_id, sample in sorted(inputs.items())
        ]

    passing = run(
        "rule_ref", rule.asset_ref, labels, mask_samples(truth, mask, rule.asset_ref)
    )
    v3 = variants["3"]
    failing = run(
        "rule_ref",
        v3.asset_ref,
        probes,
        mask_samples(controls, replace_rule(mask, v3), v3.asset_ref),
    )

    n04_path = "examples/m3_2_parking/physical_samples/n04_live_response.json"
    parking_truth_path = "examples/m3_2_parking/reference/parking_observations.json"
    parked = load(parking_truth_path)
    raw = load(n04_path)
    rows = json.loads(raw["choices"][0]["message"]["content"])["results"]
    assert set((row["target_index"], row["question_index"]) for row in rows) == {
        (0, 0),
        (1, 0),
    }
    assert [target["anchor"] for target in parked["targets"]] == [
        "left bicycle",
        "right bicycle",
    ]
    question = parking.release.question_refs[0]
    wheels = dataset(
        "bicycle_contact_points",
        "自行车轮接地点标注集",
        f"{parking_truth_path} + {n04_path}",
        "单张图的两个目标。问项核对 N04 历史回包，算法以同一回包重放 AST。",
        parked,
    )
    blocks = []
    parking_rules = []
    for category in parking.release.categories:
        key = category.category_id
        samples = []
        ast_samples = []
        for row in rows:
            target = parked["targets"][row["target_index"]]
            (field,) = [field for field in row["fields"] if field["field_key"] == key]
            assert field["status"] == "known" and isinstance(field["value"], bool)
            sample = dict(
                sample_id=target["anchor"],
                expected=labelled(target[key]),
                observed=labelled(field["value"]),
            )
            samples.append(sample)
            ast_samples.append(
                sample
                | {
                    "observed": ast_observed(
                        parking,
                        category.rule_ref,
                        {f"{question.asset_id}:{key}": field["value"]},
                    )
                }
            )
        blocks.append(run("question_ref", question, wheels, samples, field_key=key))
        parking_rules.append(run("rule_ref", category.rule_ref, wheels, ast_samples))

    extra = []
    if os.getenv("FE3_R3_SEED") == "1":
        repaired, v4 = repair_mask_snapshot(mask, rule, library)
        extra.append(
            run(
                "rule_ref",
                v4.asset_ref,
                labels,
                mask_samples(truth, repaired, v4.asset_ref),
            )
        )
    full_report = {"runs": [passing, failing, *parking_rules, *extra]}
    write(output / "reports.full.json", full_report)
    write(
        output / "reports.no-mask-v1.json", {"runs": [failing, *parking_rules, *extra]}
    )
    write(output / "evaluation.json", full_report)
    write(output / "datasets.json", [labels, probes, wheels])
    write(output / "block-evidence.json", blocks)
    engineering = load("tests/host/deployment_inputs/mask.engineering.json")
    write(
        output / "engineering.json",
        {
            key: engineering[key]
            for key in ("compiler_version", "engineering_manifest", "graph_settings")
        },
    )
    write(
        output / "seed-provenance.json",
        {
            "mask_labels": truth,
            "perturbations": controls,
            "parking_archive_id": raw["id"],
            "parking_views": parked,
            "parking_n04_rows": rows,
            "variant_refs": {
                key: asset.asset_ref.model_dump() for key, asset in variants.items()
            },
        },
    )
    for key, filename in {
        "JIMU_OFFLINE_EVIDENCE": "evaluation.json",
        "JIMU_EVALUATION_DATASETS": "datasets.json",
        "JIMU_BLOCK_EVIDENCE": "block-evidence.json",
        "JIMU_SCENE_ENGINEERING": "engineering.json",
    }.items():
        os.environ[key] = str(output / filename)
    uvicorn.run(
        "jimu.api.app:app", host="127.0.0.1", port=int(os.environ["JIMU_DEV_PORT"])
    )


if __name__ == "__main__":
    main()
