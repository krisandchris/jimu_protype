"""Generate or inspect isolated controlled sources through real library and host owners."""

import asyncio
import json
import os
import sys
from contextlib import closing, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from sqlite3 import connect

from jimu.api.host_cli import read_execution
from jimu.compiler import compile_bundle
from jimu.contracts import (
    BoundDeployment,
    GraphCompilationSettings,
    MatchedRuleSet,
    TriggerReply,
)
from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.object_matching import MATCH_VERSION
from jimu.control_plane import AssetLibrary, RuleDefinition, seal_declaration
from jimu.runtime.disposition import DeploymentPolicies
from jimu_host.deployment_registry import (
    BuildConfiguration,
    DeploymentApproval,
    DeploymentRegistry,
)
from jimu_host.execution_tasks import ExecutionTasks
from tests.bundle_samples import engineering_locks, release_sample
from tests.graph_samples import graph_bundle, graph_settings
from tests.host.test_object_matching import png
from tests.runtime.graph_host import Host
from tests.runtime.test_object_matching import ScoreHost

state = Path(os.environ["JIMU_STAGE_E_STATE"])
command = sys.argv[1]
library = AssetLibrary(state / "assets.sqlite", initialize=False)


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def sqlite_action(sql):
    with closing(connect(state / "policy.sqlite")) as db, db:
        db.executescript(sql)


if command == "fault":
    sqlite_action("""
        CREATE TABLE IF NOT EXISTS dispositions (id TEXT PRIMARY KEY, receipt TEXT NOT NULL, bundle TEXT NOT NULL);
        CREATE TRIGGER stage_e_registration_fault BEFORE INSERT ON dispositions
        BEGIN SELECT RAISE(ABORT, 'isolated Stage E policy write fault'); END;
    """)
elif command == "recover":
    sqlite_action("DROP TRIGGER stage_e_registration_fault;")
elif command == "derive-rule":
    # The formal workbench saves drafts. Controlled administration registers a new
    # published revision with this same business ID so the scene picker can select it.
    draft = RuleDefinition.model_validate_json(sys.stdin.read())
    root = draft.ast_definition.root.model_dump()
    revised = seal_declaration(
        RuleDefinition,
        draft.model_dump(exclude={"content_hash"})
        | {
            "version": "2",
            "lifecycle_status": "published",
            "ast_definition": {
                "schema_version": "1.0",
                "root": {
                    "node_type": "unary",
                    "node_id": "stage-e-not",
                    "source_path": "/root",
                    "operator": "not",
                    "operand": root,
                },
            },
        },
    )
    library.import_json(revised.model_dump_json())
    labels_path = state / "rule-labels.json"
    labels = json.loads(labels_path.read_bytes())
    for source in (draft, revised):
        labels["runs"].append(
            labels["runs"][0] | {"rule_ref": source.asset_ref.model_dump()}
        )
    write(labels_path, labels)
    print(revised.model_dump_json())
