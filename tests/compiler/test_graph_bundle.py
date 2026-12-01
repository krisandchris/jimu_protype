import pytest
from pydantic import ValidationError

from examples.m3_2_parking.create_release import parking_release
from examples.m3_2_parking.grounding_profile import grounding_profile
from jimu.compiler import compile_bundle
from jimu.contracts import CompiledBundle, GraphEngineeringManifest
from jimu.contracts.canonical import digest
from jimu.control_plane import DeclarativeSnapshot, RuleDefinition, SubjectDefinition
from tests.bundle_samples import engineering_locks, release_sample, shuffled
from tests.control_plane.samples import revise
from tests.graph_samples import graph_bundle, graph_settings


def test_graph_compiler_locks_declarations_and_is_order_independent():
    release = release_sample(variant="aliased")
    bundle = graph_bundle(release)
    manifest = bundle.engineering_manifest
    assert isinstance(manifest, GraphEngineeringManifest)
    assert len(manifest.selection) == 2
    capability = manifest.tool_capabilities[0]
    assert capability.output_fields[0].value_type.kind == "boolean"
    assert capability.output_fields[0].description == "Detected"
    assert capability.output_fields[0].nullable is False
    assert capability.supported_scopes == ["GLOBAL", "OBJECT", "OBJECT_GROUP"]
    assert {p.asset_ref.asset_id for p in manifest.prompts} == {
        "joint",
        "format",
        "prefix",
    }
    settings = graph_settings(release).model_dump()
    for entries in ("bindings", "grounding_profiles", "hook_schedules"):
        settings[entries].reverse()
    settings["hook_schedules"][0]["run_on"].reverse()
    output = compile_bundle(
        shuffled(release),
        compiler_version="M3.1/2",
        engineering_manifest=engineering_locks(),
        graph_settings=settings,
    )
    assert output.bundle.model_dump_json() == bundle.model_dump_json()
    bad = bundle.model_dump(exclude={"bundle_hash"})
    bad["engineering_manifest"]["tool_capabilities"][0]["output_fields"] = []
    with pytest.raises(ValidationError):
        CompiledBundle.model_validate(bad | {"bundle_hash": digest(bad)})


def test_graph_compiler_revalidates_nested_role_locks_and_requires_settings():
    release = release_sample()
    settings = graph_settings(release)
    bad = settings.bindings[0].model_copy(
        update={
            "implementation_ref": settings.bindings[0].implementation_ref.model_copy(
                update={"version": ""}
            )
        }
    )
    for config in (None, dict(settings) | {"bindings": [bad, *settings.bindings[1:]]}):
        result = compile_bundle(
            release,
            engineering_manifest=engineering_locks(),
            graph_settings=config,
            compiler_version="M3.1/2",
        )
        assert (
            result.bundle is None
            and result.errors[0].code == "invalid_graph_engineering"
        )


def test_graph_compiler_checks_ordered_terms_and_exact_profile_reference():
    original = parking_release()
    terms = ["自行车", "电动车", "两轮车"]
    old = next(a for a in original.assets if isinstance(a, SubjectDefinition))
    subject = revise(old, version="2", grounding_terms=terms)
    assert revise(subject, grounding_terms=terms[::-1]).asset_ref != subject.asset_ref
    rules = [
        revise(a, version="2", applicable_subject_refs=[subject.asset_ref])
        for a in original.assets
        if isinstance(a, RuleDefinition)
    ]
    release = DeclarativeSnapshot(
        release=revise(
            original.release,
            version="2",
            subject_refs=[subject.asset_ref],
            categories=[
                {"category_id": rule.category_id, "rule_ref": rule.asset_ref}
                for rule in rules
            ],
        ),
        assets=[
            subject,
            *rules,
            *(
                a
                for a in original.assets
                if not isinstance(a, (RuleDefinition, SubjectDefinition))
            ),
        ],
    )
    correct_ref = subject.asset_ref.model_dump()
    old_ref = old.asset_ref.model_dump()
    profile = grounding_profile(subject.asset_ref, terms, []).model_dump()
    for outer, body, code in (
        (correct_ref, profile, None),
        (old_ref, profile, "grounding_profile_revision_mismatch"),
        (
            correct_ref,
            profile | {"subject_ref": old_ref},
            "grounding_profile_revision_mismatch",
        ),
        (
            correct_ref,
            profile | {"terms": terms[::-1]},
            "grounding_profile_terms_mismatch",
        ),
    ):
        graph = graph_settings(release).model_dump() | {
            "grounding_profiles": [{"subject_ref": outer, "profile": body}],
        }
        result = compile_bundle(
            release,
            compiler_version="M3.1/2",
            engineering_manifest=engineering_locks(),
            graph_settings=graph,
        )
        if code is None:
            assert result.bundle is not None, result.errors
            assert (
                result.bundle.engineering_manifest.graph.grounding_profiles[0].profile
                == profile
            )
        else:
            assert result.bundle is None
            (error,) = result.errors
            assert error.code == code and error.reference == subject.asset_ref

    # Matching raw terms on both inputs must not bypass declaration validation.
    whitespace = [" 自行车 ", *terms[1:]]
    authored = release.model_dump()
    authored["assets"][0]["grounding_terms"] = whitespace
    graph["grounding_profiles"] = [
        {"subject_ref": correct_ref, "profile": profile | {"terms": whitespace}}
    ]
    rejected = compile_bundle(
        authored,
        compiler_version="M3.1/2",
        engineering_manifest=engineering_locks(),
        graph_settings=graph,
    )
    assert rejected.bundle is None
    assert any(
        error.stage == "declaration" and "grounding_terms" in error.path
        for error in rejected.errors
    ), rejected.errors


