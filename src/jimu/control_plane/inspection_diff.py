"""Structured authoring differences for two exact inspection revisions."""

from typing import Literal

from jimu.contracts import AssetVersionRef, ComparatorPolicyLock, StrictModel
from jimu.contracts.snapshot_values import Digest
from jimu.contracts.wp_a1_ast import (
    ArrayLiteralNode,
    ASTNode,
    BinaryExpressionNode,
    FactReferenceNode,
    UnaryExpressionNode,
)

from ._values import TemplateObject
from .assets import (
    CategoryDeclaration,
    QuestionDependency,
    RuleDefinition,
    SubjectDefinition,
    ToolPlanStepDefinition,
)
from .evaluation_reports import MetricResult, ReleaseEvaluationLock, StoredEvaluation
from .evaluation_store import list_reports
from .library import AssetLibrary
from .scene_management import SceneDeviceAssociation
from .snapshot import ScenarioReleaseSpec


class SubjectGroundingSide(StrictModel):
    ref: AssetVersionRef
    source: Literal["declaration", "historical_profile", "missing", "unavailable"]
    profile_digest: Digest | None = None
    terms: list[str] | None = None
    subject_type: str
    parent_subject_id: str | None
    description: str

    @classmethod
    def declared(cls, asset: SubjectDefinition) -> "SubjectGroundingSide":
        return cls(
            ref=asset.asset_ref,
            source="declaration" if asset.grounding_terms is not None else "missing",
            terms=asset.grounding_terms,
            subject_type=asset.subject_type,
            parent_subject_id=asset.parent_subject_id,
            description=asset.description,
        )


class TermChange(StrictModel):
    term: str
    change: Literal["added", "removed", "moved"]
    before_index: int | None
    after_index: int | None


class SubjectDiff(StrictModel):
    before: SubjectGroundingSide
    after: SubjectGroundingSide
    terms: list[TermChange] | None

    @classmethod
    def compare(
        cls, before: SubjectGroundingSide, after: SubjectGroundingSide
    ) -> "SubjectDiff":
        if before.terms is None or after.terms is None:
            return cls(before=before, after=after, terms=None)
        left = {term: i for i, term in enumerate(before.terms)}
        right = {term: i for i, term in enumerate(after.terms)}
        left_shared = {term: i for i, term in enumerate(t for t in left if t in right)}
        right_shared = {term: i for i, term in enumerate(t for t in right if t in left)}
        changes = [
            TermChange(
                term=term,
                change="removed" if term not in right else "moved",
                before_index=index,
                after_index=right.get(term),
            )
            for term, index in left.items()
            if term not in right or left_shared[term] != right_shared[term]
        ]
        changes.extend(
            TermChange(term=term, change="added", before_index=None, after_index=index)
            for term, index in right.items()
            if term not in left
        )
        return cls(before=before, after=after, terms=changes)


class ASTChange(StrictModel):
    path: str
    before: ASTNode | None
    after: ASTNode | None


def _ast_nodes(node: ASTNode, path: str = "/root") -> dict[str, ASTNode]:
    rows = {path: node}
    if isinstance(node, BinaryExpressionNode):
        rows.update(_ast_nodes(node.left, path + "/left"))
        rows.update(_ast_nodes(node.right, path + "/right"))
    elif isinstance(node, UnaryExpressionNode):
        rows.update(_ast_nodes(node.operand, path + "/operand"))
    elif isinstance(node, ArrayLiteralNode):
        for index, item in enumerate(node.items):
            rows.update(_ast_nodes(item, f"{path}/items/{index}"))
    return rows


def _node_value(node: ASTNode | None) -> object:
    return node and node.model_dump(exclude={"left", "right", "operand", "items"})


class RuleSide(StrictModel):
    category: CategoryDeclaration
    violation_semantics: TemplateObject
    subjects: list[AssetVersionRef]
    questions: list[QuestionDependency]
    tools: list[ToolPlanStepDefinition]

    @classmethod
    def from_rule(cls, rule: RuleDefinition) -> "RuleSide":
        return cls(
            category=CategoryDeclaration(
                category_id=rule.category_id,
                name=rule.name,
                description=rule.description,
                target_kinds=rule.target_kinds,
                metadata=rule.metadata,
            ),
            violation_semantics=rule.violation_semantics,
            subjects=rule.applicable_subject_refs,
            questions=rule.question_dependencies,
            tools=rule.tool_plan_steps,
        )


class RuleEvaluationSide(StrictModel):
    report_ref: AssetVersionRef
    evidence_digest: str
    gate_status: Literal["passed", "failed"]
    metrics: list[MetricResult]

    @classmethod
    def from_report(cls, stored: StoredEvaluation) -> "RuleEvaluationSide":
        return cls(
            report_ref=stored.ref,
            evidence_digest=stored.snapshot.report.evidence_digest,
            gate_status=stored.snapshot.gate_status,
            metrics=stored.snapshot.metrics,
        )


class ComparableEvaluation(StrictModel):
    dataset_ref: AssetVersionRef
    policy_version: str
    before: RuleEvaluationSide
    after: RuleEvaluationSide


