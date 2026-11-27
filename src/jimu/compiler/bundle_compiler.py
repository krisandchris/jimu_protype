"""The public release-to-bundle compiler. No runtime imports or execution."""

import json
from collections.abc import Mapping
from typing import cast

from pydantic import TypeAdapter, ValidationError

from jimu.contracts import (
    AssetVersionRef,
    BundleAssetLock,
    BundleCategoryCatalog,
    BundleCategoryEntry,
    BundleCompileIssue,
    BundleCompileResult,
    BundleEngineeringManifest,
    BundleQuestionCatalog,
    CanonicalType,
    ComparatorPolicyLock,
    CompiledBundle,
    CompiledRuleAST,
    CompiledRuleQuestionBinding,
    CompiledRuleSpec,
    FactFieldSchema,
    N06RankingPolicy,
    NonViolationMappingPolicy,
    ObservationScope,
    ProducerSchema,
    RuleCompileContext,
    RuleQuestionScope,
    RuleToolStep,
)
from jimu.contracts._bundle_values import PROTOCOL
from jimu.contracts._canonical import digest
from jimu.control_plane import (
    DeclarativeSnapshot,
    MappingPolicyAsset,
    QuestionDefinition,
    RankingPolicyAsset,
    RuleDefinition,
    ToolCapabilityDefinition,
    canonical_json,
    validate_declarative_snapshot,
)
from jimu.control_plane._values import declaration_input

from .n04_planner import _plan_observations, _question_catalog
from .n05_planner import _plan_tools
from .rule_ast import compile_rule_ast

__all__ = ["compile_bundle"]
_TYPE = TypeAdapter(CanonicalType)


def _blocked(issues: list[BundleCompileIssue]) -> BundleCompileResult:
    return BundleCompileResult(
        compile_status="blocked",
        bundle=None,
        errors=sorted(issues, key=lambda e: e.sort_key),
    )


def _compile_rules(
    rules: list[RuleDefinition],
    catalog: BundleQuestionCatalog,
    tools: dict[AssetVersionRef, ToolCapabilityDefinition],
) -> tuple[dict[AssetVersionRef, CompiledRuleAST], list[BundleCompileIssue]]:
    questions = {
        q.question_ref: ProducerSchema(
            producer_ref=q.question_ref,
            fields=[
                FactFieldSchema(
                    field_key=f.field_key, value_type=f.value_type, nullable=f.nullable
                )
                for f in q.output_fields
            ],
        )
        for q in catalog.entries
    }
    tool_schemas = {
        ref: ProducerSchema(
            producer_ref=ref,
            fields=[
                FactFieldSchema(
                    field_key=f.fact_key,
                    value_type=_TYPE.validate_json(canonical_json(f.data_type)),
                    nullable=f.nullable,
                )
                for f in sorted(t.output_schema, key=lambda f: f.fact_key)
            ],
        )
        for ref, t in tools.items()
    }
    compiled = {}
    issues: list[BundleCompileIssue] = []
    for rule in rules:
        scope: ObservationScope = (
            "BOTH" if len(rule.target_kinds) == 2 else rule.target_kinds[0]
        )
        context = RuleCompileContext(
            rule_ref=rule.asset_ref,
            target_scope=scope,
            questions=[questions[d.question_ref] for d in rule.question_dependencies],
            question_scopes=[
                RuleQuestionScope(
                    question_ref=d.question_ref, target_scope=d.target_scope
                )
                for d in rule.question_dependencies
            ],
            tools=[
                tool_schemas[ref]
                for ref in sorted(
                    {s.tool_ref for s in rule.tool_plan_steps},
                    key=lambda ref: ref.asset_id,
                )
            ],
            tool_plan_steps=[
                RuleToolStep(
                    step_key=s.step_key, tool_ref=s.tool_ref, tool_scope=s.tool_scope
                )
                for s in rule.tool_plan_steps
            ],
        )
        result = compile_rule_ast(canonical_json(rule.ast_definition), context)
        if result.compiled is not None:
            compiled[context.rule_ref] = result.compiled
        issues.extend(
            BundleCompileIssue(
                stage="ast",
                code=e.code,
                asset_type="rule",
                asset_id=rule.rule_id,
                version=rule.version,
                path=e.source_ast_path,
                detail=e.message,
                reference=e.rule_ref,
            )
            for e in result.errors
        )
    return compiled, issues


