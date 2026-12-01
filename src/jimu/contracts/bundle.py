"""The sealed M2.2 bundle and its cross-catalog reference invariants."""

from __future__ import annotations

import re
from typing import Literal, Self

from pydantic import Field, model_validator

from ._bundle_values import _BundleModel, ordered, question_target_kinds, target_kinds
from .base import AssetVersionRef
from .canonical import digest
from .compiled_plans import (
    CompiledN04Plan,
    CompiledN05Plan,
    CompiledRuleQuestionBinding,
    CompiledToolBinding,
    CompiledToolPlanStep,
)
from .engineering_manifest import BundleEngineeringManifest
from .graph_engineering import (
    CompactExecutionConfig,
    GraphEngineeringManifest,
    RuleSelectionSemantics,
    ToolCapabilityProjection,
)
from .observation_question import QuestionScope
from .policy_hashing import policy_content_hash
from .snapshot_values import AssetType, Digest, Identifier
from .source_revisions import (
    RuleRevisionBody,
    SourceQuestionDependency,
    SourceToolOutput,
    SourceToolStep,
    ToolRevisionBody,
    source_revision_hash,
)
from .wp_a1_ast import CompiledRuleAST
from .wp_a2_runtime import (
    BundleCategoryCatalog,
    N06RankingPolicy,
    NonViolationMappingPolicy,
)
from .wp_a3_evidence import CompiledRuleFieldDependency, CompiledRuleToolDependency
from .wp_a5_comparison import ComparatorPolicyLock


class BundleAssetLock(_BundleModel):
    asset_type: AssetType
    ref: AssetVersionRef

    @model_validator(mode="after")
    def check_ref(self) -> Self:
        if self.asset_type == "scenario" or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", self.ref.content_hash
        ):
            raise ValueError("expected an exact member revision")
        return self


class CompiledRuleSpec(_BundleModel):
    category_id: Identifier
    compiled_ast: CompiledRuleAST
    applicable_subject_refs: list[AssetVersionRef] = Field(min_length=1)
    question_bindings: list[CompiledRuleQuestionBinding]
    tool_bindings: list[CompiledToolBinding]

    @property
    def rule_ref(self) -> AssetVersionRef:
        return self.compiled_ast.rule_ref

    def observation_scope(self, question: AssetVersionRef) -> QuestionScope:
        return next(
            b.target_scope for b in self.question_bindings if b.question_ref == question
        )

    @model_validator(mode="after")
    def check_bindings(self) -> Self:
        ordered(
            (s.asset_id for s in self.applicable_subject_refs), "applicable subjects"
        )
        ordered(
            (q.question_ref.asset_id for q in self.question_bindings), "rule questions"
        )
        ordered((b.step_key for b in self.tool_bindings), "rule tool steps")
        scopes = {b.question_ref: b.target_scope for b in self.question_bindings}
        if self.compiled_ast.target_scope != "BOTH" and any(
            scope not in (self.compiled_ast.target_scope, "GLOBAL")
            for scope in scopes.values()
        ):
            raise ValueError("question scope exceeds the rule scope")
        steps = {b.step_key for b in self.tool_bindings}
        for step in self.tool_bindings:
            if not set(step.depends_on_step_keys) <= steps:
                raise ValueError("dangling rule-local predecessor")
        for binding in self.compiled_ast.bindings:
            dep = binding.dependency
            if isinstance(dep, CompiledRuleFieldDependency):
                declared = scopes.get(dep.question_ref)
                expected = (
                    self.compiled_ast.target_scope if declared == "GLOBAL" else declared
                )
                if expected != dep.target_scope:
                    raise ValueError(
                        "field dependency differs from its question binding"
                    )
            elif dep.step_key not in steps:
                raise ValueError("unbound compiled tool dependency")
        return self


def _tool_body(tool: ToolCapabilityProjection) -> ToolRevisionBody:
    return ToolRevisionBody(
        tool_id=tool.tool_ref.asset_id,
        version=tool.tool_ref.version,
        input_schema=tool.input_schema,
        supported_scopes=tool.supported_scopes,
        implementation_ref=tool.implementation_id,
        implementation_version=tool.implementation_version,
        output_schema=[
            SourceToolOutput(
                fact_key=f.field_key,
                data_type=f.value_type,
                nullable=f.nullable,
                description=f.description,
            )
            for f in tool.output_fields
        ],
    )


