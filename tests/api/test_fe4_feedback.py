"""Exercise FE-4 attribution against verified durable host task archives."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import HTTPException
from pytest import MonkeyPatch, raises

from jimu.api.feedback import (
    Coverage,
    ExecutionIndex,
    FeedbackRequest,
    IndexedExecution,
    _read_feedback,
)
from jimu.api.operations import PointSettings, PointUpdate, save_point
from jimu.contracts import BoundDeployment, CompiledBundle
from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane import AssetLibrary
from jimu.runtime.adapters import AdapterRegistry
from jimu.runtime.disposition import DeploymentPolicies
from jimu_host.deployment_registry import DeploymentApproval, DeploymentRegistry
from jimu_host.execution_tasks import ExecutionTasks
from tests.host.test_execution_tasks import SAMPLE, installed
from tests.host.test_n02_selection import JointPropositions
from tests.host.test_n02_task import task_host


def test_utc_coverage_and_exact_archive_ownership(
    tmp_path: Path, monkeypatch: MonkeyPatch
) -> None:
    paths = {
        "JIMU_EXECUTION_ARCHIVE": tmp_path / "archive",
        "JIMU_DEPLOYMENT_DB": tmp_path / "ledger.sqlite",
        "JIMU_OPERATIONS_DB": tmp_path / "points.sqlite",
        "JIMU_POLICY_DB": tmp_path / "policy.sqlite",
        "JIMU_EXECUTION_TEST_COUNTS": tmp_path / "dispatch.log",
    }
    for key, path in paths.items():
        monkeypatch.setenv(key, str(path))
    monkeypatch.delenv("JIMU_EXECUTION_TEST_FAULT", raising=False)
    monkeypatch.delenv("JIMU_EXECUTION_INDEX", raising=False)

    sources = []
    host, _, _ = task_host(
        tmp_path / "install", scorer=JointPropositions(0.8, 0.8), build_sources=sources
    )
    snapshot, engineering = sources
    library = AssetLibrary(tmp_path / "asset.sqlite")
    library.import_json(canonical_bytes(snapshot.assets))
    ref = library.publish_json(canonical_bytes(snapshot.release))
    ledger = DeploymentRegistry(paths["JIMU_DEPLOYMENT_DB"])
    build = ledger.build(library, ref, engineering)
    bundle = CompiledBundle.model_validate_json(
        ledger.export_bundle(build.build_digest)
    )
    approval = DeploymentApproval(
        expected_bundle_digest=bundle.bundle_digest, policy_lock=bundle.policy_lock
    )
    another_registry = AdapterRegistry(
        "other-installation", "1", host.registry.slots.values()
    )
    bound = ledger.bind(build.build_digest, approval, host.registry).outcome
    other = ledger.bind(build.build_digest, approval, another_registry).outcome
    assert isinstance(bound, BoundDeployment) and isinstance(other, BoundDeployment)
    assert bound.deployment_digest != other.deployment_digest
    policies = DeploymentPolicies(paths["JIMU_POLICY_DB"])
    policy = policies.register(bound, bundle, "manual_review")
    other_policy = policies.register(other, bundle, "silent_log")

    for point, receipt in [
        ("A", policy),
        ("B", policy),
        ("C", policy),
        ("X", other_policy),
    ]:
        save_point(
            PointUpdate(
                expected_revision=0,
                settings=PointSettings(
                    deployment_digest=receipt.deployment.deployment_digest,
                    policy_digest=receipt.policy_digest,
                    project="controlled",
                    point=point,
                    schedule="UTC 全天",
                    alert_level="low",
                    desired_unknown_policy="recapture",
                ),
            )
        )

    archive = ExecutionTasks(paths["JIMU_EXECUTION_ARCHIVE"])
    for name in ("at-start", "inside", "wrong-ownership"):
        asyncio.run(
            archive.run(
                ledger,
                installed,
                deployment_digest=bound.deployment_digest,
                execution_id=name,
                image=SAMPLE.read_bytes(),
                image_ref=f"controlled:{name}",
            )
        )
    stop = datetime(2026, 11, 30, 12, tzinfo=UTC)
    start = stop - timedelta(days=7)
    request = FeedbackRequest(deployment_digest=bound.deployment_digest)
    missing_source = asyncio.run(_read_feedback(request, stop))
    assert missing_source.source is None
    assert missing_source.totals is None
    assert [row.status for row in missing_source.points] == ["source_missing"] * 3

    event_data = [
        ("A", bound, "at-start", start),
        ("A", bound, "inside", stop - timedelta(microseconds=1)),
        ("A", bound, "past", start - timedelta(microseconds=1)),
        ("A", bound, "at-end", stop),
        ("A", bound, "future", stop + timedelta(seconds=1)),
        ("A", bound, "missing-archive", start + timedelta(seconds=1)),
        ("X", other, "wrong-ownership", start),
    ]
    index = ExecutionIndex(
        source="controlled ExecutionTasks archive join",
        origin="controlled",
        coverage=[
            Coverage(
                deployment_digest=owner.deployment_digest,
                project="controlled",
                point=point,
                start=start,
                end=stop,
            )
            for point, owner in (("A", bound), ("B", bound), ("X", other))
        ],
        events=[
            IndexedExecution(
                deployment_digest=owner.deployment_digest,
                project="controlled",
                point=point,
                execution_id=name,
                occurred_at=time,
            )
            for point, owner, name, time in event_data
        ],
    )
    path = tmp_path / "index.json"
    path.write_text(index.model_dump_json())
    monkeypatch.setenv("JIMU_EXECUTION_INDEX", str(path))
    feedback = asyncio.run(_read_feedback(request, stop))
    a, b, c = feedback.points
    assert (feedback.start, feedback.end, feedback.origin) == (
        start,
        stop,
        "controlled",
    )
    assert (a.status, b.status, c.status) == ("partial", "zero", "coverage_missing")
    assert [item.execution_id for item in a.records] == ["at-start", "inside"]
    assert a.unverifiable_ids == ["missing-archive"]
    assert feedback.totals is not None
    assert feedback.totals.complete is False
    assert feedback.totals.verified_executions == 2
    assert feedback.totals.rule_evaluations is None
    archived = asyncio.run(archive.show("inside"))
    assert archived.state == "completed"
    assert a.records[1].rule_evaluations == archived.result.rule_evaluation_count
    assert not b.records and not c.records
    (x,) = asyncio.run(
        _read_feedback(FeedbackRequest(deployment_digest=other.deployment_digest), stop)
    ).points
    assert x.status == "partial" and not x.records
    assert x.unverifiable_ids == ["wrong-ownership"]
    assert all(
        row.deployment_digest == bound.deployment_digest for row in feedback.points
    )
    mixed = asyncio.run(
        _read_feedback(
            FeedbackRequest(
                deployment_digest=bound.deployment_digest,
                additional_deployments=[other.deployment_digest],
            ),
            stop,
        )
    )
    assert set(mixed.deployment_digests) == {
        bound.deployment_digest,
        other.deployment_digest,
    }
    assert mixed.totals == feedback.totals

    raw = index.model_dump_json()
    ambiguous = [
        raw.replace('"origin":"controlled"', '"origin":"site","origin":"controlled"'),
        raw.replace('"point":"A"', '"point":"A","point":"B"', 1),
        raw.replace('"point":"A"', '"point":"A","point":"B"'),
        raw.replace('"events":', '"extra":[{"inner":{"x":1,"x":1}}],"events":'),
    ]
    for wire in ambiguous:
        path.write_text(wire)
        with raises(HTTPException) as unavailable:
            asyncio.run(_read_feedback(request, stop))
        assert unavailable.value.status_code == 503
        assert unavailable.value.detail == "execution_index_duplicate_json_members"

    path.write_text(raw)
    assert asyncio.run(_read_feedback(request, stop)) == feedback