class RuleEvaluationDiff(StrictModel):
    before_reports: list[AssetVersionRef]
    after_reports: list[AssetVersionRef]
    unavailable_reports: list[AssetVersionRef]
    pairs: list[ComparableEvaluation]


def _evaluation_key(
    stored: StoredEvaluation,
) -> tuple[AssetVersionRef, str, tuple[tuple[str, str, float, bool], ...]]:
    row = stored.snapshot
    return (
        row.report.selection.dataset_ref,
        row.policy_version,
        tuple(
            sorted(
                (m.metric, m.operator, float(m.threshold), m.enabled)
                for m in row.metrics
            )
        ),
    )


def _rule_evaluation(
    library: AssetLibrary, before: AssetVersionRef, after: AssetVersionRef
) -> RuleEvaluationDiff:
    rows = list_reports(library.path, "rule")
    valid = [row for row in rows if isinstance(row, StoredEvaluation)]
    left = [row for row in valid if row.snapshot.report.selection.target_ref == before]
    right = [row for row in valid if row.snapshot.report.selection.target_ref == after]
    # Select the most recent immutable report for each shared dataset and policy.
    before_groups = {
        _evaluation_key(row): row
        for row in sorted(
            left, key=lambda row: (row.snapshot.evaluated_at, row.ref.asset_id)
        )
    }
    after_groups = {
        _evaluation_key(row): row
        for row in sorted(
            right, key=lambda row: (row.snapshot.evaluated_at, row.ref.asset_id)
        )
    }
    return RuleEvaluationDiff(
        before_reports=[row.ref for row in left],
        after_reports=[row.ref for row in right],
        unavailable_reports=[
            row.ref for row in rows if not isinstance(row, StoredEvaluation)
        ],
        pairs=[
            ComparableEvaluation(
                dataset_ref=key[0],
                policy_version=key[1],
                before=RuleEvaluationSide.from_report(row),
                after=RuleEvaluationSide.from_report(after_groups[key]),
            )
            for key, row in sorted(
                before_groups.items(),
                key=lambda item: (
                    item[0][0].asset_id,
                    item[0][0].version,
                    item[0][0].content_hash,
                    item[0][1:],
                ),
            )
            if key in after_groups
        ],
    )


class RuleDiff(StrictModel):
    before: RuleSide
    after: RuleSide
    ast_changes: list[ASTChange]
    before_unknown_tests: list[str]
    after_unknown_tests: list[str]
    before_optional_facts: list[str]
    after_optional_facts: list[str]
    evaluations: RuleEvaluationDiff

    @classmethod
    def compare(
        cls, library: AssetLibrary, before: RuleDefinition, after: RuleDefinition
    ) -> "RuleDiff":
        left = _ast_nodes(before.ast_definition.root)
        right = _ast_nodes(after.ast_definition.root)
        return cls(
            before=RuleSide.from_rule(before),
            after=RuleSide.from_rule(after),
            ast_changes=[
                ASTChange(path=path, before=left.get(path), after=right.get(path))
                for path in sorted(left.keys() | right.keys())
                if _node_value(left.get(path)) != _node_value(right.get(path))
            ],
            before_unknown_tests=_unknown_tests(left),
            after_unknown_tests=_unknown_tests(right),
            before_optional_facts=_optional_facts(left),
            after_optional_facts=_optional_facts(right),
            evaluations=_rule_evaluation(library, before.asset_ref, after.asset_ref),
        )


def _unknown_tests(nodes: dict[str, ASTNode]) -> list[str]:
    return sorted(
        path
        for path, node in nodes.items()
        if isinstance(node, UnaryExpressionNode)
        and node.operator in ("is_null", "is_not_null", "is_not_applicable")
    )


def _optional_facts(nodes: dict[str, ASTNode]) -> list[str]:
    return sorted(
        path
        for path, node in nodes.items()
        if isinstance(node, FactReferenceNode) and not node.declaration.required
    )


class ScenarioRuleChange(StrictModel):
    category_id: str
    before: AssetVersionRef | None
    after: AssetVersionRef | None
    before_enabled: bool | None
    after_enabled: bool | None


class ScenarioSide(StrictModel):
    policy_lock: ComparatorPolicyLock
    evaluation_lock: ReleaseEvaluationLock | None
    subjects: list[AssetVersionRef]
    questions: list[AssetVersionRef]
    tools: list[AssetVersionRef]
    prompt_masters: list[AssetVersionRef]
    components: list[AssetVersionRef]
    device: SceneDeviceAssociation | None
    bundles: list[Digest]


def scenario_rules(
    before: ScenarioReleaseSpec, after: ScenarioReleaseSpec
) -> list[ScenarioRuleChange]:
    left = {row.category_id: row.rule_ref for row in before.categories}
    right = {row.category_id: row.rule_ref for row in after.categories}
    return [
        ScenarioRuleChange(
            category_id=key,
            before=left.get(key),
            after=right.get(key),
            before_enabled=key in before.active_category_ids if key in left else None,
            after_enabled=key in after.active_category_ids if key in right else None,
        )
        for key in sorted(left.keys() | right.keys())
    ]
