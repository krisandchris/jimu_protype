"""Workbench transport. Domain decisions are delegated to the owning packages."""

import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from jimu.compiler import compile_bundle
from jimu.compiler.bundle_compiler import check_active_rule_paths, compile_trial_rule
from jimu.contracts import (
    AssetVersionRef,
    BundleCompileIssue,
    BundleCompileResult,
    BundleEngineeringManifest,
    ComparatorPolicyLock,
    DeploymentBindFailure,
    FinalFactSnapshot,
    GraphCompilationSettings,
    RuleEvaluationResult,
    RuleJudgment,
    RuleTargetEvaluation,
    StrictModel,
)
from jimu.contracts.snapshot_values import AssetType
from jimu.contracts.wp_a1_ast import CompileError
from jimu.contracts.wp_a1_trace import TruthValue
from jimu.control_plane import (
    AssetLibrary,
    PublicationReadV1,
    SnapshotIssue,
    validate_declarative_snapshot,
)
from jimu.control_plane.assets import RuleDefinition
from jimu.control_plane.evaluation_reports import ReportSelection, ReportSelectionIssue
from jimu.control_plane.library import preview_asset_hash
from jimu.control_plane.offline_gate import OfflineEvidence, RuleGate
from jimu.control_plane.revision_diff import (
    RevisionDiff,
    compare_versions,
    consumers_rebound,
)
from jimu.control_plane.validation import requested_rule_locks
from jimu.runtime.adapters import AdapterRegistry
from jimu.runtime.ast_engine import evaluate_rule
from jimu.runtime.ast_engine.trials import TrialRow, boolean_trials
from jimu.runtime.bindings import bind_deployment
from jimu.runtime.disposition import (
    DeploymentPolicies,
    PolicyReceipt,
    UnknownDisposition,
    UnknownPolicy,
)

from .rule_drafts import RuleDraftInput, RuleDraftSave, check_draft


class Unavailable(StrictModel):
    detail: str


router = APIRouter(prefix="/api/v1", responses={503: {"model": Unavailable}})


def asset_library() -> AssetLibrary:
    path = os.getenv("JIMU_ASSET_DB")
    if not path or not Path(path).is_file():
        raise HTTPException(503, "asset_library_unavailable")
    return AssetLibrary(path)


def offline_evidence() -> OfflineEvidence:
    path = os.getenv("JIMU_OFFLINE_EVIDENCE")
    if not path:
        return OfflineEvidence(runs=[])
    try:
        return OfflineEvidence.model_validate_json(Path(path).read_bytes())
    except (ValueError, OSError) as exc:
        raise HTTPException(503, "offline_evidence_unavailable") from exc


def installed_registry() -> AdapterRegistry:
    # The installation host supplies its actual adapters by dependency injection.
    raise HTTPException(503, "installed_registry_unavailable")


def policy_store() -> DeploymentPolicies:
    path = os.getenv("JIMU_POLICY_DB")
    if not path:
        raise HTTPException(503, "policy_store_unavailable")
    return DeploymentPolicies(Path(path))


Evidence = Annotated[OfflineEvidence, Depends(offline_evidence)]
Library = Annotated[AssetLibrary, Depends(asset_library)]
Registry = Annotated[AdapterRegistry, Depends(installed_registry)]
Policies = Annotated[DeploymentPolicies, Depends(policy_store)]


class Source(StrictModel):
    snapshot_json: str


class HashInput(StrictModel):
    asset_json: str


@router.post("/assets/hash", operation_id="hashDeclaration")
def hash_asset(body: HashInput) -> AssetVersionRef:
    return preview_asset_hash(body.asset_json)


class ReleaseGate(StrictModel):
    structural: PublicationReadV1
    offline: list[RuleGate]
    offline_status: Literal["passed", "blocked", "not_evaluated"]
    ready: bool
    evaluation_reports: list[ReportSelection] = Field(default_factory=list)
    evaluation_issues: list[ReportSelectionIssue] = Field(default_factory=list)


