"""Compile full D03 Question definitions and A1 field-level observation demand."""

from collections import defaultdict
from typing import Literal

from jimu.contracts import (
    AssetVersionRef,
    BundleQuestionCatalog,
    CompiledN04Plan,
    CompiledObservation,
    CompiledQuestionEntry,
    CompiledQuestionField,
    CompiledRuleFieldDependency,
    CompiledRuleSpec,
    ObservationDependencySource,
    TargetKind,
    question_target_kinds,
)
from jimu.contracts.canonical import digest
from jimu.control_plane import PublishedSnapshotV1


def _question_catalog(release: PublishedSnapshotV1) -> BundleQuestionCatalog:
    scopes: dict[AssetVersionRef, set[TargetKind | Literal["GLOBAL"]]] = defaultdict(
        set
    )
    for rule in release.rules:
        for binding in rule.question_dependencies:
            scopes[binding.question_ref].update(
                question_target_kinds(binding.target_scope)
            )
    entries = [
        CompiledQuestionEntry(
            question_index=i,
            question_ref=q.question_ref,
            observation_definition=q.observation_definition,
            prompt_template=q.prompt_template,
            query_digest=digest([q.observation_definition, q.prompt_template]),
            output_fields=[
                CompiledQuestionField.model_validate(f.model_dump())
                for f in q.output_fields
            ],
            target_kinds=sorted(scopes[q.question_ref]),
        )
        for i, q in enumerate(release.questions)
    ]
    return BundleQuestionCatalog(entries=entries, catalog_digest=digest(entries))


def _plan_observations(
    catalog: BundleQuestionCatalog, rules: list[CompiledRuleSpec]
) -> CompiledN04Plan:
    queries = {q.question_ref: q.query_digest for q in catalog.entries}
    groups: dict[
        tuple[AssetVersionRef, str, TargetKind | Literal["GLOBAL"], str],
        list[ObservationDependencySource],
    ] = defaultdict(list)
    for rule in rules:
        for binding in rule.compiled_ast.bindings:
            dep = binding.dependency
            if isinstance(dep, CompiledRuleFieldDependency):
                for kind in question_target_kinds(
                    rule.observation_scope(dep.question_ref)
                ):
                    sources = groups[
                        dep.question_ref, dep.field_key, kind, queries[dep.question_ref]
                    ]
                    sources.extend(
                        ObservationDependencySource(
                            category_id=rule.category_id,
                            rule_ref=rule.rule_ref,
                            source_ast_path=path,
                            rule_required=dep.required,
                        )
                        for path in dep.source_ast_paths
                    )
    entries = [
        CompiledObservation(
            question_ref=ref,
            field_key=field,
            target_kind=kind,
            query_digest=query,
            sources=sorted(sources, key=lambda s: s.key),
            required=any(s.rule_required for s in sources),
        )
        for (ref, field, kind, query), sources in groups.items()
    ]
    return CompiledN04Plan(
        question_catalog=catalog, entries=sorted(entries, key=lambda e: e.key)
    )
