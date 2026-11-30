"""Inspection overview and exact version impact projections of stored records."""

from contextlib import closing
from typing import Literal

from fastapi import APIRouter

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.snapshot_values import AssetType, Digest
from jimu.control_plane._values import LifecycleStatus
from jimu.control_plane.assets import QuestionDefinition
from jimu.control_plane.library import ReferenceUse
from jimu.control_plane.offline_gate import RuleGate
from jimu.control_plane.revision_diff import RevisionDiff

from .operations import OperationsCatalog, PointRecord, _readonly, list_operations
from .scenes import SceneListItem, list_scenes
from .workbench import Compare, Evidence, Library, compare

router = APIRouter(prefix="/api/v1/inspection")


class VersionItem(StrictModel):
    asset_type: AssetType
    ref: AssetVersionRef
    name: str


@router.get("/versions", operation_id="listInspectionVersions")
def list_versions(library: Library) -> list[VersionItem]:
    with closing(_readonly(library.path)) as db:
        records = db.execute(
            "SELECT kind,id,version,digest FROM assets ORDER BY kind,id,version"
        ).fetchall()
    output = []
    for kind, asset_id, version, digest in records:
        ref = AssetVersionRef(asset_id=asset_id, version=version, content_hash=digest)
        asset = library.get_asset(kind, ref)
        output.append(
            VersionItem(
                asset_type=asset.asset_type,
                ref=ref,
                name=getattr(asset, "name", None) or asset_id,
            )
        )
    output.extend(
        VersionItem(asset_type="scenario", ref=row.ref, name=_scene_name(row))
        for row in list_scenes(library)
    )
    return output


class FieldChange(StrictModel):
    field_key: str
    change: Literal["added", "removed", "modified"]


class ImpactPoint(StrictModel):
    revision: Literal["before", "after"]
    release_ref: AssetVersionRef
    bundle_digest: Digest
    point: PointRecord


RevisionSide = Literal["before", "after"]


class InspectionDiff(StrictModel):
    diff: RevisionDiff
    fields: list[FieldChange]
    rule_paths: list[ReferenceUse]
    points: list[ImpactPoint]
    registry_status: Literal["available", "unconfigured"]
    settings_status: Literal["available", "unconfigured"]


def _point_releases(
    state: OperationsCatalog,
) -> list[tuple[PointRecord, AssetVersionRef, str]]:
    release_points = set()
    for row in state.attempts:
        if row.policy is None:
            continue
        for index, point in enumerate(state.points):
            if point.policy_digest == row.policy.policy_digest:
                release_points.add(
                    (
                        index,
                        row.trace.build.release_ref,
                        row.policy.deployment.bundle_digest,
                    )
                )
    return [
        (state.points[index], ref, bundle)
        for index, ref, bundle in sorted(
            release_points,
            key=lambda row: (row[0], row[1].asset_id, row[1].version, row[2]),
        )
    ]


@router.post("/impact", operation_id="readInspectionImpact")
def impact(body: Compare, library: Library) -> InspectionDiff:
    diff = compare(body, library)
    fields = []
    paths = [use for use in diff.downstream.references if use.source_type == "rule"]
    if body.asset_type == "rule":
        paths.extend(
            use
            for use in library.references("rule", body.before)
            if use.field_key is not None
        )
    if body.asset_type == "question":
        old = library.get_asset("question", body.before)
        new = library.get_asset("question", body.after)
        assert isinstance(old, QuestionDefinition) and isinstance(
            new, QuestionDefinition
        )
        before = {field.field_key: field for field in old.output_fields}
        after = {field.field_key: field for field in new.output_fields}
        for key in sorted(before.keys() | after.keys()):
            if before.get(key) != after.get(key):
                fields.append(
                    FieldChange(
                        field_key=key,
                        change="added"
                        if key not in before
                        else "removed"
                        if key not in after
                        else "modified",
                    )
                )
    state = list_operations()
    release_refs = set(diff.downstream.releases)
    if body.asset_type == "scenario":
        release_refs.add(body.before)
        new_refs = {body.after}
    else:
        new_refs = set(library.impact(body.asset_type, body.after).releases)
    sides: list[tuple[RevisionSide, set[AssetVersionRef]]] = [
        ("before", release_refs),
        ("after", new_refs),
    ]
    points = [
        ImpactPoint(
            revision=revision, release_ref=ref, bundle_digest=bundle, point=point
        )
        for point, ref, bundle in _point_releases(state)
        for revision, refs in sides
        if ref in refs
    ]
    return InspectionDiff(
        diff=diff,
        fields=fields,
        rule_paths=paths,
        points=points,
        registry_status=state.registry_status,
        settings_status=state.settings_status,
    )


class OverviewRelease(StrictModel):
    ref: AssetVersionRef
    name: str
    active: bool


class InspectionRow(StrictModel):
    rule_ref: AssetVersionRef
    name: str
    lifecycle: LifecycleStatus
    offline: RuleGate
    releases: list[OverviewRelease]
    points: list[PointRecord]


class InspectionOverview(StrictModel):
    rows: list[InspectionRow]
    configured_points: int | None
    registered_deployments: int | None


def _scene_name(row: SceneListItem) -> str:
    name = row.release.metadata.get("name")
    return name if isinstance(name, str) and name else row.ref.asset_id


@router.get("/overview", operation_id="readInspectionOverview")
def overview(library: Library, evidence: Evidence) -> InspectionOverview:
    catalog = [row for row in library.capability_catalog() if row.asset_type == "rule"]
    releases = list_scenes(library)
    state = list_operations()
    points = _point_releases(state)
    output = []
    for rule, gate in zip(
        catalog, evidence.assess([row.asset_ref for row in catalog]), strict=True
    ):
        entries = [
            OverviewRelease(
                ref=row.ref,
                name=_scene_name(row),
                active=category.category_id in row.release.active_category_ids,
            )
            for row in releases
            for category in row.release.categories
            if category.rule_ref == rule.asset_ref
        ]
        enabled = {row.ref for row in entries if row.active}
        output.append(
            InspectionRow(
                rule_ref=rule.asset_ref,
                name=rule.name,
                lifecycle=rule.lifecycle_status,
                offline=gate,
                releases=entries,
                points=[
                    point
                    for point in state.points
                    if any(
                        candidate == point and ref in enabled
                        for candidate, ref, _ in points
                    )
                ],
            )
        )
    deployments = {row.trace.binding.deployment_digest for row in state.attempts}
    deployments.discard(None)
    return InspectionOverview(
        rows=output,
        configured_points=len({(p.project, p.point) for p in state.points})
        if state.settings_status == "available"
        else None,
        registered_deployments=len(deployments)
        if state.registry_status == "available"
        else None,
    )