@router.post("/releases/gate", operation_id="releaseGate")
def release_gate(body: Source, evidence: Evidence) -> ReleaseGate:
    read = validate_declarative_snapshot(body.snapshot_json, read_version=1)
    published = read.published_inputs
    refs = (
        requested_rule_locks(body.snapshot_json)
        if published is None
        else [r.rule_ref for r in published.rules]
    )
    return gate_result(read, evidence.assess(refs))


def gate_result(
    read: PublicationReadV1,
    rows: list[RuleGate],
    *,
    evaluation_reports: list[ReportSelection] | None = None,
    evaluation_issues: list[ReportSelectionIssue] | None = None,
) -> ReleaseGate:
    status: Literal["passed", "blocked", "not_evaluated"] = (
        "blocked"
        if evaluation_issues
        else "not_evaluated"
        if not rows
        else "passed"
        if all(r.status == "passed" for r in rows)
        else "blocked"
    )
    return ReleaseGate(
        structural=read,
        offline=rows,
        offline_status=status,
        ready=read.snapshot is not None and status == "passed",
        evaluation_reports=evaluation_reports or [],
        evaluation_issues=evaluation_issues or [],
    )


class Trial(Source):
    rule_ref: AssetVersionRef
    inputs: dict[str, TruthValue] | None = None


class DraftTrial(StrictModel):
    draft: RuleDraftInput
    inputs: dict[str, TruthValue] | None = None


class DraftCheck(StrictModel):
    rule_ref: AssetVersionRef
    errors: list[CompileError]


@router.post("/rules/drafts/check", operation_id="checkRuleDraft")
def check_rule(body: RuleDraftInput, library: Library) -> DraftCheck:
    rule, result = check_draft(body, library)
    return DraftCheck(rule_ref=rule.asset_ref, errors=result.errors)


@router.post("/rules/drafts/save", operation_id="saveRuleDraft")
def save_rule(body: RuleDraftSave, library: Library) -> RuleDefinition:
    rule, result = check_draft(body.draft, library)
    if result.errors or body.checked_ref != rule.asset_ref:
        raise ValueError("draft no longer matches a successful compile check")
    (ref,) = library.import_json(rule.model_dump_json())
    stored = library.get_asset("rule", ref)
    assert isinstance(stored, RuleDefinition)
    return stored


@router.post("/rules/trials", operation_id="ruleTrials")
def trials(body: Trial | DraftTrial) -> list[TrialRow]:
    if isinstance(body, DraftTrial):
        draft, result = check_draft(body.draft, asset_library())
        if result.compiled is None:
            raise ValueError("draft failed AST validation")
        compiled = result.compiled
        target = RuleTargetEvaluation(
            rule_ref=draft.asset_ref,
            category_id=draft.category_id,
            target_instance_id="trial",
            applicable_subject_ref=draft.applicable_subject_refs[0],
            target_kind=draft.target_kinds[0],
        )
    else:
        compiled, rule = compile_trial_rule(body.snapshot_json, body.rule_ref)
        target = RuleTargetEvaluation(
            rule_ref=rule.rule_ref,
            category_id=rule.category_id,
            target_instance_id="trial",
            applicable_subject_ref=rule.applicable_subject_refs[0],
            target_kind=rule.target_kinds[0],
        )
    return boolean_trials(compiled, target, body.inputs)


class FactTrial(Source):
    target: RuleTargetEvaluation
    facts: FinalFactSnapshot


@router.post("/rules/evaluate", operation_id="evaluateFacts")
def evaluate(body: FactTrial) -> RuleEvaluationResult:
    compiled, rule = compile_trial_rule(body.snapshot_json, body.target.rule_ref)
    if (
        body.target.category_id != rule.category_id
        or body.target.applicable_subject_ref not in rule.applicable_subject_refs
        or body.target.target_kind not in rule.target_kinds
    ):
        raise ValueError("target and issued rule differ")
    return evaluate_rule(compiled, body.target, body.facts)


