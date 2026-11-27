"""The public release-to-bundle compiler. No runtime imports or execution."""

from collections.abc import Mapping

from pydantic import TypeAdapter, ValidationError

from jimu.contracts import (
    BUNDLE_PROTOCOL_VERSION,
    AssetVersionRef,
    BundleAssetLock,
    BundleCategoryCatalog,
    BundleCategoryEntry,
    BundleCompileIssue,
    BundleCompileResult,
    BundleEngineeringManifest,
    BundleQuestionCatalog,
    ComparatorPolicyLock,
    CompiledBundle,
    CompiledRuleAST,
    CompiledRuleQuestionBinding,
    CompiledRuleSpec,
    FactFieldSchema,
    ObservationScope,
    ProducerSchema,
    RuleCompileContext,
    RuleToolStep,
)
from jimu.contracts.canonical import digest
from jimu.control_plane import (
    PublicationInput,
    PublishedRuleV1,
    validate_declarative_snapshot,
)

from .n04_planner import _plan_observations, _question_catalog
from .n05_planner import _plan_tools
from .rule_ast import compile_rule_ast

__all__ = ["compile_bundle"]

_MANIFEST_FIELDS = TypeAdapter(dict[str, object])


def _blocked(issues: list[BundleCompileIssue]) -> BundleCompileResult:
    return BundleCompileResult(
        compile_status="blocked",
        bundle=None,
        errors=sorted(issues, key=lambda e: e.sort_key),
    )


def _read_manifest(
    value: BundleEngineeringManifest | Mapping[str, object] | None,
) -> tuple[BundleEngineeringManifest | None, list[BundleCompileIssue]]:
    if value is None:
        return None, [
            BundleCompileIssue(
                stage="planning",
                code="missing_engineering_manifest",
                path="engineering_manifest",
                detail="every compiled bundle requires a sealed engineering manifest",
                asset_id=None,
                asset_type=None,
                version=None,
            )
        ]
    try:
        if isinstance(value, (BundleEngineeringManifest, Mapping)):
            # Expand nested models before validators index fields such as blur bounds.
            value = _MANIFEST_FIELDS.dump_python(dict(value), mode="python")
        parsed = BundleEngineeringManifest.model_validate(value)
        wire = parsed.model_dump(mode="python")
        return BundleEngineeringManifest.model_validate(wire), []
    except ValidationError as exc:
        issues = []
        for error in exc.errors(include_input=False):
            path = [
                "engineering_manifest",
                *(str(k) if isinstance(k, str) else "[*]" for k in error["loc"]),
            ]
            issues.append(
                BundleCompileIssue(
                    stage="planning",
                    code="invalid_engineering_manifest",
                    path=".".join(path),
                    detail=error["msg"],
                    asset_id=None,
                    asset_type=None,
                    version=None,
                )
            )
        return None, issues


def _compile_rules(
    rules: list[PublishedRuleV1],
    catalog: BundleQuestionCatalog,
    tools: dict[AssetVersionRef, ProducerSchema],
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
    compiled = {}
    issues: list[BundleCompileIssue] = []
    for rule in rules:
        scope: ObservationScope = (
            "BOTH" if len(rule.target_kinds) == 2 else rule.target_kinds[0]
        )
        context = RuleCompileContext(
            rule_ref=rule.rule_ref,
            target_scope=scope,
            questions=[questions[d.question_ref] for d in rule.question_dependencies],
            question_scopes=rule.question_dependencies,
            tools=[
                tools[ref]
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
        result = compile_rule_ast(rule.canonical_ast(), context)
        if result.compiled is not None:
            compiled[context.rule_ref] = result.compiled
        issues.extend(
            BundleCompileIssue(
                stage="ast",
                code=e.code,
                asset_type="rule",
                asset_id=rule.rule_ref.asset_id,
                version=rule.rule_ref.version,
                path=e.source_ast_path,
                detail=e.message,
                reference=e.rule_ref,
            )
            for e in result.errors
        )
    return compiled, issues


def compile_bundle(
    snapshot: PublicationInput,
    *,
    engineering_manifest: BundleEngineeringManifest
    | Mapping[str, object]
    | None = None,
) -> BundleCompileResult:
    """Validate the release, collect diagnostics, and seal its compiled bundle."""
    read = validate_declarative_snapshot(snapshot, read_version=1)
    manifest, manifest_issues = _read_manifest(engineering_manifest)
    release = read.published_inputs
    if release is None:
        return _blocked(
            [
                BundleCompileIssue.model_validate(
                    {"stage": "declaration", **p.model_dump()}
                )
                for p in read.issues
            ]
            + manifest_issues
        )
    rules = release.rules
    tools = {t.producer_ref: t for t in release.tools}
    questions = _question_catalog(release)
    compiled, issues = _compile_rules(rules, questions, tools)
    plan, locals_by_rule, planning_issues = _plan_tools(rules, compiled, tools)
    if issues or planning_issues or manifest_issues:
        return _blocked(issues + planning_issues + manifest_issues)
    assert plan is not None and manifest is not None
    indices = {q.question_ref: q.question_index for q in questions.entries}
    specs = [
        CompiledRuleSpec(
            category_id=r.category_id,
            compiled_ast=compiled[r.rule_ref],
            applicable_subject_refs=r.applicable_subject_refs,
            question_bindings=[
                CompiledRuleQuestionBinding(
                    question_index=indices[d.question_ref],
                    question_ref=d.question_ref,
                    target_scope=d.target_scope,
                )
                for d in r.question_dependencies
            ],
            tool_bindings=sorted(
                locals_by_rule.get(r.rule_ref, []), key=lambda b: b.step_key
            ),
        )
        for r in rules
    ]
    categories = [
        BundleCategoryEntry(
            category_index=i, category_id=c.category_id, rule_ref=c.rule_ref
        )
        for i, c in enumerate(release.categories)
    ]
    payload = dict(
        bundle_id=release.source_snapshot_ref.asset_id,
        compiler_version=BUNDLE_PROTOCOL_VERSION,
        source_snapshot_ref=release.source_snapshot_ref,
        engineering_manifest=manifest,
        source_assets=[
            BundleAssetLock(asset_type=a.asset_type, ref=a.ref)
            for a in release.source_assets
        ],
        active_category_ids=release.active_category_ids,
        category_catalog=BundleCategoryCatalog(
            entries=categories, catalog_digest=digest(categories)
        ),
        rules=specs,
        n04_plan=_plan_observations(questions, specs),
        n05_plan=plan,
        ranking_policy=release.ranking_policy,
        mapping_policy=release.mapping_policy,
        policy_lock=ComparatorPolicyLock(
            ranking_policy_ref=release.ranking_policy_ref,
            mapping_policy_ref=release.mapping_policy_ref,
        ),
    )
    bundle = CompiledBundle.model_validate({**payload, "bundle_hash": digest(payload)})
    return BundleCompileResult(compile_status="succeeded", bundle=bundle, errors=[])
