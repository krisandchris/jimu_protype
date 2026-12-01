"""Read-only V1 publication interface. Only validated releases are projected."""

from collections.abc import Mapping
from typing import TypeAlias

from pydantic import Field, JsonValue, TypeAdapter

from jimu.contracts import (
    AssetVersionRef,
    CanonicalSnapshotModel,
    CanonicalType,
    FactFieldSchema,
    N06RankingPolicy,
    NonViolationMappingPolicy,
    ProducerSchema,
    RuleASTDefinition,
    RuleToolStep,
    TargetKind,
    ToolOutputContract,
)
from jimu.contracts.observation_question import QuestionScope
from jimu.contracts.snapshot_values import AssetType

from .assets import (
    GroundingTerms,
    OutputFieldDefinition,
    PromptMasterDefinition,
    QuestionDefinition,
    RuleDefinition,
    SharedComponentDefinition,
    SubjectDefinition,
    ToolCapabilityDefinition,
    ToolCapabilityScope,
)
from .hashing import canonical_json
from .policies import MappingPolicyAsset, RankingPolicyAsset
from .snapshot import CategorySelection, DeclarativeSnapshot

PublicationInput: TypeAlias = DeclarativeSnapshot | Mapping[str, object] | str | bytes
_TYPE = TypeAdapter(CanonicalType)


class PublishedAssetRefV1(CanonicalSnapshotModel):
    asset_type: AssetType
    ref: AssetVersionRef


class PublishedFieldV1(CanonicalSnapshotModel, FactFieldSchema):
    name: str
    description: str
    required: bool
    unknown_allowed: bool
    nested_fields: list["PublishedFieldV1"]


class PublishedQuestionV1(CanonicalSnapshotModel):
    question_ref: AssetVersionRef
    observation_definition: str
    prompt_template: dict[str, JsonValue]
    output_fields: list[PublishedFieldV1]


class PublishedSubjectGroundingV1(CanonicalSnapshotModel):
    subject_ref: AssetVersionRef
    terms: GroundingTerms


class PublishedQuestionScope(CanonicalSnapshotModel):
    question_ref: AssetVersionRef
    target_scope: QuestionScope


class PublishedStepV1(CanonicalSnapshotModel, RuleToolStep):
    input_binding: dict[str, JsonValue]
    precondition_expression: dict[str, JsonValue] | None
    depends_on_step_keys: list[str]


class PublishedRuleV1(CanonicalSnapshotModel):
    rule_ref: AssetVersionRef
    category_id: str
    violation_semantics: dict[str, JsonValue]
    candidate_definition: dict[str, JsonValue]
    applicable_subject_refs: list[AssetVersionRef]
    target_kinds: list[TargetKind]
    # Older V1 publication views omitted the declaration-level required bit.
    required_question_refs: list[AssetVersionRef] | None = None
    question_dependencies: list[PublishedQuestionScope]
    tool_plan_steps: list[PublishedStepV1]
    ast_definition: RuleASTDefinition

    def canonical_ast(self) -> bytes:
        return canonical_json(self.ast_definition)


class PublishedToolContractV1(CanonicalSnapshotModel):
    tool_ref: AssetVersionRef
    implementation_id: str
    implementation_version: str
    input_schema: dict[str, JsonValue]
    supported_scopes: list[ToolCapabilityScope]
    output_fields: list[ToolOutputContract]


class PublishedPromptV1(CanonicalSnapshotModel):
    asset_ref: AssetVersionRef
    prompt: dict[str, JsonValue]
    component_refs: list[AssetVersionRef]


class PublishedSnapshotV1(CanonicalSnapshotModel):
    source_snapshot_ref: AssetVersionRef
    categories: list[CategorySelection]
    active_category_ids: list[str]
    ranking_policy_ref: AssetVersionRef
    mapping_policy_ref: AssetVersionRef
    source_assets: list[PublishedAssetRefV1]
    subject_grounding: list[PublishedSubjectGroundingV1] = Field(default_factory=list)
    questions: list[PublishedQuestionV1]
    rules: list[PublishedRuleV1]
    tool_contracts: list[PublishedToolContractV1]
    prompts: list[PublishedPromptV1]
    tools: list[ProducerSchema]
    ranking_policy: N06RankingPolicy
    mapping_policy: NonViolationMappingPolicy


def _field(field: OutputFieldDefinition) -> PublishedFieldV1:
    return PublishedFieldV1(
        field_key=field.field_key,
        name=field.name,
        description=field.description,
        value_type=_TYPE.validate_json(canonical_json(field.data_type)),
        required=field.required,
        nullable=field.nullable,
        unknown_allowed=field.unknown_allowed,
        nested_fields=[
            _field(f) for f in sorted(field.nested_fields, key=lambda f: f.field_key)
        ],
    )