class Build(Source):
    engineering_manifest: BundleEngineeringManifest
    graph_settings: GraphCompilationSettings | None = None
    compiler_version: Literal["M2.2/1", "M3.1/2"]


class GateConflict(StrictModel):
    detail: (
        ReleaseGate
        | RevisionDiff
        | list[BundleCompileIssue]
        | list[SnapshotIssue]
        | str
    )


@router.post(
    "/bundles/compile",
    operation_id="compileRelease",
    responses={409: {"model": GateConflict}, 503: {"model": Unavailable}},
)
def build(body: Build, evidence: Evidence) -> BundleCompileResult:
    gate = release_gate(body, evidence)
    if not gate.ready:
        raise HTTPException(
            409,
            detail=gate.model_dump(mode="json"),
        )
    return compile_bundle(
        body.snapshot_json,
        compiler_version=body.compiler_version,
        engineering_manifest=body.engineering_manifest,
        graph_settings=body.graph_settings,
    )


class Bind(Build):
    expected_bundle_digest: str
    policy_lock: ComparatorPolicyLock
    unknown_policy: UnknownPolicy


@router.post(
    "/deployments/bind",
    operation_id="bindRelease",
    responses={409: {"model": GateConflict}, 503: {"model": Unavailable}},
)
def bind(
    body: Bind, evidence: Evidence, registry: Registry, policies: Policies
) -> PolicyReceipt | DeploymentBindFailure:
    result = build(body, evidence)
    if result.bundle is None:
        raise HTTPException(
            409, detail=[i.model_dump(mode="json") for i in result.errors]
        )
    bound = bind_deployment(
        result.bundle,
        expected_bundle_digest=body.expected_bundle_digest,
        policy_lock=body.policy_lock,
        registry=registry,
    )
    if isinstance(bound, DeploymentBindFailure):
        return bound
    return policies.register(bound, result.bundle, body.unknown_policy)


class DispatchPolicy(StrictModel):
    policy_digest: str
    judgment: RuleJudgment


@router.post("/deployments/disposition", operation_id="resolveDisposition")
def disposition(body: DispatchPolicy, policies: Policies) -> UnknownDisposition:
    return policies.resolve(body.policy_digest, body.judgment)


class Compare(StrictModel):
    asset_type: AssetType
    before: AssetVersionRef
    after: AssetVersionRef


@router.post("/assets/diff", operation_id="compareRevisions")
def compare(body: Compare, library: Library) -> RevisionDiff:
    return compare_versions(library, body.asset_type, body.before, body.after)


class RevisionSwitch(Compare):
    candidate_snapshot_json: str


@router.post(
    "/assets/check-switch",
    operation_id="checkRevisionSwitch",
    responses={409: {"model": GateConflict}, 503: {"model": Unavailable}},
)
def check_switch(body: RevisionSwitch, library: Library) -> RevisionDiff:
    diff = compare(body, library)
    read = validate_declarative_snapshot(body.candidate_snapshot_json, read_version=1)
    if read.snapshot is None:
        raise HTTPException(
            409, detail=[i.model_dump(mode="json") for i in read.issues]
        )
    selected = [
        a.asset_ref
        for a in [*read.snapshot.assets, read.snapshot.release]
        if a.asset_type == body.asset_type
    ]
    if body.after not in selected:
        raise HTTPException(
            409, detail="candidate_release_does_not_select_requested_revision"
        )
    published = read.published_inputs
    assert published is not None
    path_issues = check_active_rule_paths(published)
    if path_issues:
        raise HTTPException(
            409, detail=[i.model_dump(mode="json") for i in path_issues]
        )
    if not consumers_rebound(library, diff, read.snapshot.release):
        raise HTTPException(409, detail=diff.model_dump(mode="json"))
    return diff
