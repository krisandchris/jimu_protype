"""Transport mapping for checking and saving immutable Rule draft revisions."""

from typing import Literal

from jimu.compiler.rule_ast import compile_rule_ast
from jimu.contracts import (
    AssetVersionRef,
    RuleEvaluationResult,
    RuleTargetEvaluation,
    StrictModel,
)
from jimu.contracts.wp_a1_ast import (
    FactFieldSchema,
    ObservationScope,
    ProducerSchema,
    RuleCompileContext,
    RuleCompileResult,
    RuleQuestionScope,
    RuleToolStep,
)
from jimu.control_plane import AssetLibrary
from jimu.control_plane.assets import (
    QuestionDefinition,
    RuleDefinition,
    ToolCapabilityDefinition,
)
from jimu.control_plane.hashing import seal_declaration
from jimu.control_plane.library import LibraryError
from jimu.runtime.ast_engine.trials import ObservationTrialTarget, observation_trial


class RuleDraftInput(StrictModel):
    source_ref: AssetVersionRef | None
    rule: RuleDefinition


class RuleDraftSave(StrictModel):
    draft: RuleDraftInput
    checked_ref: AssetVersionRef


def check_draft(
    body: RuleDraftInput, library: AssetLibrary
) -> tuple[RuleDefinition, RuleCompileResult]:
    rule = body.rule
    if body.source_ref is None:
        if rule.version != "1" or rule.lifecycle_status != "draft":
            raise LibraryError("invalid_initial_draft", "expected draft version 1")
        if rule.rule_id != rule.rule_id.strip() or not rule.name.strip():
            raise LibraryError("invalid_new_rule_identity", "enter a rule ID and name")
        rules = [
            row
            for row in library.capability_catalog()
            if isinstance(row, RuleDefinition)
        ]
        if any(row.rule_id == rule.rule_id for row in rules):
            raise LibraryError("rule_id_exists", "rule ID is already registered")
        if rule.category_id != rule.rule_id or any(
            row.category_id == rule.category_id for row in rules
        ):
            raise LibraryError(
                "invalid_new_rule_category",
                "the new rule must own an unused category with the same ID",
            )
    else:
        source = library.get_asset("rule", body.source_ref)
        assert isinstance(source, RuleDefinition)
        if (
            rule.rule_id != source.rule_id
            or rule.category_id != source.category_id
            or rule.version == source.version
            or rule.lifecycle_status != "draft"
        ):
            raise ValueError(
                "expected a new draft revision of the same rule and category"
            )
    rule = seal_declaration(RuleDefinition, rule.model_dump(exclude={"content_hash"}))
    for ref in rule.applicable_subject_refs:
        library.get_asset("subject", ref)

    return rule, compile_saved_rule(rule, library)


def compile_saved_rule(
    rule: RuleDefinition, library: AssetLibrary
) -> RuleCompileResult:
    questions: list[ProducerSchema] = []
    for dependency in rule.question_dependencies:
        question = library.get_asset("question", dependency.question_ref)
        assert isinstance(question, QuestionDefinition)
        questions.append(
            ProducerSchema(
                producer_ref=question.asset_ref,
                fields=[
                    FactFieldSchema(
                        field_key=f.field_key,
                        value_type=f.data_type,
                        nullable=f.nullable,
                    )
                    for f in question.output_fields
                ],
            )
        )
    tools: list[ProducerSchema] = []
    for ref in dict.fromkeys(s.tool_ref for s in rule.tool_plan_steps):
        tool = library.get_asset("tool", ref)
        assert isinstance(tool, ToolCapabilityDefinition)
        tools.append(
            ProducerSchema(
                producer_ref=ref,
                fields=[
                    FactFieldSchema(
                        field_key=f.fact_key,
                        value_type=f.data_type,
                        nullable=f.nullable,
                    )
                    for f in tool.output_schema
                ],
            )
        )
    scope: ObservationScope = (
        "BOTH" if len(rule.target_kinds) == 2 else rule.target_kinds[0]
    )
    context = RuleCompileContext(
        rule_ref=rule.asset_ref,
        target_scope=scope,
        questions=questions,
        question_scopes=[
            RuleQuestionScope(
                question_ref=d.question_ref,
                target_scope=scope if d.target_scope == "GLOBAL" else d.target_scope,
            )
            for d in rule.question_dependencies
        ],
        tools=tools,
        tool_plan_steps=[
            RuleToolStep(
                step_key=s.step_key, tool_ref=s.tool_ref, tool_scope=s.tool_scope
            )
            for s in rule.tool_plan_steps
        ],
    )
    return compile_rule_ast(rule.ast_definition, context)


def evaluate_observation_trial(
    rule: RuleDefinition,
    compiled: RuleCompileResult,
    sample: ObservationTrialTarget,
    subject_ref: AssetVersionRef,
    target_kind: Literal["OBJECT", "OBJECT_GROUP"],
) -> RuleEvaluationResult:
    if (
        compiled.compiled is None
        or subject_ref not in rule.applicable_subject_refs
        or target_kind not in rule.target_kinds
        or any(
            dep.target_scope not in (target_kind, "BOTH")
            for dep in rule.question_dependencies
        )
        or rule.tool_plan_steps
    ):
        raise ValueError(
            "target replay requires a compiled observation-only rule "
            "with compatible target scope"
        )
    return observation_trial(
        compiled.compiled,
        RuleTargetEvaluation(
            rule_ref=rule.asset_ref,
            category_id=rule.category_id,
            target_instance_id=sample.target_instance_id,
            applicable_subject_ref=subject_ref,
            target_kind=target_kind,
        ),
        sample,
    )
