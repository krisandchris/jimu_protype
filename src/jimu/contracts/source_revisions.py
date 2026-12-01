"""D03 semantic hash preimages shared by publication and standalone graph admission."""

import hashlib
from typing import Literal

from pydantic import JsonValue

from .base import AssetVersionRef, StrictModel, TargetKind
from .canonical import canonical_bytes
from .observation_question import QuestionScope
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Identifier
from .wp_a1_ast import RuleASTDefinition, RuleToolStep
from .wp_a1_types import CanonicalType, EnumType, ObjectType


class SourceQuestionDependency(Record):
    question_ref: AssetVersionRef
    target_scope: QuestionScope
    required: bool


class SourceToolStep(Record, RuleToolStep):
    input_binding: dict[str, JsonValue]
    precondition_expression: dict[str, JsonValue] | None
    depends_on_step_keys: list[Identifier]


class RuleRevisionBody(Record):
    asset_type: Literal["rule"] = "rule"
    rule_id: Identifier
    version: Identifier
    category_id: Identifier
    target_kinds: list[TargetKind]
    applicable_subject_refs: list[AssetVersionRef]
    violation_semantics: dict[str, JsonValue]
    candidate_definition: dict[str, JsonValue]
    ast_definition: RuleASTDefinition
    question_dependencies: list[SourceQuestionDependency]
    tool_plan_steps: list[SourceToolStep]


class SourceToolOutput(Record):
    fact_key: Identifier
    data_type: CanonicalType
    description: str
    nullable: bool


class ToolRevisionBody(Record):
    asset_type: Literal["tool"] = "tool"
    tool_id: Identifier
    version: Identifier
    input_schema: dict[str, JsonValue]
    supported_scopes: list[Literal["OBJECT", "OBJECT_GROUP", "GLOBAL"]]
    output_schema: list[SourceToolOutput]
    implementation_ref: Identifier
    implementation_version: Identifier


def _layout(model: StrictModel) -> tuple[frozenset[str], frozenset[str]]:
    unordered = frozenset[str]()
    if isinstance(model, RuleRevisionBody):
        unordered = frozenset(
            {
                "target_kinds",
                "applicable_subject_refs",
                "question_dependencies",
                "tool_plan_steps",
            }
        )
    elif isinstance(model, ToolRevisionBody):
        unordered = frozenset({"supported_scopes", "output_schema"})
    elif isinstance(model, SourceToolStep):
        unordered = frozenset({"depends_on_step_keys"})
    elif isinstance(model, EnumType):
        unordered = frozenset({"values"})
    elif isinstance(model, ObjectType):
        unordered = frozenset({"fields"})
    return unordered, frozenset()


def source_revision_bytes(body: RuleRevisionBody | ToolRevisionBody) -> bytes:
    return canonical_bytes(body, _layout)


def source_revision_hash(body: RuleRevisionBody | ToolRevisionBody) -> str:
    return "sha256:" + hashlib.sha256(source_revision_bytes(body)).hexdigest()
