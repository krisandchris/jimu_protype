"""Inspection overview and exact version impact projections of stored records."""

import json
import re
from asyncio import to_thread
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from difflib import unified_diff
from typing import Literal, Self

from fastapi import APIRouter, HTTPException
from pydantic import Field, JsonValue, model_validator

from jimu.contracts import (
    AssetVersionRef,
    BoundDeployment,
    ComparatorPolicyLock,
    StrictModel,
)
from jimu.contracts.base import NonNegativeInt
from jimu.contracts.snapshot_values import Digest
from jimu.control_plane import LifecycleStatus
from jimu.control_plane.assets import (
    OutputFieldDefinition,
    QuestionDefinition,
    RuleDefinition,
    SubjectDefinition,
)
from jimu.control_plane.inspection_diff import (
    RuleDiff,
    ScenarioRuleChange,
    ScenarioSide,
    SubjectDiff,
    SubjectGroundingSide,
    scenario_rules,
)
from jimu.control_plane.library import ReferenceUse
from jimu.control_plane.offline_gate import OfflineEvidence, RuleGate
from jimu.control_plane.revision_diff import RevisionDiff
from jimu.control_plane.snapshot import ScenarioReleaseSpec

from .capabilities import subject_grounding
from .feedback import Feedback, read_point_feedback
from .launch_evaluations import LaunchMetrics
from .operations import (
    InstallReceipt,
    LaunchStatus,
    OperationsCatalog,
    PointRecord,
    list_operations,
)
from .prompt_previews import ObservationSnippet, observation_snippet
from .scenes import SceneListItem, list_scene_bundles, list_scenes
from .workbench import Compare, Evidence, Library, compare

router = APIRouter(prefix="/api/v1/inspection")
ImpactKind = Literal["question", "subject", "rule", "scenario"]


class InspectionCompare(Compare):
    asset_type: ImpactKind

    @model_validator(mode="after")
    def distinct_versions(self) -> Self:
        if (
            self.before.asset_id != self.after.asset_id
            or self.before.version == self.after.version
        ):
            raise ValueError("select two distinct exact versions of the same asset")
        return self


class VersionItem(StrictModel):
    asset_type: ImpactKind
    ref: AssetVersionRef
    name: str


@router.get("/versions", operation_id="listInspectionVersions")
def list_versions(library: Library) -> list[VersionItem]:
    output = [
        VersionItem(asset_type=asset.asset_type, ref=asset.asset_ref, name=asset.name)
        for asset in library.capability_catalog()
        if not asset.asset_type == "tool"
    ]
    output.extend(
        VersionItem(asset_type="scenario", ref=row.ref, name=_scene_name(row))
        for row in list_scenes(library)
    )
    return output


class FieldChange(StrictModel):
    field_key: str
    change: Literal["added", "removed", "modified"]
    before: OutputFieldDefinition | None
    after: OutputFieldDefinition | None


class ImpactPoint(StrictModel):
    revision: Literal["before", "after"]
    release_ref: AssetVersionRef
    bundle_digest: Digest
    point: PointRecord


RevisionSide = Literal["before", "after"]


class ObservationDiff(StrictModel):
    before_character_count: NonNegativeInt
    after_character_count: NonNegativeInt
    lines: list[str]

    @classmethod
    def compare(
        cls, before: ObservationSnippet, after: ObservationSnippet
    ) -> "ObservationDiff":
        return cls(
            before_character_count=before.character_count,
            after_character_count=after.character_count,
            lines=list(
                unified_diff(
                    before.text.split("\n"), after.text.split("\n"), lineterm=""
                )
            ),
        )


class ScenarioDiff(StrictModel):
    before: ScenarioSide
    after: ScenarioSide
    rules: list[ScenarioRuleChange]


class ImpactCoverage(StrictModel):
    feedback: Feedback | None
    error: str | None


class InspectionDiff(StrictModel):
    asset_type: ImpactKind
    diff: RevisionDiff
    fields: list[FieldChange]
    rule_paths: list[ReferenceUse]
    points: list[ImpactPoint]
    registry_status: Literal["available", "unconfigured"]
    settings_status: Literal["available", "unconfigured"]
    observation_diff: ObservationDiff | None = None
    subject_diff: SubjectDiff | None = None
    rule_diff: RuleDiff | None = None
    scenario_diff: ScenarioDiff | None = None
    coverage: ImpactCoverage | None = None


def _template_lines(template: dict[str, JsonValue]) -> list[str]:
    # Keep braces and brackets so a numeric object key cannot look like an index.
    return json.dumps(template, ensure_ascii=False, sort_keys=True, indent=2).split(
        "\n"
    )