def _rule_body(
    rule: CompiledRuleSpec,
    selection: RuleSelectionSemantics,
    templates: dict[str, CompiledToolPlanStep],
) -> RuleRevisionBody:
    required = set(selection.required_question_refs)
    questions = [b.question_ref for b in rule.question_bindings]
    if selection.required_question_refs != [r for r in questions if r in required]:
        raise ValueError("required question locks differ from the rule bindings")
    steps = []
    for binding in rule.tool_bindings:
        template = templates[binding.template_step_id]
        steps.append(
            SourceToolStep(
                step_key=binding.step_key,
                tool_ref=template.tool_ref,
                tool_scope=template.tool_scope,
                input_binding=template.input_binding,
                precondition_expression=template.precondition_expression,
                depends_on_step_keys=binding.depends_on_step_keys,
            )
        )
    return RuleRevisionBody(
        rule_id=rule.rule_ref.asset_id,
        version=rule.rule_ref.version,
        category_id=rule.category_id,
        target_kinds=selection.target_kinds,
        applicable_subject_refs=rule.applicable_subject_refs,
        violation_semantics=selection.violation_semantics,
        candidate_definition=selection.candidate_definition,
        ast_definition=rule.compiled_ast.ast,
        tool_plan_steps=steps,
        question_dependencies=[
            SourceQuestionDependency(
                question_ref=b.question_ref,
                target_scope=b.target_scope,
                required=b.question_ref in required,
            )
            for b in rule.question_bindings
        ],
    )


