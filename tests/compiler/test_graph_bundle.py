import pytest
from pydantic import ValidationError

from jimu.compiler import compile_bundle
from jimu.contracts import CompiledBundle, GraphEngineeringManifest
from jimu.contracts.canonical import digest
from tests.bundle_samples import engineering_locks, release_sample, shuffled
from tests.graph_samples import graph_bundle, graph_settings


def test_graph_compiler_locks_declarations_and_is_order_independent():
    release = release_sample(variant="aliased")
    bundle = graph_bundle(release)
    manifest = bundle.engineering_manifest
    assert isinstance(manifest, GraphEngineeringManifest)
    assert len(manifest.selection) == 2
    assert manifest.tool_capabilities[0].output_fields[0].value_type.kind == "boolean"
    assert {p.asset_ref.asset_id for p in manifest.prompts} == {
        "joint",
        "format",
        "prefix",
    }
    output = compile_bundle(
        shuffled(release),
        compiler_version="M3.1/2",
        engineering_manifest=engineering_locks(),
        graph_settings=graph_settings(release),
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
