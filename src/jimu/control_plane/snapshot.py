"""An authoring release selects exact revisions before compiler indexing."""

from typing import Annotated, Literal, TypeAlias

from pydantic import Field

from jimu.contracts import AssetVersionRef

from ._values import DeclarationModel, Identifier, VersionedDeclaration
from .assets import (
    PromptMasterDefinition,
    QuestionDefinition,
    RuleDefinition,
    SharedComponentDefinition,
    SubjectDefinition,
    ToolCapabilityDefinition,
)
from .policies import MappingPolicyAsset, RankingPolicyAsset


class CategorySelection(DeclarationModel):
    category_id: Identifier
    rule_ref: AssetVersionRef


class ScenarioReleaseSpec(VersionedDeclaration):
    id_field = "scenario_id"
    unordered_fields = frozenset(
        {
            "categories",
            "active_category_ids",
            "subject_refs",
            "question_refs",
            "tool_refs",
            "prompt_master_refs",
            "component_refs",
        }
    )
    asset_type: Literal["scenario"] = "scenario"
    scenario_id: Identifier
    categories: list[CategorySelection] = Field(min_length=1)
    active_category_ids: list[Identifier]
    subject_refs: list[AssetVersionRef]
    question_refs: list[AssetVersionRef]
    tool_refs: list[AssetVersionRef]
    ranking_policy_ref: AssetVersionRef
    mapping_policy_ref: AssetVersionRef
    prompt_master_refs: list[AssetVersionRef] = Field(default_factory=list)
    component_refs: list[AssetVersionRef] = Field(default_factory=list)


AuthoringAsset: TypeAlias = Annotated[
    SubjectDefinition
    | QuestionDefinition
    | RuleDefinition
    | ToolCapabilityDefinition
    | RankingPolicyAsset
    | MappingPolicyAsset
    | PromptMasterDefinition
    | SharedComponentDefinition,
    Field(discriminator="asset_type"),
]


class DeclarativeSnapshot(DeclarationModel):
    unordered_fields = frozenset({"assets"})
    release: ScenarioReleaseSpec
    assets: list[AuthoringAsset]
