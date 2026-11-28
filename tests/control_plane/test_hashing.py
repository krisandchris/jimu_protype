import hashlib
import json

import pytest

from jimu.contracts import (
    N06RankingPolicy,
    NonViolationMappingPolicy,
    policy_content_hash,
    policy_semantic_payload,
)
from jimu.control_plane import (
    SubjectDefinition,
    asset_version_ref,
    canonical_json,
    compute_content_hash,
    seal_declaration,
    validate_declarative_snapshot,
    verify_asset_ref,
)
from tests.control_plane.samples import asset, revise, sample_snapshot


@pytest.mark.parametrize(
    ("kind", "policy_type", "expected"),
    [
        (
            "ranking",
            N06RankingPolicy,
            "814fb4754b34ddbe48c8648d25b414d5fd5eb7e7e645d58278b097796915f59a",
        ),
        (
            "mapping",
            NonViolationMappingPolicy,
            "c276cd8357b09cf24b10bc0f362623d8872c390b50ddd4c3f50c845b364b47bd",
        ),
    ],
)
def test_authoring_and_compiled_policy_hashes_match_the_published_revisions(
    kind, policy_type, expected
):
    declaration = asset(sample_snapshot(), kind)
    body = policy_type.model_validate(
        declaration.model_dump(include=set(policy_type.model_fields))
    )
    original = "sha256:" + expected
    assert asset_version_ref(declaration).content_hash == body.content_hash == original
    assert policy_content_hash(body) == compute_content_hash(declaration) == original
    assert policy_semantic_payload(body) == json.loads(canonical_json(declaration))
    renamed = revise(
        declaration, policy_description="display only", metadata={"note": "review"}
    )
    assert canonical_json(renamed) == canonical_json(declaration)


def test_canonical_sha256_vector_and_exact_ref_checks():
    row = seal_declaration(
        SubjectDefinition,
        {
            "subject_id": "单车",
            "version": "1",
            "name": "Display",
            "description": "",
            "subject_type": "vehicle",
        },
    )
    expected = (
        '{"asset_type":"subject","parent_subject_id":null,'
        '"subject_id":"单车","subject_type":"vehicle","version":"1"}'
    ).encode()
    ref = asset_version_ref(row)
    assert canonical_json(row) == expected
    assert ref.content_hash == "sha256:" + hashlib.sha256(expected).hexdigest()
    assert verify_asset_ref(row, ref)
    for field in ("asset_id", "version", "content_hash"):
        assert not verify_asset_ref(row, ref.model_copy(update={field: "different"}))
    assert seal_declaration(SubjectDefinition, row.model_dump()) == row
    stale = row.model_copy(update={"subject_type": "other"})
    with pytest.raises(ValueError, match="content hash mismatch"):
        asset_version_ref(stale)
    with pytest.raises(ValueError, match="content hash mismatch"):
        seal_declaration(SubjectDefinition, stale.model_dump())
    assert not verify_asset_ref(stale, ref)


def test_hash_normalizes_only_unordered_declarations_and_nested_schema_sets():
    snapshot = sample_snapshot()
    release = snapshot.release
    permuted = revise(
        release,
        **{
            name: list(reversed(getattr(release, name)))
            for name in release.unordered_fields
        },
    )
    assert release.content_hash == permuted.content_hash
    different_order = type(snapshot)(
        release=permuted, assets=list(reversed(snapshot.assets))
    )
    assert validate_declarative_snapshot(different_order) == []
    assert canonical_json(different_order) == canonical_json(snapshot)
    rule = asset(snapshot, "rule-parking")
    data = rule.model_dump(exclude={"content_hash"})
    for name in rule.unordered_fields:
        data[name].reverse()
    for step in data["tool_plan_steps"]:
        step["input_binding"] = dict(reversed(list(step["input_binding"].items())))
    assert (
        seal_declaration(type(rule), dict(reversed(list(data.items())))).content_hash
        == rule.content_hash
    )

    q = asset(snapshot, "condition")
    fields = list(reversed(q.model_dump()["output_fields"]))
    fields[0]["data_type"]["values"].reverse()
    assert revise(q, output_fields=fields).content_hash == q.content_hash
    obj = {
        "kind": "object",
        "fields": [
            {"field_key": k, "value_type": {"kind": "integer"}, "required": b}
            for k, b in [("height", True), ("width", False)]
        ],
    }
    fields[1]["data_type"] = {"kind": "array", "items": obj}
    q1 = revise(q, output_fields=fields)
    obj["fields"].reverse()
    assert revise(q, output_fields=fields).content_hash == q1.content_hash