def compile_bundle(
    snapshot: DeclarativeSnapshot | Mapping[str, object] | str | bytes,
    *,
    engineering_manifest: BundleEngineeringManifest | None = None,
) -> BundleCompileResult:
    """Validate the release, collect diagnostics, and seal its compiled bundle."""
    wire = (
        snapshot
        if isinstance(snapshot, (str, bytes))
        else cast(dict[str, object], declaration_input(snapshot))
    )
    problems = validate_declarative_snapshot(wire)
    if problems:
        return _blocked(
            [
                BundleCompileIssue.model_validate(
                    {"stage": "declaration", **p.model_dump()}
                )
                for p in problems
            ]
        )
    declaration = DeclarativeSnapshot.model_validate(
        json.loads(wire) if isinstance(wire, (str, bytes)) else wire
    )
    release = declaration.release
    members = sorted(declaration.assets, key=lambda a: (a.asset_type, a.asset_id))
    active = set(release.active_category_ids)
    rules = sorted(
        (
            a
            for a in members
            if isinstance(a, RuleDefinition) and a.category_id in active
        ),
        key=lambda r: r.category_id,
    )
    tools = {a.asset_ref: a for a in members if isinstance(a, ToolCapabilityDefinition)}
    questions = _question_catalog(
        [a for a in members if isinstance(a, QuestionDefinition)], rules
    )
    compiled, issues = _compile_rules(rules, questions, tools)
    if engineering_manifest is not None:
        try:
            engineering_manifest = BundleEngineeringManifest.model_validate(
                engineering_manifest.model_dump()
            )
        except ValidationError as exc:
            for error in exc.errors(include_input=False):
                path = ".".join(
                    str(k) if isinstance(k, str) else "[*]" for k in error["loc"]
                )
                issues.append(
                    BundleCompileIssue(
                        stage="planning",
                        code="invalid_engineering_manifest",
                        path=f"engineering_manifest.{path}",
                        detail=error["msg"],
                        asset_id=None,
                        asset_type=None,
                        version=None,
                    )
                )
    plan, locals_by_rule, planning_issues = _plan_tools(rules, compiled, tools)
    if issues or planning_issues:
        return _blocked(issues + planning_issues)
    assert plan is not None
    indices = {q.question_ref: q.question_index for q in questions.entries}
    specs = [
        CompiledRuleSpec(
            category_id=r.category_id,
            compiled_ast=compiled[r.asset_ref],
            applicable_subject_refs=sorted(
                r.applicable_subject_refs, key=lambda s: s.asset_id
            ),
            question_bindings=[
                CompiledRuleQuestionBinding(
                    question_index=indices[d.question_ref],
                    question_ref=d.question_ref,
                    target_scope=d.target_scope,
                )
                for d in sorted(
                    r.question_dependencies, key=lambda d: d.question_ref.asset_id
                )
            ],
            tool_bindings=sorted(
                locals_by_rule.get(r.asset_ref, []), key=lambda b: b.step_key
            ),
        )
        for r in rules
    ]
    categories = [
        BundleCategoryEntry(
            category_index=i, category_id=c.category_id, rule_ref=c.rule_ref
        )
        for i, c in enumerate(sorted(release.categories, key=lambda c: c.category_id))
    ]
    ranking = next(a for a in members if isinstance(a, RankingPolicyAsset))
    mapping = next(a for a in members if isinstance(a, MappingPolicyAsset))
    payload = dict(
        bundle_id=release.scenario_id,
        compiler_version=PROTOCOL,
        source_snapshot_ref=release.asset_ref,
        engineering_manifest=engineering_manifest,
        source_assets=[
            BundleAssetLock(asset_type=a.asset_type, ref=a.asset_ref) for a in members
        ],
        active_category_ids=sorted(active),
        category_catalog=BundleCategoryCatalog(
            entries=categories, catalog_digest=digest(categories)
        ),
        rules=specs,
        n04_plan=_plan_observations(questions, specs),
        n05_plan=plan,
        ranking_policy=N06RankingPolicy.model_validate(
            ranking.model_dump(include=set(N06RankingPolicy.model_fields))
        ),
        mapping_policy=NonViolationMappingPolicy.model_validate(
            mapping.model_dump(include=set(NonViolationMappingPolicy.model_fields))
        ),
        policy_lock=ComparatorPolicyLock(
            ranking_policy_ref=release.ranking_policy_ref,
            mapping_policy_ref=release.mapping_policy_ref,
        ),
    )
    bundle = CompiledBundle.model_validate({**payload, "bundle_hash": digest(payload)})
    return BundleCompileResult(compile_status="succeeded", bundle=bundle, errors=[])
