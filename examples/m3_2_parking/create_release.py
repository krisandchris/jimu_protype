"""Publish an inspection example with two bicycle rules and no N05 dependencies."""

from jimu.contracts import AssetVersionRef
from jimu.control_plane import (
    DeclarativeSnapshot,
    MappingPolicyAsset,
    PromptMasterDefinition,
    QuestionDefinition,
    RankingPolicyAsset,
    RuleDefinition,
    ScenarioReleaseSpec,
    SubjectDefinition,
    seal_declaration,
)
from jimu_host.stage1_trigger import RouteBinding, SceneSelection


def parking_release() -> DeclarativeSnapshot:
    version = "1"
    subject = seal_declaration(
        SubjectDefinition,
        {
            "version": version,
            "subject_id": "non_motor_vehicle",
            "subject_type": "object",
            "name": "非机动车",
            "description": "自行车或电动自行车，不含摩托车。",
        },
    )
    fields = {
        "wheel_on_tactile_paving": "至少有一个车轮与地面的接触点位于黄色盲道上。",
        "outside_marked_bay": "地面停车白线完整可见，且车辆两个车轮接地点均位于线外。",
    }
    question = seal_declaration(
        QuestionDefinition,
        {
            "version": version,
            "question_id": "parked_bicycle_geometry",
            "name": "非机动车停放位置",
            "description": "仅观察当前标记目标。",
            "observation_definition": (
                "观察该目标的车轮接地点"
                "与盲道、白色停车线的位置关系。"
            ),
            "structured_prompt": {"uncertainty": "遮挡或边界不可辨时报告 unknown。"},
            "output_fields": [
                {
                    "field_key": key,
                    "name": key,
                    "description": text,
                    "data_type": {"kind": "boolean"},
                    "required": True,
                }
                for key, text in fields.items()
            ],
        },
    )
    rules = []
    for key, text in fields.items():
        root = {
            "node_type": "fact_ref",
            "node_id": "$.root",
            "source_path": "$.root",
            "declaration": {
                "required": True,
                "source_ast_path": "$.root",
                "fact_ref": {
                    "source": "observation",
                    "field_key": key,
                    "question_ref": question.asset_ref.model_dump(),
                },
            },
        }
        rules.append(
            seal_declaration(
                RuleDefinition,
                {
                    "version": version,
                    "rule_id": "parking_" + key,
                    "category_id": key,
                    "name": text,
                    "description": "非机动车停放协议示例",
                    "target_kinds": ["OBJECT"],
                    "applicable_subject_refs": [subject.asset_ref],
                    "violation_semantics": {"when": text},
                    "candidate_definition": {"when": text},
                    "question_dependencies": [
                        {"question_ref": question.asset_ref, "target_scope": "OBJECT"}
                    ],
                    "tool_plan_steps": [],
                    "ast_definition": {"schema_version": "1.0", "root": root},
                },
            )
        )
    ranking = seal_declaration(
        RankingPolicyAsset,
        {
            "version": version,
            "policy_id": "parking_ranking",
            "top_k": 2,
            "min_candidate_score": 0.6,
            "tie_break_rule": "score_desc_category_id_asc",
            "policy_description": "停车示例排序",
        },
    )
    mapping = seal_declaration(
        MappingPolicyAsset,
        {
            "version": version,
            "policy_id": "parking_mapping",
            "mode": "score_comparison",
            "margin": 0.1,
            "empty_ranking_non_violation_threshold": 0.75,
            "policy_description": "停车示例分值映射",
        },
    )
    release = seal_declaration(
        ScenarioReleaseSpec,
        {
            "version": version,
            "scenario_id": "nonmotor_parking",
            "subject_refs": [subject.asset_ref],
            "question_refs": [question.asset_ref],
            "tool_refs": [],
            "component_refs": [],
            "prompt_master_refs": [],
            "categories": [
                {"category_id": r.category_id, "rule_ref": r.asset_ref} for r in rules
            ],
            "active_category_ids": list(fields),
            "ranking_policy_ref": ranking.asset_ref,
            "mapping_policy_ref": mapping.asset_ref,
        },
    )
    return DeclarativeSnapshot(
        release=release, assets=[subject, question, *rules, ranking, mapping]
    )


def parking_selection(base: DeclarativeSnapshot) -> SceneSelection:
    subject_id = "non_motor_vehicle"
    subjects = [
        a
        for a in base.assets
        if isinstance(a, SubjectDefinition)
        and a.subject_id == subject_id
        and a.asset_ref in base.release.subject_refs
    ]
    if len(subjects) != 1:
        raise ValueError("parking selection requires one released non_motor_vehicle")
    subject = subjects[0].asset_ref
    bindings = []
    for rule_id in ("parking_outside_marked_bay", "parking_wheel_on_tactile_paving"):
        categories = [
            c for c in base.release.categories if c.rule_ref.asset_id == rule_id
        ]
        rules = [
            a
            for a in base.assets
            if isinstance(a, RuleDefinition) and a.rule_id == rule_id
        ]
        if len(categories) != 1 or len(rules) != 1:
            raise ValueError(f"expected one released category and rule for {rule_id}")
        category, rule = categories[0], rules[0]
        if (
            category.category_id != rule.category_id
            or category.rule_ref != rule.asset_ref
            or rule.applicable_subject_refs.count(subject) != 1
        ):
            raise ValueError(
                f"parking rule, category or subject revision mismatch: {rule_id}"
            )
        bindings.append(
            RouteBinding(rule_ref=rule.asset_ref, subject_ref=subject, label=subject_id)
        )

    return stage1_selection(
        bindings,
        schema_version="parking-trigger/1",
        allowed_reasons=["threshold", "conservative_margin"],
    )


def stage1_selection(bindings, *, schema_version, allowed_reasons):
    """Lock the installed presence router, its native policy and calibration."""

    def pin(name, version, sha):
        return AssetVersionRef(
            asset_id=name, version=version, content_hash="sha256:" + sha
        )

    return SceneSelection(
        purpose="n02_selection",
        schema_version=schema_version,
        policy_ref=pin(
            "stage1-inspection-routing",
            "inspection-routing/1.0",
            "2da267f6cbedaee56597bf3f3b51e686593394b4c4a9c8eaa9db51ec434ee9c6",
        ),
        model_ref=pin(
            "stage1-trained-router",
            "attempt_1794067641121855970/best",
            "090ee95e9a1649d35854c9559bac9421b80faba3062b3b1903bd3ae8ea77eb19",
        ),
        calibration_ref=pin(
            "stage1-presence-calibration",
            "1",
            "54acee638725b0e49ddd7feeed040322a7097604a506c3122e716162f054f7af",
        ),
        allowed_reasons=allowed_reasons,
        bindings=bindings,
    )


def parking_release_v2(base: DeclarativeSnapshot | None = None) -> DeclarativeSnapshot:
    if base is None:
        base = parking_release()
    selection = parking_selection(base)
    master = seal_declaration(
        PromptMasterDefinition,
        {
            "master_id": "parking-subject-selection",
            "version": "1",
            "component_refs": [],
            "structured_prompt": selection.declaration(),
        },
    )
    data = base.release.model_dump(exclude={"content_hash"})
    release = seal_declaration(
        ScenarioReleaseSpec,
        data | {"version": "2", "prompt_master_refs": [master.asset_ref]},
    )
    return DeclarativeSnapshot(release=release, assets=[*base.assets, master])


if __name__ == "__main__":
    print(parking_release_v2().model_dump_json())