elif command == "runtime":
    release = release_sample(variant="aliased")
    manifest = engineering_locks()
    legacy = graph_bundle(release, manifest=manifest)
    legacy_config = BuildConfiguration(
        configuration_id="stage-e-legacy",
        version="1",
        compiler_version="M3.1/2",
        engineering_manifest=manifest,
        graph_settings=graph_settings(release, manifest=manifest),
    )
    object_settings = legacy_config.graph_settings.model_dump()
    next(
        binding for binding in object_settings["bindings"] if binding["stage"] == "n06"
    )["io_version"] = MATCH_VERSION
    object_config = legacy_config.model_copy(
        update={
            "configuration_id": "stage-e-objects",
            "graph_settings": GraphCompilationSettings.model_validate(object_settings),
        }
    )
    objects = compile_bundle(
        release.model_dump_json(),
        compiler_version="M3.1/2",
        engineering_manifest=manifest,
        graph_settings=object_config.graph_settings,
    ).bundle
    assert objects
    ledger = DeploymentRegistry(state / "deployment.sqlite")
    policies = DeploymentPolicies(state / "policy.sqlite")
    archive = ExecutionTasks(state / "archive")
    rows = {}
    for name, (source, config), host in (
        ("objects", (release, object_config), ScoreHost(objects)),
        ("legacy", (release, legacy_config), Host(legacy)),
    ):
        library.import_json(canonical_bytes(source.assets))
        release_ref = library.publish_json(canonical_bytes(source.release))
        build = ledger.build(library, release_ref, config)
        approval = DeploymentApproval(
            expected_bundle_digest=host.bundle.bundle_digest,
            policy_lock=host.bundle.policy_lock,
        )
        attempt = ledger.bind(build.build_digest, approval, host.registry)
        bound = attempt.outcome
        assert isinstance(bound, BoundDeployment) and bound == host.bound
        policy = policies.register(bound, host.bundle, "manual_review")

        def installer(bundle, _archive, _image):
            runner = type(host)(bundle)
            if flavor == "clean":
                runner.override["n02"] = lambda req, _: TriggerReply(
                    key=req.key, matched=MatchedRuleSet(matches=[])
                )
            return nullcontext(runner.registry)

        executions = {}
        for flavor in ("evaluated", "clean"):
            execution_id = f"stage-e-{name}-{flavor}"
            result = asyncio.run(
                archive.run(
                    ledger,
                    installer,
                    deployment_digest=bound.deployment_digest,
                    execution_id=execution_id,
                    image=png(),
                    image_ref=f"controlled:{execution_id}",
                )
            )
            view = read_execution(state / "archive", execution_id)
            assert view.result == result
            assert result.execution_outcome == (
                "clean_frame"
                if flavor == "clean"
                else "evaluated"
                if name == "legacy"
                else "object_rule_matching"
            ), (type(result).__name__, result.execution_outcome, result.failure_code)
            expected = {
                "image_execution_id": view.result.image_execution_id,
                "sealed_plan_rule_evaluations": len(
                    result.archive.plan.base.active_evaluations
                )
                if result.archive.plan
                else 0,
                "result_rule_evaluation_count": result.rule_evaluation_count,
                "comparison_verdicts": [
                    r.jev_judgment.top_verdict if r.jev_judgment else None
                    for r in result.comparisons
                ],
                "execution_outcome": result.execution_outcome,
                "result_type": type(result).__name__,
            }
            executions[flavor] = expected
        rows[name] = {
            "release": release_ref.model_dump(),
            "bundle_digest": build.bundle_digest,
            "deployment_digest": bound.deployment_digest,
            "attempt_digest": attempt.attempt_digest,
            "policy_digest": policy.policy_digest,
            "executions": executions,
        }
    write(state / "runtime.json", rows)
elif command == "window-boundary":
    from jimu.api.feedback import FeedbackRequest, _read_feedback

    request = FeedbackRequest.model_validate_json(sys.stdin.read())
    end = datetime.now(UTC).replace(microsecond=0)
    start = end - timedelta(days=7)
    path = state / "index.json"
    previous = path.read_bytes()
    index = json.loads(previous)
    selected = next(
        row
        for row in index["events"]
        if row["deployment_digest"] == request.deployment_digest
    )
    index["events"] = [
        selected | {"occurred_at": start.isoformat()},
        selected
        | {"execution_id": "excluded-at-window-end", "occurred_at": end.isoformat()},
        selected
        | {
            "execution_id": "excluded-before-window-start",
            "occurred_at": (start - timedelta(microseconds=1)).isoformat(),
        },
    ]
    try:
        write(path, index)
        report = asyncio.run(_read_feedback(request, end))
        assert [
            row.execution_id for point in report.points for row in point.records
        ] == [selected["execution_id"]]
        assert not any(point.unverifiable_ids for point in report.points)
        print(report.model_dump_json())
    finally:
        path.write_bytes(previous)
else:
    raise ValueError(command)
