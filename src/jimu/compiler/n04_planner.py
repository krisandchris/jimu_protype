"""Compile full D03 Question definitions and A1 field-level observation demand."""

from collections import defaultdict

from pydantic import TypeAdapter

from jimu.contracts import (
    AssetVersionRef,
    BundleQuestionCatalog,
    CanonicalType,
    CompiledN04Plan,
    CompiledObservation,
    CompiledQuestionEntry,
    CompiledQuestionField,
    CompiledRuleFieldDependency,
    CompiledRuleSpec,
    ObservationDependencySource,
    TargetKind,
)
from jimu.contracts._bundle_values import target_kinds
from jimu.contracts._canonical import digest
from jimu.control_plane import (
    OutputFieldDefinition,
    QuestionDefinition,
    RuleDefinition,
    canonical_json,
)

_CANONICAL_TYPE = TypeAdapter(CanonicalType)


def _project_field(field: OutputFieldDefinition) -> CompiledQuestionField:
    return CompiledQuestionField(
        field_key=field.field_key,
        name=field.name,
        description=field.description,
        value_type=_CANONICAL_TYPE.validate_json(canonical_json(field.data_type)),
        required=field.required,
        nullable=field.nullable,
        unknown_allowed=field.unknown_allowed,
        nested_fields=[
            _project_field(f)
            for f in sorted(field.nested_fields, key=lambda f: f.field_key)
        ],
    )


def _question_catalog(
    questions: list[QuestionDefinition], rules: list[RuleDefinition]
) -> BundleQuestionCatalog:
    scopes: dict[AssetVersionRef, set[TargetKind]] = defaultdict(set)
    for rule in rules:
        for binding in rule.question_dependencies:
            scopes[binding.question_ref].update(target_kinds(binding.target_scope))
    entries = [
        CompiledQuestionEntry(
            question_index=i,
            question_ref=q.asset_ref,
            observation_definition=q.observation_definition,
            prompt_template=q.structured_prompt,
            query_digest=digest([q.observation_definition, q.structured_prompt]),
            output_fields=[
                _project_field(f)
                for f in sorted(q.output_fields, key=lambda f: f.field_key)
            ],
            target_kinds=sorted(scopes[q.asset_ref]),
        )
        for i, q in enumerate(sorted(questions, key=lambda q: q.question_id))
    ]
    return BundleQuestionCatalog(entries=entries, catalog_digest=digest(entries))


def _plan_observations(
    catalog: BundleQuestionCatalog, rules: list[CompiledRuleSpec]
) -> CompiledN04Plan:
    queries = {q.question_ref: q.query_digest for q in catalog.entries}
    groups: dict[
        tuple[AssetVersionRef, str, TargetKind, str], list[ObservationDependencySource]
    ] = defaultdict(list)
    for rule in rules:
        for binding in rule.compiled_ast.bindings:
            dep = binding.dependency
            if isinstance(dep, CompiledRuleFieldDependency):
                for kind in target_kinds(dep.target_scope):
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