@pytest.mark.parametrize("source", ["publication", "manifest", "rule_context"])
def test_public_compilers_reject_model_copy_fields_absent_from_the_schema(source):
    from jimu.compiler.rule_ast import compile_rule_ast
    from tests.ast_samples import context, definition, literal

    release = release_sample()
    manifest = engineering_locks()
    if source == "rule_context":
        ctx = context()
        invalid = ctx.questions[0].model_copy(update={"rogue_field": True})
        out = compile_rule_ast(
            definition(literal(True)), ctx.model_copy(update={"questions": [invalid]})
        )
        assert (
            out.compile_status == "blocked"
            and out.compiled is None
            and out.errors[0].code == "invalid_ast_schema"
        )
        return
    if source == "publication":
        asset = release.assets[0].model_copy(update={"rogue_field": True})
        release = release.model_dump() | {"assets": [asset, *release.assets[1:]]}
    else:
        ref = manifest.adapter_refs[0].model_copy(update={"rogue_field": True})
        manifest = manifest.model_dump() | {"adapter_refs": [ref]}
    out = compile_bundle(release, engineering_manifest=manifest)
    assert out.compile_status == "blocked" and out.bundle is None
    assert any("rogue_field" in e.path for e in out.errors)


def release_with_audit_output():
    from tests.bundle_samples import select_rules
    from tests.control_plane.samples import asset, revise

    base = release_sample(variant="aliased")
    old_tool = asset(base, "detection")
    tool = revise(
        old_tool,
        output_schema=[
            *old_tool.output_schema,
            dict(
                fact_key="audit_only",
                data_type="boolean",
                nullable=False,
                description="Reserved audit output",
            ),
        ],
    )
    changes = {tool.asset_id: tool}
    for rule in [a for a in base.assets if a.asset_type == "rule"]:
        steps = [
            s.model_dump() | {"tool_ref": tool.asset_ref} for s in rule.tool_plan_steps
        ]
        ast = rule.ast_definition.model_dump()
        ast["root"]["right"]["declaration"]["fact_ref"]["tool_ref"] = (
            tool.asset_ref.model_dump()
        )
        changes[rule.rule_id] = revise(
            rule,
            ast_definition=ast,
            tool_plan_steps=steps,
            question_dependencies=[
                q.model_dump() | {"required": False} for q in rule.question_dependencies
            ],
        )
    return select_rules(base, changes, tool_refs=[tool.asset_ref])


@pytest.mark.parametrize(
    "field",
    [
        "unused_nullable",
        "candidate_definition",
        "violation_semantics",
        "required_question_refs",
    ],
)
def test_graph_semantic_projections_are_verified_against_published_source_locks(field):
    bundle = graph_bundle(release_with_audit_output())
    unsigned = bundle.model_dump(exclude={"bundle_hash"})
    graph = unsigned["engineering_manifest"]
    if field == "unused_nullable":
        assert all(
            getattr(b.dependency, "fact_key", None) != "audit_only"
            for rule in bundle.rules
            for b in rule.compiled_ast.bindings
        )
        output = next(
            f
            for f in graph["tool_capabilities"][0]["output_fields"]
            if f["field_key"] == "audit_only"
        )
        assert output["nullable"] is False
        output["nullable"] = True
    elif field == "required_question_refs":
        assert not graph["selection"][0][field]
        graph["selection"][0][field] = [
            unsigned["rules"][0]["question_bindings"][0]["question_ref"]
        ]
    else:
        graph["selection"][0][field]["text"] = "changed after publication"
    assert unsigned["source_assets"] == bundle.model_dump()["source_assets"]
    assert unsigned["policy_lock"] == bundle.policy_lock.model_dump()
    with pytest.raises(ValidationError, match="source asset content hash"):
        CompiledBundle.model_validate(unsigned | {"bundle_hash": digest(unsigned)})
