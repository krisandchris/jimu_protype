"""Writable coordinate-protocol revisions for the mask and parking examples."""

from collections.abc import Mapping

from examples.m3_2_mask.scene import mask_release
from examples.m3_2_parking.create_release import parking_release_v2, parking_selection
from jimu.contracts import AssetVersionRef
from jimu.contracts.observation_question import ObservationQuestionV1
from jimu.contracts.wp_a1_ast import (
    ASTNode,
    BinaryExpressionNode,
    FactReferenceNode,
    LiteralNode,
    ObservationFactRef,
    UnaryExpressionNode,
)
from jimu.contracts.wp_a1_types import EnumType
from jimu.control_plane import (
    DeclarativeSnapshot,
    PromptMasterDefinition,
    QuestionDefinition,
    RuleDefinition,
    ScenarioReleaseSpec,
    seal_declaration,
)
from jimu.control_plane.assets import single_answer_question_fields
from jimu_host.stage1_trigger import SceneSelection

EXAMPLE_VERSION = "coordinate-1"
MASK = {
    "face_assessable": (
        "口鼻区域是否足以判断覆盖状态（清楚戴口罩也可判）",
        "可判",
        "不可判",
    ),
    "mask_absent": (
        "口鼻清楚裸露且未戴口罩，或口罩完整覆盖口鼻（半戴或遮挡时不确定）",
        "未戴",
        "完整覆盖",
    ),
}
PARKING = {
    "wheel_on_tactile_paving": (
        "任一车轮的地面接触点是否落在黄色盲道上",
        "位于盲道",
        "未位于盲道",
    ),
    "outside_marked_bay": (
        "停车白线完整可见时，两个车轮接地点是否均在线外",
        "均在线外",
        "未均在线外",
    ),
}


def _enum_ast(node: ASTNode, questions: Mapping[str, QuestionDefinition]) -> ASTNode:
    if isinstance(node, BinaryExpressionNode):
        return node.model_copy(
            update={
                "left": _enum_ast(node.left, questions),
                "right": _enum_ast(node.right, questions),
            }
        )
    if isinstance(node, UnaryExpressionNode):
        return node.model_copy(update={"operand": _enum_ast(node.operand, questions)})
    if not isinstance(node, FactReferenceNode):
        return node
    ref = node.declaration.fact_ref
    assert isinstance(ref, ObservationFactRef)
    question = questions[ref.field_key]
    enum = question.output_fields[0].data_type
    assert isinstance(enum, EnumType)
    observation = question.single_answer
    assert observation is not None
    left, right = node.source_path + ".left", node.source_path + ".right"
    return BinaryExpressionNode(
        node_id=node.node_id,
        source_path=node.source_path,
        node_type="binary",
        operator="eq",
        left=FactReferenceNode(
            node_id=left,
            source_path=left,
            node_type="fact_ref",
            declaration=node.declaration.model_copy(
                update={
                    "source_ast_path": left,
                    "fact_ref": ObservationFactRef(
                        source="observation",
                        question_ref=question.asset_ref,
                        field_key=ref.field_key,
                    ),
                }
            ),
        ),
        right=LiteralNode(
            node_id=right,
            source_path=right,
            node_type="literal",
            value_type=enum,
            value=observation.output[0],
        ),
    )


def _coordinate_release(
    original: DeclarativeSnapshot,
    selection: SceneSelection,
    mapping: Mapping[str, tuple[str, str, str]],
) -> tuple[DeclarativeSnapshot, SceneSelection]:
    original_question = next(
        asset for asset in original.assets if isinstance(asset, QuestionDefinition)
    )
    questions = {
        field_key: seal_declaration(
            QuestionDefinition,
            {
                "question_id": original_question.question_id + "_" + field_key,
                "version": EXAMPLE_VERSION,
                "name": field_key,
                "description": original_question.description,
                **single_answer_question_fields(
                    ObservationQuestionV1(target=target, output=[yes, no]),
                    field_key=field_key,
                ),
            },
        )
        for field_key, (target, yes, no) in mapping.items()
    }
    rules: dict[str, AssetVersionRef] = {}
    assets = list[RuleDefinition]()
    for rule in original.assets:
        if not isinstance(rule, RuleDefinition):
            continue
        original_dependencies = rule.question_dependencies
        assert len(original_dependencies) == 1
        source = original_dependencies[0]
        used = {rule.category_id} if rule.category_id in PARKING else set(MASK)
        ast = rule.ast_definition.model_copy(
            update={"root": _enum_ast(rule.ast_definition.root, questions)}
        )
        new = seal_declaration(
            RuleDefinition,
            rule.model_dump(exclude={"content_hash"})
            | {
                "version": EXAMPLE_VERSION,
                "question_dependencies": [
                    source.model_dump() | {"question_ref": questions[field].asset_ref}
                    for field in sorted(used)
                ],
                "ast_definition": ast,
            },
        )
        assets.append(new)
        rules[rule.rule_id] = new.asset_ref
    selection = SceneSelection.model_validate(
        selection.model_dump()
        | {
            "bindings": [
                entry.model_dump() | {"rule_ref": rules[entry.rule_ref.asset_id]}
                for entry in selection.bindings
            ],
        }
    )
    original_master = next(
        asset for asset in original.assets if isinstance(asset, PromptMasterDefinition)
    )
    master = seal_declaration(
        PromptMasterDefinition,
        original_master.model_dump(exclude={"content_hash"})
        | {
            "version": EXAMPLE_VERSION,
            "structured_prompt": selection.declaration(),
        },
    )
    release = seal_declaration(
        ScenarioReleaseSpec,
        original.release.model_dump(exclude={"content_hash"})
        | {
            "version": EXAMPLE_VERSION,
            "question_refs": [q.asset_ref for q in questions.values()],
            "categories": [
                category.model_dump() | {"rule_ref": rules[category.rule_ref.asset_id]}
                for category in original.release.categories
            ],
            "prompt_master_refs": [master.asset_ref],
        },
    )
    return DeclarativeSnapshot(
        release=release,
        assets=[
            *(
                item
                for item in original.assets
                if not isinstance(
                    item,
                    (
                        RuleDefinition,
                        QuestionDefinition,
                        PromptMasterDefinition,
                    ),
                )
            ),
            *assets,
            *questions.values(),
            master,
        ],
    ), selection


def mask_coordinate_release() -> tuple[DeclarativeSnapshot, SceneSelection]:
    original, selection = mask_release()
    return _coordinate_release(original, selection, MASK)


def parking_coordinate_release() -> tuple[DeclarativeSnapshot, SceneSelection]:
    original = parking_release_v2()
    return _coordinate_release(original, parking_selection(original), PARKING)
