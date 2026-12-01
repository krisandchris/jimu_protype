"""The public release-to-bundle compiler. No runtime imports or execution."""

from collections.abc import Mapping
from typing import Literal

from pydantic import ValidationError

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
    CompiledN05Plan,
    CompiledRuleAST,
    CompiledRuleQuestionBinding,
    CompiledRuleSpec,
    FactFieldSchema,
    GraphCompilationSettings,
    GraphEngineeringManifest,
    ObservationScope,
    ProducerSchema,
    RuleCompileContext,
    RuleQuestionScope,
    RuleToolStep,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.graph_engineering import CompactExecutionConfig
from jimu.control_plane import (
    PublicationInput,
    PublishedRuleV1,
    PublishedSnapshotV1,
    validate_declarative_snapshot,
)

from .n04_planner import _plan_observations, _question_catalog
from .n05_planner import _plan_tools
from .rule_ast import compile_rule_ast

__all__ = ["compile_bundle"]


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
        parsed = revalidate(BundleEngineeringManifest, value)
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
    except ValueError as exc:
        return None, [
            BundleCompileIssue(
                stage="planning",
                code="invalid_engineering_manifest",
                path="engineering_manifest",
                detail=str(exc),
                asset_id=None,
                asset_type=None,
                version=None,
            )
        ]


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
            question_scopes=[
                RuleQuestionScope(
                    question_ref=d.question_ref,
                    target_scope=scope
                    if d.target_scope == "GLOBAL"
                    else d.target_scope,
                )
                for d in rule.question_dependencies
            ],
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


def _graph_issue(exc: Exception) -> BundleCompileIssue:
    if isinstance(exc, ValidationError):
        detail = ", ".join(
            sorted(
                {
                    f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
                    for e in exc.errors(include_input=False)
                }
            )
        )
    else:
        detail = str(exc)
    return BundleCompileIssue(
        stage="planning",
        code="invalid_graph_engineering",
        path="engineering_manifest.graph",
        detail=detail,
        asset_id=None,
        asset_type=None,
        version=None,
    )


def _grounding_issues(
    release: PublishedSnapshotV1, settings: GraphCompilationSettings
) -> list[BundleCompileIssue]:
    profiles = {p.subject_ref: p.profile for p in settings.grounding_profiles}
    issues = []
    for subject in release.subject_grounding:
        ref = subject.subject_ref
        profile = profiles.get(ref)
        if profile is None:
            code = "grounding_profile_revision_mismatch"
            detail = "grounding terms require a profile for the exact SubjectRef"
        elif "subject_ref" in profile and profile["subject_ref"] != ref.model_dump():
            code = "grounding_profile_revision_mismatch"
            detail = "grounding profile payload SubjectRef differs from its outer lock"
        elif profile.get("terms") != subject.terms:
            code = "grounding_profile_terms_mismatch"
            detail = "profile terms differ from the ordered declaration"
        else:
            continue
        issues.append(
            BundleCompileIssue(
                stage="planning",
                code=code,
                path="engineering_manifest.graph.grounding_profiles",
                detail=detail,
                asset_id=ref.asset_id,
                asset_type="subject",
                version=ref.version,
                reference=ref,
            )
        )
    return issues


def compile_bundle(
    snapshot: PublicationInput,
    *,
    engineering_manifest: BundleEngineeringManifest
    | Mapping[str, object]
    | None = None,
    compiler_version: Literal["M2.2/1", "M3.1/2"] = BUNDLE_PROTOCOL_VERSION,
    graph_settings: GraphCompilationSettings | Mapping[str, object] | None = None,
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
    settings = None
    try:
        if compiler_version == "M3.1/2":
            settings = revalidate(GraphCompilationSettings, graph_settings)
        elif compiler_version != BUNDLE_PROTOCOL_VERSION or graph_settings is not None:
            raise ValueError("graph settings require compiler protocol M3.1/2")
    except (TypeError, ValueError) as exc:
        manifest_issues.append(_graph_issue(exc))
    if settings is not None:
        manifest_issues.extend(_grounding_issues(release, settings))
    rules = release.rules
    tools = {t.producer_ref: t for t in release.tools}
    questions = _question_catalog(release)
    compact = settings is not None and isinstance(
        settings.execution_config, CompactExecutionConfig
    )
    if any((entry.single_answer is not None) != compact for entry in questions.entries):
        manifest_issues.append(
            _graph_issue(
                ValueError("question revisions do not match the selected N04 protocol")
            )
        )
    compiled, issues = _compile_rules(rules, questions, tools)
    plan, locals_by_rule, planning_issues = _plan_tools(rules, compiled, tools)
    if issues or planning_issues or manifest_issues:
        return _blocked(issues + planning_issues + manifest_issues)
    assert plan is not None and manifest is not None
    if settings is not None:
        try:
            manifest = GraphEngineeringManifest.model_validate(
                {
                    **manifest.model_dump(),
                    "graph": settings,
                    "execution_config_digest": digest(settings.execution_config),
                    "prompts": [p.model_dump() for p in release.prompts],
                    "tool_capabilities": [
                        t.model_dump() for t in release.tool_contracts
                    ],
                    "selection": [
                        r.model_dump(
                            include={
                                "rule_ref",
                                "category_id",
                                "violation_semantics",
                                "applicable_subject_refs",
                                "target_kinds",
                                "candidate_definition",
                                "required_question_refs",
                            }
                        )
                        for r in rules
                    ],
                }
            )
            plan = CompiledN05Plan(
                compiler_version=compiler_version,
                steps=plan.steps,
                compiled_tool_plan_digest=digest([compiler_version, plan.steps]),
            )
        except ValueError as exc:
            return _blocked([_graph_issue(exc)])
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
        compiler_version=compiler_version,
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
    try:
        bundle = CompiledBundle.model_validate(
            {**payload, "bundle_hash": digest(payload)}
        )
    except ValueError as exc:
        return _blocked([_graph_issue(exc)])
    return BundleCompileResult(compile_status="succeeded", bundle=bundle, errors=[])


def compile_trial_rule(
    snapshot: PublicationInput, ref: AssetVersionRef
) -> tuple[CompiledRuleAST, PublishedRuleV1]:
    """Use the bundle compiler's exact rule context without sealing a deployment."""
    read = validate_declarative_snapshot(snapshot, read_version=1)
    release = read.published_inputs
    if release is None:
        raise ValueError("snapshot failed publication validation")
    rule = next((r for r in release.rules if r.rule_ref == ref), None)
    if rule is None:
        raise ValueError("rule revision is not active in this snapshot")
    compiled, issues = _compile_rules(
        [rule], _question_catalog(release), {t.producer_ref: t for t in release.tools}
    )
    if issues:
        raise ValueError("; ".join(f"{i.path}: {i.detail}" for i in issues))
    return compiled[ref], rule


def check_active_rule_paths(release: PublishedSnapshotV1) -> list[BundleCompileIssue]:
    """Check a candidate release's fact paths against its exact producer schemas."""
    _, issues = _compile_rules(
        release.rules,
        _question_catalog(release),
        {t.producer_ref: t for t in release.tools},
    )
    return sorted(issues, key=lambda issue: issue.sort_key)