class CompiledBundle(_BundleModel):
    bundle_id: Identifier
    compiler_version: Literal["M2.2/1", "M3.1/2"]
    source_snapshot_ref: AssetVersionRef
    source_assets: list[BundleAssetLock]
    engineering_manifest: GraphEngineeringManifest | BundleEngineeringManifest
    active_category_ids: list[Identifier]
    category_catalog: BundleCategoryCatalog
    rules: list[CompiledRuleSpec]
    n04_plan: CompiledN04Plan
    n05_plan: CompiledN05Plan
    ranking_policy: N06RankingPolicy
    mapping_policy: NonViolationMappingPolicy
    policy_lock: ComparatorPolicyLock
    bundle_hash: Digest

    @property
    def bundle_digest(self) -> str:
        return self.bundle_hash

    @model_validator(mode="after")
    def validate_bundle(self) -> Self:
        if self.bundle_id != self.source_snapshot_ref.asset_id or not re.fullmatch(
            r"sha256:[0-9a-f]{64}", self.source_snapshot_ref.content_hash
        ):
            raise ValueError("bundle identity differs from the release lock")
        ordered(
            ((m.asset_type, m.ref.asset_id) for m in self.source_assets),
            "input revisions",
        )
        ordered(self.active_category_ids, "active categories")
        if [r.category_id for r in self.rules] != self.active_category_ids:
            raise ValueError(
                "compiled rules must exactly cover sorted active categories"
            )
        catalog = self.category_catalog.entries
        ordered((c.category_id for c in catalog), "category catalog")
        if any(c.category_index != i for i, c in enumerate(catalog)) or (
            self.category_catalog.catalog_digest != digest(catalog)
        ):
            raise ValueError("category catalog index or digest mismatch")
        locks = {(m.asset_type, m.ref) for m in self.source_assets}
        if {c.rule_ref for c in catalog} != {r for k, r in locks if k == "rule"}:
            raise ValueError("category catalog differs from selected rule revisions")
        categories = {c.category_id: c.rule_ref for c in catalog}
        for r in self.rules:
            if categories.get(r.category_id) != r.rule_ref or any(
                ("subject", s) not in locks for s in r.applicable_subject_refs
            ):
                raise ValueError("compiled rule differs from release locks")
        for kind, policy, locked in (
            (
                "ranking_policy",
                self.ranking_policy,
                self.policy_lock.ranking_policy_ref,
            ),
            (
                "mapping_policy",
                self.mapping_policy,
                self.policy_lock.mapping_policy_ref,
            ),
        ):
            if (
                policy_content_hash(policy) != locked.content_hash
                or policy.asset_ref != locked
                or {r for k, r in locks if k == kind} != {locked}
            ):
                raise ValueError(
                    f"{kind} policy revisions differ from body or release lock"
                )
        self._validate_questions({r for k, r in locks if k == "question"})
        self._validate_tools({r for k, r in locks if k == "tool"})
        manifest = self.engineering_manifest
        if (self.compiler_version == "M3.1/2") != isinstance(
            manifest, GraphEngineeringManifest
        ) or self.n05_plan.compiler_version != self.compiler_version:
            raise ValueError(
                "engineering manifest and plans must match bundle protocol"
            )
        if isinstance(manifest, GraphEngineeringManifest):
            self._validate_graph(manifest)
        if self.bundle_hash != digest(self.model_dump(exclude={"bundle_hash"})):
            raise ValueError("bundle_hash differs from canonical payload")
        return self

    def _validate_graph(self, manifest: GraphEngineeringManifest) -> None:
        locks = {(a.asset_type, a.ref) for a in self.source_assets}
        if [(r.category_id, r.rule_ref) for r in manifest.selection] != [
            (r.category_id, r.rule_ref) for r in self.rules
        ]:
            raise ValueError("graph semantics differ from selected rules")
        for semantics, rule in zip(manifest.selection, self.rules, strict=True):
            if (
                semantics.applicable_subject_refs != rule.applicable_subject_refs
                or semantics.target_kinds
                != target_kinds(rule.compiled_ast.target_scope)
            ):
                raise ValueError(
                    "N02 rule subjects or target kinds differ from compiled rule"
                )
        if {p.subject_ref for p in manifest.graph.grounding_profiles} != {
            r for k, r in locks if k == "subject"
        }:
            raise ValueError("grounding profile coverage differs from subject locks")
        if {p.asset_ref for p in manifest.prompts} != {
            r for k, r in locks if k in ("shared_component", "prompt_master")
        }:
            raise ValueError("prompt projections differ from source locks")
        if any(
            ("shared_component", r) not in locks
            for p in manifest.prompts
            for r in p.component_refs
        ):
            raise ValueError("prompt component outside selected release")
        capabilities = {t.tool_ref: t for t in manifest.tool_capabilities}
        if capabilities.keys() != {r for k, r in locks if k == "tool"}:
            raise ValueError("incomplete tool capability projection")
        templates = {t.template_step_id: t for t in self.n05_plan.steps}
        for capability in capabilities.values():
            if (
                source_revision_hash(_tool_body(capability))
                != capability.tool_ref.content_hash
            ):
                raise ValueError(
                    "tool capability differs from source asset content hash"
                )
        for rule, selection in zip(self.rules, manifest.selection, strict=True):
            if (
                source_revision_hash(_rule_body(rule, selection, templates))
                != rule.rule_ref.content_hash
            ):
                raise ValueError("rule semantics differ from source asset content hash")
        for t in templates.values():
            if t.expected_output_fact_keys != [
                f.field_key for f in capabilities[t.tool_ref].output_fields
            ]:
                raise ValueError("tool output contract differs from plan")
        local = {
            (r.rule_ref, b.step_key): b for r in self.rules for b in r.tool_bindings
        }
        local_reads: dict[tuple[AssetVersionRef, str], set[tuple[str, ...]]] = {}
        locations: dict[tuple[str, str, str], tuple[str, str, str]] = {}
        for edge in manifest.graph.data_edges:
            child = local.get((edge.rule_ref, edge.step_key))
            parent = local.get((edge.rule_ref, edge.predecessor_step))
            if (
                not child
                or not parent
                or edge.predecessor_step not in child.depends_on_step_keys
            ):
                raise ValueError(
                    "data dependency must name an actual local predecessor"
                )
            tool = templates[parent.template_step_id].tool_ref
            fields = {
                f.field_key: f.value_type for f in capabilities[tool].output_fields
            }
            for read in edge.reads:
                if fields.get(read.fact_key) != read.value_type:
                    raise ValueError("data edge type differs from source tool output")
                key = (child.template_step_id, read.use, read.consumer_input_path)
                source = (parent.template_step_id, read.fact_key, read.use)
                local_reads.setdefault((edge.rule_ref, edge.step_key), set()).add(
                    (
                        read.use,
                        read.consumer_input_path,
                        parent.template_step_id,
                        read.fact_key,
                    )
                )
                if locations.setdefault(key, source) != source:
                    raise ValueError("conflicting reads on shared template")
        for template in templates.values():
            signatures = {
                frozenset(local_reads.get((source.rule_ref, source.step_key), set()))
                for source in template.sources
            }
            if len(signatures) != 1:
                raise ValueError("shared tool sources declare different data inputs")
        for rule in self.rules:
            for binding in rule.compiled_ast.bindings:
                d = binding.dependency
                if isinstance(d, CompiledRuleToolDependency):
                    output_fields = {
                        f.field_key: f for f in capabilities[d.tool_ref].output_fields
                    }
                    field = output_fields.get(d.fact_key)
                    if not field or (field.value_type, field.nullable) != (
                        binding.value_type,
                        binding.nullable,
                    ):
                        raise ValueError(
                            "tool capability differs from compiled fact type"
                        )

    def _validate_questions(self, locks: set[AssetVersionRef]) -> None:
        entries = {q.question_ref: q for q in self.n04_plan.question_catalog.entries}
        if entries.keys() != locks:
            raise ValueError("question catalog differs from release locks")
        manifest = self.engineering_manifest
        compact = isinstance(manifest, GraphEngineeringManifest) and isinstance(
            manifest.graph.execution_config, CompactExecutionConfig
        )
        if any(
            (q.single_answer is not None) != compact
            or ("GLOBAL" in q.target_kinds and not compact)
            for q in entries.values()
        ):
            raise ValueError(
                "question revisions do not match the selected N04 protocol"
            )
        scopes: dict[AssetVersionRef, set[str]] = {q: set() for q in locks}
        fields = {
            (ref, f.field_key): f for ref, q in entries.items() for f in q.output_fields
        }
        expected = set()
        for rule in self.rules:
            for b in rule.question_bindings:
                q = entries.get(b.question_ref)
                if q is None or q.question_index != b.question_index:
                    raise ValueError("question binding differs from the catalog index")
                scopes[b.question_ref].update(question_target_kinds(b.target_scope))
            for binding in rule.compiled_ast.bindings:
                dep = binding.dependency
                if isinstance(dep, CompiledRuleFieldDependency):
                    field = fields.get((dep.question_ref, dep.field_key))
                    if field is None or (field.value_type, field.nullable) != (
                        binding.value_type,
                        binding.nullable,
                    ):
                        raise ValueError(
                            "compiled field differs from its output schema"
                        )
                    for kind in question_target_kinds(
                        rule.observation_scope(dep.question_ref)
                    ):
                        for path in dep.source_ast_paths:
                            expected.add(
                                (
                                    dep.question_ref,
                                    dep.field_key,
                                    kind,
                                    rule.category_id,
                                    rule.rule_ref,
                                    path,
                                    dep.required,
                                )
                            )
        if any(set(q.target_kinds) != scopes[q.question_ref] for q in entries.values()):
            raise ValueError("question capability union differs from rule scopes")
        actual = {
            (
                e.question_ref,
                e.field_key,
                e.target_kind,
                s.category_id,
                s.rule_ref,
                s.source_ast_path,
                s.rule_required,
            )
            for e in self.n04_plan.entries
            for s in e.sources
        }
        if actual != expected:
            raise ValueError("N04 sources differ from compiled field dependencies")

    def _validate_tools(self, locks: set[AssetVersionRef]) -> None:
        templates = {s.template_step_id: s for s in self.n05_plan.steps}
        edges: dict[str, set[str]] = {k: set() for k in templates}
        actual = {
            (src.rule_ref, src.step_key, t.template_step_id)
            for t in templates.values()
            for src in t.sources
        }
        expected = set()
        for rule in self.rules:
            local = {b.step_key: b.template_step_id for b in rule.tool_bindings}
            for b in rule.tool_bindings:
                if b.template_step_id not in templates:
                    raise ValueError("dangling template_step_id")
                expected.add((rule.rule_ref, b.step_key, b.template_step_id))
                edges[b.template_step_id].update(
                    local[k] for k in b.depends_on_step_keys
                )
            for binding in rule.compiled_ast.bindings:
                dep = binding.dependency
                if isinstance(dep, CompiledRuleToolDependency):
                    t = templates[local[dep.step_key]]
                    if (
                        t.tool_ref != dep.tool_ref
                        or t.tool_scope != dep.target_scope
                        or dep.fact_key not in t.expected_output_fact_keys
                    ):
                        raise ValueError(
                            "compiled tool dependency differs from template"
                        )
        if actual != expected or any(
            t.tool_ref not in locks
            or set(t.dependency_template_step_ids) != edges[t.template_step_id]
            for t in templates.values()
        ):
            raise ValueError(
                "template sources, edges or tool revision differ from bindings"
            )


class BundleCompileIssue(_BundleModel):
    stage: Literal["declaration", "ast", "planning"]
    code: Identifier
    asset_type: AssetType | None
    asset_id: str | None
    version: str | None
    path: str
    detail: str
    reference: AssetVersionRef | None = None

    @property
    def sort_key(self) -> tuple[str, ...]:
        ref = self.reference
        return (
            self.stage,
            self.code,
            self.asset_type or "",
            self.asset_id or "",
            self.version or "",
            self.path,
            self.detail,
            ref.asset_id if ref else "",
            ref.version if ref else "",
            ref.content_hash if ref else "",
        )


class BundleCompileResult(_BundleModel):
    compile_status: Literal["succeeded", "blocked"]
    bundle: CompiledBundle | None
    errors: list[BundleCompileIssue]

    @model_validator(mode="after")
    def check_status(self) -> Self:
        ok = self.compile_status == "succeeded"
        if ok != (self.bundle is not None) or ok == bool(self.errors):
            raise ValueError("bundle result disagrees with diagnostics")
        if self.errors != sorted(self.errors, key=lambda e: e.sort_key):
            raise ValueError("bundle diagnostics must be sorted")
        return self