def _project_release(snapshot: DeclarativeSnapshot) -> PublishedSnapshotV1:
    assets = sorted(snapshot.assets, key=lambda a: (a.asset_type, a.asset_id))
    active = set(snapshot.release.active_category_ids)
    questions = []
    rules = []
    tools = []
    tool_contracts = []
    prompts = []
    locks = []
    subject_grounding = []
    for asset in assets:
        ref = asset.asset_ref
        locks.append(PublishedAssetRefV1(asset_type=asset.asset_type, ref=ref))
        if isinstance(asset, SubjectDefinition) and asset.grounding_terms is not None:
            subject_grounding.append(
                PublishedSubjectGroundingV1(
                    subject_ref=ref, terms=asset.grounding_terms
                )
            )
        elif isinstance(asset, QuestionDefinition):
            questions.append(
                PublishedQuestionV1(
                    question_ref=ref,
                    observation_definition=asset.observation_definition,
                    prompt_template=asset.structured_prompt,
                    output_fields=[
                        _field(f)
                        for f in sorted(asset.output_fields, key=lambda f: f.field_key)
                    ],
                )
            )
        elif isinstance(asset, RuleDefinition) and asset.category_id in active:
            rules.append(
                PublishedRuleV1(
                    rule_ref=ref,
                    category_id=asset.category_id,
                    violation_semantics=asset.violation_semantics,
                    candidate_definition=asset.candidate_definition,
                    target_kinds=sorted(asset.target_kinds),
                    applicable_subject_refs=sorted(
                        asset.applicable_subject_refs, key=lambda s: s.asset_id
                    ),
                    required_question_refs=sorted(
                        (
                            d.question_ref
                            for d in asset.question_dependencies
                            if d.required
                        ),
                        key=lambda r: r.asset_id,
                    ),
                    question_dependencies=[
                        PublishedQuestionScope(
                            question_ref=d.question_ref, target_scope=d.target_scope
                        )
                        for d in sorted(
                            asset.question_dependencies,
                            key=lambda d: d.question_ref.asset_id,
                        )
                    ],
                    tool_plan_steps=[
                        PublishedStepV1.model_validate(
                            s.model_dump()
                            | {"depends_on_step_keys": sorted(s.depends_on_step_keys)}
                        )
                        for s in sorted(asset.tool_plan_steps, key=lambda s: s.step_key)
                    ],
                    ast_definition=asset.ast_definition,
                )
            )
        elif isinstance(asset, ToolCapabilityDefinition):
            tools.append(
                ProducerSchema(
                    producer_ref=ref,
                    fields=[
                        FactFieldSchema(
                            field_key=f.fact_key,
                            value_type=_TYPE.validate_json(canonical_json(f.data_type)),
                            nullable=f.nullable,
                        )
                        for f in sorted(asset.output_schema, key=lambda f: f.fact_key)
                    ],
                )
            )
            tool_contracts.append(
                PublishedToolContractV1(
                    tool_ref=ref,
                    implementation_id=asset.implementation_ref,
                    implementation_version=asset.implementation_version,
                    input_schema=asset.input_schema,
                    supported_scopes=sorted(asset.supported_scopes),
                    output_fields=[
                        ToolOutputContract(
                            description=f.description, **field.model_dump()
                        )
                        for f, field in zip(
                            sorted(asset.output_schema, key=lambda f: f.fact_key),
                            tools[-1].fields,
                            strict=True,
                        )
                    ],
                )
            )
        elif isinstance(asset, (PromptMasterDefinition, SharedComponentDefinition)):
            prompts.append(
                PublishedPromptV1(
                    asset_ref=ref,
                    prompt=asset.structured_prompt,
                    component_refs=asset.component_refs
                    if isinstance(asset, PromptMasterDefinition)
                    else [],
                )
            )
    ranking = next(a for a in assets if isinstance(a, RankingPolicyAsset))
    mapping = next(a for a in assets if isinstance(a, MappingPolicyAsset))
    return PublishedSnapshotV1(
        source_snapshot_ref=snapshot.release.asset_ref,
        categories=sorted(snapshot.release.categories, key=lambda c: c.category_id),
        active_category_ids=sorted(active),
        ranking_policy_ref=snapshot.release.ranking_policy_ref,
        mapping_policy_ref=snapshot.release.mapping_policy_ref,
        source_assets=locks,
        subject_grounding=subject_grounding,
        questions=questions,
        rules=sorted(rules, key=lambda r: r.category_id),
        tools=tools,
        tool_contracts=tool_contracts,
        prompts=sorted(prompts, key=lambda p: p.asset_ref.asset_id),
        ranking_policy=N06RankingPolicy.model_validate(
            ranking.model_dump(include=set(N06RankingPolicy.model_fields))
        ),
        mapping_policy=NonViolationMappingPolicy.model_validate(
            mapping.model_dump(include=set(NonViolationMappingPolicy.model_fields))
        ),
    )