def test_hash_separates_presentation_from_functional_content():
    s = sample_snapshot()
    rule = asset(s, "rule-parking")
    assert (
        revise(
            rule,
            name="显示",
            description="display changed",
            metadata={"owner": "review"},
            lifecycle_status="deprecated",
        ).content_hash
        == rule.content_hash
    )
    node = rule.ast_definition.model_dump()
    node["root"]["right"]["value"] = True
    steps = rule.model_dump()["tool_plan_steps"]
    steps[0]["input_binding"]["levels"].reverse()
    for change in (
        {"ast_definition": node},
        {"tool_plan_steps": steps},
        {"category_id": "other"},
        {"candidate_definition": {"description": "This is functional prompt content"}},
        {"version": "2"},
    ):
        assert revise(rule, **change).content_hash != rule.content_hash
    steps = rule.model_dump()["tool_plan_steps"]
    steps[0]["precondition_expression"] = {"subject_type": "bicycle"}
    assert revise(rule, tool_plan_steps=steps).content_hash != rule.content_hash
    q = asset(s, "condition")
    fields = q.model_dump()["output_fields"]
    fields[0]["description"] = "Check only the front wheel."
    assert revise(q, output_fields=fields).content_hash != q.content_hash
    master = asset(s, "joint")
    assert (
        revise(master, component_refs=master.component_refs[::-1]).content_hash
        != master.content_hash
    )
    ranking, mapping = asset(s, "ranking"), asset(s, "mapping")
    assert revise(ranking, min_candidate_score=0.8).content_hash != ranking.content_hash
    assert revise(mapping, margin=0.0).content_hash != mapping.content_hash
    assert (
        revise(ranking, policy_description="display").content_hash
        == ranking.content_hash
    )
    assert (
        revise(mapping, margin=-0.0).content_hash
        == revise(mapping, margin=0.0).content_hash
    )
    assert (
        revise(s.release, active_category_ids=["blocked"]).content_hash
        != s.release.content_hash
    )


def test_hash_preserves_ast_array_order_and_template_json_numeric_types():
    from tests.ast_samples import INT, array, binary, definition, literal

    rule = asset(sample_snapshot(), "rule-parking")
    expr = definition(
        binary("in", literal(1, INT), array([literal(i, INT) for i in (1, 3)], INT))
    )
    a = revise(rule, ast_definition=expr)
    expr["root"]["right"]["items"].reverse()
    assert revise(rule, ast_definition=expr).content_hash != a.content_hash
    one = revise(rule, candidate_definition={"mask": [1]})
    as_float = revise(rule, candidate_definition={"mask": [1.0]})
    assert one.content_hash != as_float.content_hash
    assert json.loads(canonical_json(one))["candidate_definition"] == {"mask": [1]}
    assert compute_content_hash(as_float) == as_float.content_hash


def test_rule_and_tool_semantic_preimages_preserve_published_m21_hashes():
    baseline = {
        "detection": "ff88fe3ca755ee1dca607a0c566abbf2336a47eb5227630bc4673d73cd9ae737",
        "rule-parking": (
            "31e1ba38f48f16464f96f2459ff687e22de5565364fd72c08ef24b84215c07a5"
        ),
        "rule-blocked": (
            "ad5ddc9956cf7c06dc9088eb015f299b498c7c9ad232e3d730c661670dc96d0d"
        ),
    }
    snapshot = sample_snapshot()
    for identifier, original in baseline.items():
        declaration = asset(snapshot, identifier)
        assert hashlib.sha256(canonical_json(declaration)).hexdigest() == original
        assert asset_version_ref(declaration).content_hash == "sha256:" + original