def _point_releases(
    state: OperationsCatalog,
) -> list[tuple[PointRecord, AssetVersionRef, str]]:
    release_points = set()
    for row in state.attempts:
        if row.policy is None:
            continue
        for index, point in enumerate(state.points):
            if (
                point.policy_digest == row.policy.policy_digest
                and point.deployment_digest == row.policy.deployment.deployment_digest
            ):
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


def _grounding_side(asset: SubjectDefinition, library: Library) -> SubjectGroundingSide:
    side = SubjectGroundingSide.declared(asset)
    if side.terms is not None:
        return side
    try:
        historical = subject_grounding(
            side.ref.asset_id, side.ref.version, side.ref.content_hash, library
        )
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        return SubjectGroundingSide(
            ref=side.ref,
            source="unavailable",
            subject_type=side.subject_type,
            parent_subject_id=side.parent_subject_id,
            description=side.description,
        )
    if historical is None:
        return side
    return SubjectGroundingSide(
        ref=side.ref,
        source="historical_profile",
        profile_digest=historical.profile_digest,
        terms=historical.terms,
        subject_type=side.subject_type,
        parent_subject_id=side.parent_subject_id,
        description=side.description,
    )


def _scenario_side(
    ref: AssetVersionRef, library: Library
) -> tuple[ScenarioSide, ScenarioReleaseSpec]:
    snapshot = library.read_release(ref).snapshot
    assert snapshot is not None
    release = snapshot.release
    return ScenarioSide(
        policy_lock=ComparatorPolicyLock(
            ranking_policy_ref=release.ranking_policy_ref,
            mapping_policy_ref=release.mapping_policy_ref,
        ),
        evaluation_lock=library.release_evaluation_lock(ref),
        subjects=release.subject_refs,
        questions=release.question_refs,
        tools=release.tool_refs,
        prompt_masters=release.prompt_master_refs,
        components=release.component_refs,
        device=library.scene_device(ref),
        bundles=[bundle.bundle_hash for bundle in list_scene_bundles(library, ref)],
    ), release


