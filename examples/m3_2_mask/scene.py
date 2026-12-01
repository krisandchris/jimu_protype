"""Release a visual criterion for people; staff membership is a separate input."""

import json
from pathlib import Path

from examples.m3_2_parking.create_release import stage1_selection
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
from jimu_host.stage1_trigger import RouteBinding, RoutingApproval, SceneSelection


def _mask_ast(question):
    # If the face is unassessable or its visibility is unknown, retain UNKNOWN
    # even if the model supplies a contradictory known mask observation.
    def fact(path, key):
        return dict(
            node_id=path,
            source_path=path,
            node_type="fact_ref",
            declaration=dict(
                required=True,
                source_ast_path=path,
                fact_ref=dict(
                    source="observation", question_ref=question, field_key=key
                ),
            ),
        )

    def binary(path, op, left, right):
        return dict(
            node_id=path,
            source_path=path,
            node_type="binary",
            operator=op,
            left=left,
            right=right,
        )

    root = "$.root"
    left, right = root + ".left", root + ".right"
    negative = right + ".left"
    fallback = right + ".right"
    return {
        "schema_version": "1.0",
        "root": binary(
            root,
            "or",
            binary(
                left,
                "and",
                fact(left + ".left", "face_assessable"),
                fact(left + ".right", "mask_absent"),
            ),
            binary(
                right,
                "and",
                dict(
                    node_id=negative,
                    source_path=negative,
                    node_type="unary",
                    operator="not",
                    operand=fact(negative + ".operand", "face_assessable"),
                ),
                dict(
                    node_id=fallback,
                    source_path=fallback,
                    node_type="literal",
                    value_type={"kind": "boolean"},
                    value=None,
                ),
            ),
        ),
    }


def mask_release() -> tuple[DeclarativeSnapshot, SceneSelection]:
    subject = seal_declaration(
        SubjectDefinition,
        dict(
            subject_id="person",
            version="1",
            subject_type="object",
            name="人员",
            description="原图中可独立定位的一名人员；职业或员工身份不由图像判定。",
        ),
    )
    question = seal_declaration(
        QuestionDefinition,
        dict(
            question_id="person_mask_observation",
            version="1",
            name="逐人口鼻覆盖观测",
            description="只观察编号人员的脸部。",
            observation_definition=(
                "分别观察每个编号人员的脸部是否可判，以及是否清楚可见其未戴口罩。"
                "正确戴着口罩时脸部也可判。背对镜头、遮挡、太小、模糊或口罩半戴时不得猜测口罩状态。"
            ),
            structured_prompt={
                "uncertainty": (
                    "口鼻覆盖状态看不清或半戴时，mask_absent 应返回 unknown 和 reason。"
                )
            },
            output_fields=[
                dict(
                    field_key="face_assessable",
                    name="脸部可判",
                    description=(
                        "口鼻区域允许判断有无正确覆盖时为 true；"
                        "确认脸部不可判时为 false；无法定位时为 unknown。"
                    ),
                    data_type={"kind": "boolean"},
                    required=True,
                ),
                dict(
                    field_key="mask_absent",
                    name="可见未戴口罩",
                    description=(
                        "清楚看见口鼻裸露且未佩戴口罩为 true；"
                        "看见口罩完整覆盖口鼻为 false；"
                        "背对、遮挡、模糊或半戴为 unknown，不要用 false 代替不可判。"
                    ),
                    data_type={"kind": "boolean"},
                    required=True,
                ),
            ],
        ),
    )
    criterion = (
        "The specified person's nose and mouth are assessable and "
        "clearly bare with no mask worn."
    )
    rule = seal_declaration(
        RuleDefinition,
        dict(
            rule_id="person_visible_no_mask",
            category_id="visible_mask_absence",
            version="1",
            name="人员可见未戴口罩",
            description="合成人员视觉测试，职业适用性另行核对。",
            target_kinds=["OBJECT"],
            applicable_subject_refs=[subject.asset_ref],
            candidate_definition={"when": criterion},
            violation_semantics={"when": criterion},
            question_dependencies=[
                dict(question_ref=question.asset_ref, target_scope="OBJECT")
            ],
            tool_plan_steps=[],
            ast_definition=_mask_ast(question.asset_ref),
        ),
    )
    selection = stage1_selection(
        [
            RouteBinding(
                rule_ref=rule.asset_ref, subject_ref=subject.asset_ref, label="person"
            )
        ],
        schema_version="person-visual-trigger/1",
        allowed_reasons=["threshold"],
    )
    master = seal_declaration(
        PromptMasterDefinition,
        dict(
            master_id="person-mask-visual-selection",
            version="1",
            component_refs=[],
            structured_prompt=selection.declaration(),
        ),
    )
    rank = seal_declaration(
        RankingPolicyAsset,
        dict(
            policy_id="mask_visual_ranking",
            version="1",
            top_k=1,
            min_candidate_score=0.6,
            tie_break_rule="score_desc_category_id_asc",
            policy_description="合成人员视觉测试",
        ),
    )
    mapping = seal_declaration(
        MappingPolicyAsset,
        dict(
            policy_id="mask_visual_mapping",
            version="1",
            mode="score_comparison",
            margin=0.1,
            empty_ranking_non_violation_threshold=0.75,
            policy_description="合成人员视觉测试",
        ),
    )
    release = seal_declaration(
        ScenarioReleaseSpec,
        dict(
            scenario_id="synthetic_person_mask_visual",
            version="1",
            subject_refs=[subject.asset_ref],
            question_refs=[question.asset_ref],
            tool_refs=[],
            component_refs=[],
            prompt_master_refs=[master.asset_ref],
            categories=[dict(category_id=rule.category_id, rule_ref=rule.asset_ref)],
            active_category_ids=[rule.category_id],
            ranking_policy_ref=rank.asset_ref,
            mapping_policy_ref=mapping.asset_ref,
        ),
    )
    return DeclarativeSnapshot(
        release=release, assets=[subject, question, rule, master, rank, mapping]
    ), selection


def mask_approval():
    data = json.loads(
        (Path(__file__).parent / "reference/deployment.json").read_bytes()
    )
    return RoutingApproval(
        AssetVersionRef.model_validate(data["master_ref"]),
        tuple(RouteBinding.model_validate(row) for row in data["bindings"]),
    )
