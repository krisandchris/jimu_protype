"""Isolated FE-4 product server using labelled FE-3 data and optional real archives."""

import asyncio
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from artifacts.fe3_review import serve as fe3
from jimu.api.app import create_app
from jimu.api.feedback import Coverage, ExecutionIndex, IndexedExecution
from jimu.api.operations import PointSettings, PointUpdate, save_point
from jimu.contracts import BoundDeployment
from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane import AssetLibrary, QuestionDefinition, seal_declaration
from jimu.runtime.disposition import DeploymentPolicies
from jimu_host.deployment_registry import DeploymentApproval, DeploymentRegistry
from jimu_host.execution_tasks import ExecutionTasks
from tests.host.deployment_fixture import installed as binding_installation
from tests.host.test_execution_tasks import SAMPLE, installed as execution_installation
from tests.host.test_n02_selection import JointPropositions
from tests.host.test_n02_task import task_host


def revise_questions(library):
    assets = [item for item in library.capability_catalog() if isinstance(item, QuestionDefinition)]
    for item in assets:
        document = item.model_dump(exclude={"content_hash"})
        prompt = document["structured_prompt"]
        fields = document["output_fields"]
        if item.question_id == "person_mask_observation":
            prompt["uncertainty"] = (
                "遮挡、半戴或视角不足时应保留未知。\n"
                "请分别记录可见证据与原因。"
            )
            fields = [field for field in fields if field["field_key"] != "mask_absent"]
        else:
            prompt["workbench_review_context"] = "受控比较：保留原有观察上下文。"
        library.import_json(canonical_bytes([seal_declaration(
            QuestionDefinition, document | {
                "version": "2", "lifecycle_status": "draft", "output_fields": fields,
            }
        )]))


def seed_feedback(library, state):
    sources = []
    host, _, _ = task_host(state / "host", scorer=JointPropositions(0.8, 0.8), build_sources=sources)
    release, configuration = sources
    library.import_json(canonical_bytes(release.assets))
    ref = library.publish_json(canonical_bytes(release.release))
    ledger = DeploymentRegistry(state / "deployment.sqlite")
    build = ledger.build(library, ref, configuration)
    bound = ledger.bind(build.build_digest, DeploymentApproval(
        expected_bundle_digest=host.bundle.bundle_digest, policy_lock=host.bundle.policy_lock,
    ), host.registry).outcome
    assert isinstance(bound, BoundDeployment)
    policy = DeploymentPolicies(state / "policy.sqlite").register(bound, host.bundle, "silent_log")
    for point in ("A 有档案", "B 完整覆盖零事件", "C 未提供覆盖"):
        save_point(PointUpdate(expected_revision=0, settings=PointSettings(
            deployment_digest=bound.deployment_digest, policy_digest=policy.policy_digest,
            project="受控联调点位", point=point, schedule="全天 UTC", alert_level="medium",
            desired_unknown_policy="silent_log",
        )))

    execution_id = "fe4-controlled-parking"
    archive = ExecutionTasks(state / "archive")
    ran = asyncio.run(archive.run(
        ledger, execution_installation, deployment_digest=bound.deployment_digest,
        execution_id=execution_id, image=SAMPLE.read_bytes(), image_ref="controlled-parking-image",
    ))
    assert asyncio.run(archive.show(execution_id)).result == ran
    now = datetime.now(UTC)
    index = ExecutionIndex(
        source="仓库受控停车图 + ExecutionTasks 持久档案",
        origin="controlled",
        coverage=[Coverage(
            deployment_digest=bound.deployment_digest, project="受控联调点位", point=point,
            start=now - timedelta(days=8), end=now + timedelta(hours=1),
        ) for point in ("A 有档案", "B 完整覆盖零事件")],
        events=[IndexedExecution(
            deployment_digest=bound.deployment_digest, project="受控联调点位", point="A 有档案",
            execution_id=execution_id, occurred_at=now,
        )],
    )
    (state / "index.json").write_text(index.model_dump_json(indent=2))
    (state / "archive-readback.json").write_text(asyncio.run(archive.show(execution_id)).model_dump_json(indent=2))
    os.environ["JIMU_EXECUTION_INDEX"] = str(state / "index.json")
    os.environ["JIMU_EXECUTION_ARCHIVE"] = str(state / "archive")


def main():
    state = Path(os.environ["JIMU_ASSET_DB"]).parent
    original_run = uvicorn.run
    for name in ("JIMU_EXECUTION_INDEX", "JIMU_EXECUTION_ARCHIVE", "JIMU_EXECUTION_TEST_FAULT"):
        os.environ.pop(name, None)
    for key, filename in {
        "JIMU_DEPLOYMENT_DB": "deployment.sqlite", "JIMU_POLICY_DB": "policy.sqlite",
        "JIMU_OPERATIONS_DB": "operations.sqlite", "JIMU_TEST_DISPATCH_LOG": "binding-dispatch.log",
        "JIMU_EXECUTION_TEST_COUNTS": "controlled-dispatch.log",
    }.items():
        os.environ[key] = str(state / filename)
    os.environ["JIMU_REGISTRY_FACTORY"] = "tests.host.deployment_fixture:installed"

    def run(_app, **options):
        library = AssetLibrary(state / "library.sqlite")
        revise_questions(library)
        if os.getenv("FE4_CONTROLLED_FEEDBACK") == "1":
            seed_feedback(library, state)
        original_run(create_app(binding_installation()), **options)

    fe3.uvicorn.run = run
    fe3.main()


if __name__ == "__main__":
    main()