def _impact(body: InspectionCompare, library: Library) -> InspectionDiff:
    diff = compare(body, library)
    fields = []
    observation_diff = None
    subject_diff = None
    rule_diff = None
    scenario_diff = None
    paths = [use for use in diff.downstream.references if use.source_type == "rule"]
    if body.asset_type == "rule":
        old_rule = library.get_asset("rule", body.before)
        new_rule = library.get_asset("rule", body.after)
        assert isinstance(old_rule, RuleDefinition) and isinstance(
            new_rule, RuleDefinition
        )
        rule_diff = RuleDiff.compare(library, old_rule, new_rule)
        paths.extend(
            use
            for use in library.references("rule", body.before)
            if use.field_key is not None
        )
    if body.asset_type == "subject":
        old_subject = library.get_asset("subject", body.before)
        new_subject = library.get_asset("subject", body.after)
        assert isinstance(old_subject, SubjectDefinition) and isinstance(
            new_subject, SubjectDefinition
        )
        subject_diff = SubjectDiff.compare(
            _grounding_side(old_subject, library), _grounding_side(new_subject, library)
        )
    if body.asset_type == "scenario":
        left, left_scene = _scenario_side(body.before, library)
        right, right_scene = _scenario_side(body.after, library)
        scenario_diff = ScenarioDiff(
            before=left,
            after=right,
            rules=scenario_rules(left_scene, right_scene),
        )
    if body.asset_type == "question":
        old = library.get_asset("question", body.before)
        new = library.get_asset("question", body.after)
        assert isinstance(old, QuestionDefinition) and isinstance(
            new, QuestionDefinition
        )
        diff = diff.model_copy(
            update={
                "prompt_diff": list(
                    unified_diff(
                        _template_lines(old.structured_prompt),
                        _template_lines(new.structured_prompt),
                        lineterm="",
                    )
                )
            }
        )
        observation_diff = ObservationDiff.compare(
            observation_snippet(old), observation_snippet(new)
        )
        before = {field.field_key: field for field in old.output_fields}
        after = {field.field_key: field for field in new.output_fields}
        for key in sorted(before.keys() | after.keys()):
            if before.get(key) != after.get(key):
                fields.append(
                    FieldChange(
                        field_key=key,
                        before=before.get(key),
                        after=after.get(key),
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
        asset_type=body.asset_type,
        diff=diff,
        observation_diff=observation_diff,
        fields=fields,
        rule_paths=paths,
        points=points,
        registry_status=state.registry_status,
        settings_status=state.settings_status,
        subject_diff=subject_diff,
        rule_diff=rule_diff,
        scenario_diff=scenario_diff,
    )


@router.post("/impact", operation_id="readInspectionImpact")
async def impact(body: InspectionCompare, library: Library) -> InspectionDiff:
    result = await to_thread(_impact, body, library)
    points = {
        (row.point.deployment_digest, row.point.project, row.point.point): row.point
        for row in result.points
    }
    feedback = None
    error = None
    try:
        feedback = await read_point_feedback(
            [points[key] for key in sorted(points)], datetime.now(UTC)
        )
    except HTTPException as exc:
        if exc.status_code != 503:
            raise
        error = str(exc.detail)
    return result.model_copy(
        update={"coverage": ImpactCoverage(feedback=feedback, error=error)}
    )


class OverviewRelease(StrictModel):
    ref: AssetVersionRef
    name: str
    active: bool


class OverviewCoverage(StrictModel):
    projects: NonNegativeInt
    points: NonNegativeInt


class OverviewScope(StrictModel):
    release: OverviewRelease
    bundle_digest: Digest
    deployment_digest: Digest
    launch_attempt_digest: Digest
    launch_status: LaunchStatus
    points: list[PointRecord] = Field(min_length=1)
    coverage: OverviewCoverage
    launch_metrics: LaunchMetrics | None


OverviewStatus = Literal["online", "pending_deployment", "pending_evaluation"]


class OverviewVersion(StrictModel):
    rule_ref: AssetVersionRef
    name: str
    lifecycle: LifecycleStatus
    status: OverviewStatus
    current_gate: RuleGate
    releases: list[OverviewRelease]
    scopes: list[OverviewScope]
    coverage: OverviewCoverage


class InspectionRow(StrictModel):
    selected: OverviewVersion
    history: list[OverviewVersion]
    coverage: OverviewCoverage


class InspectionOverview(StrictModel):
    rows: list[InspectionRow]
    algorithm_count: NonNegativeInt
    coverage: OverviewCoverage | None
    online_algorithms: NonNegativeInt | None
    launch_passed_algorithms: NonNegativeInt
    unresolved_points: NonNegativeInt


def _scene_name(row: SceneListItem) -> str:
    name = row.release.metadata.get("name")
    return name if isinstance(name, str) and name else row.ref.asset_id


def _version_order(ref: AssetVersionRef) -> tuple[list[tuple[bool, int, str]], str]:
    # Versions are opaque locks. Compare digit runs numerically for display selection.
    return (
        [
            (True, len(part.lstrip("0")), part.lstrip("0"))
            if part[0] in "0123456789"
            else (False, 0, part)
            for part in re.findall(r"[0-9]+|[^0-9]+", ref.version)
        ],
        ref.version,
    )


def _observed_coverage(versions: Iterable[OverviewVersion]) -> set[tuple[str, str]]:
    return {
        (point.project, point.point)
        for version in versions
        for scope in version.scopes
        for point in scope.points
    }


def _coverage(points: set[tuple[str, str]]) -> OverviewCoverage:
    return OverviewCoverage(
        projects=len({project for project, _ in points}), points=len(points)
    )


DeploymentScope = tuple[AssetVersionRef, str, str]


def _scoped_points(
    state: OperationsCatalog, scene_refs: set[AssetVersionRef]
) -> tuple[
    dict[DeploymentScope, list[PointRecord]], dict[DeploymentScope, InstallReceipt], int
]:
    targets: dict[tuple[str, str], set[DeploymentScope]] = defaultdict(set)
    initial: dict[DeploymentScope, InstallReceipt] = {}
    for receipt in state.attempts:
        policy = receipt.policy
        ref = receipt.trace.build.release_ref
        bound = receipt.trace.binding.outcome
        if isinstance(bound, BoundDeployment) and ref in scene_refs:
            key = (ref, bound.bundle_digest, bound.deployment_digest)
            initial.setdefault(key, receipt)
            if policy is not None:
                targets[bound.deployment_digest, policy.policy_digest].add(key)

    groups: dict[DeploymentScope, list[PointRecord]] = defaultdict(list)
    unresolved = set()
    for point in state.points:
        matches = targets.get((point.deployment_digest, point.policy_digest))
        if not matches:
            unresolved.add((point.project, point.point))
            continue
        for target in matches:
            groups[target].append(point)
    return groups, initial, len(unresolved)


def _overview(
    rules: list[RuleDefinition],
    scenes: list[SceneListItem],
    state: OperationsCatalog,
    evidence: OfflineEvidence,
) -> InspectionOverview:
    point_groups, initial, unresolved = _scoped_points(
        state, {scene.ref for scene in scenes}
    )
    releases: dict[AssetVersionRef, list[OverviewRelease]] = defaultdict(list)
    scopes: dict[AssetVersionRef, list[OverviewScope]] = defaultdict(list)
    active_rules: dict[
        AssetVersionRef, list[tuple[AssetVersionRef, OverviewRelease]]
    ] = defaultdict(list)
    for scene in sorted(
        scenes,
        key=lambda row: (_version_order(row.ref), row.ref.asset_id),
        reverse=True,
    ):
        for category in scene.release.categories:
            release = OverviewRelease(
                ref=scene.ref,
                name=_scene_name(scene),
                active=category.category_id in scene.release.active_category_ids,
            )
            releases[category.rule_ref].append(release)
            if release.active:
                active_rules[scene.ref].append((category.rule_ref, release))
    for (ref, bundle, deployment), points in sorted(
        point_groups.items(),
        key=lambda item: (
            item[0][0].asset_id,
            item[0][0].version,
            item[0][0].content_hash,
            item[0][1],
            item[0][2],
        ),
    ):
        points.sort(key=lambda p: (p.deployment_digest, p.project, p.point))
        receipt = initial[ref, bundle, deployment]
        snapshot = receipt.launch_evaluation
        reports = (
            {report.rule_ref: report for report in snapshot.reports} if snapshot else {}
        )
        for rule_ref, release in active_rules.get(ref, []):
            metrics = reports.get(rule_ref)
            launch_status = receipt.launch_status
            if snapshot is not None and metrics is None:
                launch_status = "unavailable"
            scopes[rule_ref].append(
                OverviewScope(
                    release=release,
                    bundle_digest=bundle,
                    deployment_digest=deployment,
                    launch_attempt_digest=receipt.trace.binding.attempt_digest,
                    launch_status=launch_status,
                    points=points,
                    coverage=_coverage(
                        {(point.project, point.point) for point in points}
                    ),
                    launch_metrics=metrics,
                )
            )

    grouped: dict[str, list[OverviewVersion]] = defaultdict(list)
    for rule, gate in zip(
        rules, evidence.assess([rule.asset_ref for rule in rules]), strict=True
    ):
        rule_scopes = sorted(
            scopes[rule.asset_ref], key=lambda scope: scope.launch_metrics is None
        )
        rule_points = {
            (point.project, point.point)
            for scope in rule_scopes
            for point in scope.points
        }
        grouped[rule.rule_id].append(
            OverviewVersion(
                rule_ref=rule.asset_ref,
                name=rule.name,
                lifecycle=rule.lifecycle_status,
                status="online"
                if rule_scopes
                else "pending_deployment"
                if gate.status == "passed"
                else "pending_evaluation",
                current_gate=gate,
                releases=releases[rule.asset_ref],
                scopes=rule_scopes,
                coverage=_coverage(rule_points),
            )
        )

    rows = []
    known_online = 0
    verified_passed = 0
    all_covered: set[tuple[str, str]] = set()
    for rule_id in sorted(grouped):
        versions = sorted(
            grouped[rule_id], key=lambda row: _version_order(row.rule_ref), reverse=True
        )
        online = [version for version in versions if version.scopes]
        supported = [
            version for version in versions if version.lifecycle != "deprecated"
        ]
        selected = (online or supported or versions)[0]
        covered = _observed_coverage(versions)
        all_covered.update(covered)
        known_online += bool(online)
        verified_passed += bool(online) and all(
            scope.launch_metrics is not None
            for version in online
            for scope in version.scopes
        )
        rows.append(
            InspectionRow(
                selected=selected,
                history=[version for version in versions if version is not selected],
                coverage=_coverage(covered),
            )
        )
    connected = state.registry_status == state.settings_status == "available"
    return InspectionOverview(
        rows=rows,
        algorithm_count=len(rows),
        coverage=_coverage(all_covered) if connected else None,
        online_algorithms=known_online if connected else None,
        launch_passed_algorithms=verified_passed,
        unresolved_points=unresolved,
    )


@router.get("/overview", operation_id="readInspectionOverview")
def overview(library: Library, evidence: Evidence) -> InspectionOverview:
    rules = [
        row for row in library.capability_catalog() if isinstance(row, RuleDefinition)
    ]
    return _overview(rules, list_scenes(library), list_operations(), evidence)
