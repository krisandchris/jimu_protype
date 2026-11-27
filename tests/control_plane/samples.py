"""Two real rules sharing a question and a tool, with exact publication locks."""

from jimu.control_plane import (
    DeclarativeSnapshot,
    MappingPolicyAsset,
    PromptMasterDefinition,
    QuestionDefinition,
    RankingPolicyAsset,
    RuleDefinition,
    ScenarioReleaseSpec,
    SharedComponentDefinition,
    SubjectDefinition,
    ToolCapabilityDefinition,
    asset_version_ref,
    seal_declaration,
)
from tests.ast_samples import BOOL, binary, definition, literal, observation, tool_fact


def revision(cls, **body):
    return seal_declaration(cls, {"version": "1.0", **body})


def sample_snapshot(
    *, tool_scopes=("GLOBAL", "OBJECT", "OBJECT_GROUP"), subject_parents=None
):
    if subject_parents is None:
        subject_parents = {"vehicle": None, "bicycle": "vehicle"}
    subjects = [
        revision(
            SubjectDefinition,
            subject_id=key,
            subject_type="object",
            name=key.title(),
            description="Road vehicle" if key == "vehicle" else "",
            parent_subject_id=parent,
        )
        for key, parent in subject_parents.items()
    ]
    question = revision(
        QuestionDefinition,
        question_id="condition",
        name="Condition",
        description="",
        observation_definition="Observe the visible condition.",
        structured_prompt={"sections": ["Observe", "Return facts"]},
        output_fields=[
            {
                "field_key": "visible",
                "name": "Visible",
                "data_type": BOOL,
                "required": True,
            },
            {
                "field_key": "state",
                "name": "State",
                "data_type": {"kind": "enum", "values": ["parked", "moving"]},
                "required": False,
            },
        ],
    )
    tool = revision(
        ToolCapabilityDefinition,
        tool_id="detection",
        name="Detector",
        description="",
        input_schema={"type": "object", "properties": {"levels": {"type": "array"}}},
        supported_scopes=list(tool_scopes),
        output_schema=[
            {"fact_key": "flag", "description": "Detected", "data_type": BOOL}
        ],
        implementation_ref="detector",
        implementation_version="1.3",
    )
    qref, tref = asset_version_ref(question), asset_version_ref(tool)
    srefs = [asset_version_ref(subject) for subject in subjects]
    rules = []
    for category, kinds, qscope in [
        ("parking", ["OBJECT", "OBJECT_GROUP"], "BOTH"),
        ("blocked", ["OBJECT"], "OBJECT"),
    ]:
        expr = binary(
            "and",
            observation("visible", producer=qref),
            tool_fact(step="detect", producer=tref),
        )
        rules.append(
            revision(
                RuleDefinition,
                rule_id="rule-" + category,
                category_id=category,
                name=category,
                description="",
                metadata={"owner": "inspection"},
                target_kinds=kinds,
                violation_semantics={"label": category},
                applicable_subject_refs=srefs,
                question_dependencies=[{"question_ref": qref, "target_scope": qscope}],
                tool_plan_steps=[
                    {
                        "step_key": "detect",
                        "tool_ref": tref,
                        "tool_scope": "GLOBAL",
                        "input_binding": {"levels": [1, 3], "enabled": True},
                        "precondition_expression": {"subject_type": "vehicle"},
                    },
                    {
                        "step_key": "measure",
                        "tool_ref": tref,
                        "tool_scope": "TARGET",
                        "input_binding": {},
                        "depends_on_step_keys": ["detect"],
                    },
                ],
                candidate_definition={"label": category},
                ast_definition=definition(binary("or", expr, literal(False))),
            )
        )
    ranking = revision(
        RankingPolicyAsset,
        policy_id="ranking",
        top_k=3,
        min_candidate_score=0.6,
        tie_break_rule="score_desc_category_id_asc",
        policy_description="ranking",
    )
    mapping = revision(
        MappingPolicyAsset,
        policy_id="mapping",
        mode="score_comparison",
        margin=0.1,
        empty_ranking_non_violation_threshold=0.75,
        policy_description="mapping",
    )
    components = [
        revision(
            SharedComponentDefinition, component_id=key, structured_prompt={"text": key}
        )
        for key in ("prefix", "format")
    ]
    crefs = [asset_version_ref(c) for c in components]
    master = revision(
        PromptMasterDefinition,
        master_id="joint",
        component_refs=crefs,
        structured_prompt={"sections": ["intro", "body"]},
    )
    release = revision(
        ScenarioReleaseSpec,
        scenario_id="street",
        subject_refs=srefs,
        question_refs=[qref],
        tool_refs=[tref],
        categories=[
            {"category_id": r.category_id, "rule_ref": asset_version_ref(r)}
            for r in rules
        ],
        active_category_ids=["parking"],
        ranking_policy_ref=asset_version_ref(ranking),
        mapping_policy_ref=asset_version_ref(mapping),
        component_refs=crefs,
        prompt_master_refs=[asset_version_ref(master)],
    )
    return DeclarativeSnapshot(
        release=release,
        assets=[
            *subjects,
            question,
            tool,
            *rules,
            ranking,
            mapping,
            *components,
            master,
        ],
    )


def asset(snapshot, identifier):
    return next(a for a in snapshot.assets if a.asset_id == identifier)


def wire_asset(data, identifier):
    return next(
        a
        for a in data["assets"]
        if any(v == identifier for k, v in a.items() if k.endswith("_id"))
    )


def revise(asset, **changes):
    data = asset.model_dump(exclude={"content_hash"}) | changes
    return seal_declaration(type(asset), data)
