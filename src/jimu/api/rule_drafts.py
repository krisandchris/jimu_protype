"""Transport mapping for checking and saving immutable Rule draft revisions."""

from jimu.compiler.rule_ast import compile_rule_ast
from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.wp_a1_ast import (
    FactFieldSchema,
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


class RuleDraftInput(StrictModel):
    source_ref: AssetVersionRef
    rule: RuleDefinition


class RuleDraftSave(StrictModel):
    draft: RuleDraftInput
    checked_ref: AssetVersionRef


def check_draft(
    body: RuleDraftInput, library: AssetLibrary
) -> tuple[RuleDefinition, RuleCompileResult]:
    source = library.get_asset("rule", body.source_ref)
    assert isinstance(source, RuleDefinition)
    rule = body.rule
    if (
        rule.rule_id != source.rule_id
        or rule.category_id != source.category_id
        or rule.version == source.version
        or rule.lifecycle_status != "draft"
    ):
        raise ValueError("expected a new draft revision of the same rule and category")
    rule = seal_declaration(RuleDefinition, rule.model_dump(exclude={"content_hash"}))
    for ref in rule.applicable_subject_refs:
        library.get_asset("subject", ref)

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
    context = RuleCompileContext(
        rule_ref=rule.asset_ref,
        target_scope="BOTH" if len(rule.target_kinds) == 2 else rule.target_kinds[0],
        questions=questions,
        question_scopes=[
            RuleQuestionScope(question_ref=d.question_ref, target_scope=d.target_scope)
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
    return rule, compile_rule_ast(rule.ast_definition, context)
