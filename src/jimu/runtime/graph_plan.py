"""Build both catalog identities and project rule-local data reads onto this image."""

from collections import defaultdict

from jimu.contracts import (
    CatalogIndexMapping,
    CompiledBundle,
    DependencyRead,
    GraphImagePlan,
    GroundingCandidates,
    GroundingResult,
    GroundingRow,
    ImageTargetCatalog,
    MatchedRuleSet,
    PhysicalDependencyEdge,
    RuleTargetEvaluation,
    TargetReferenceEntry,
)
from jimu.contracts.base import revalidate
from jimu.contracts.canonical import digest
from jimu.contracts.graph_engineering import GraphEngineeringManifest
from jimu.contracts.n02_task import project_evaluations

from .bundle_planner import plan_bundle_image
from .dispatch import Dispatch


def index_grounding(value: GroundingResult | GroundingCandidates) -> GroundingResult:
    if isinstance(value, GroundingResult):
        return revalidate(GroundingResult, value)
    candidates = revalidate(GroundingCandidates, value)
    reserved = {
        r.target_ref_index for r in candidates.rows if r.target_ref_index is not None
    }
    next_index = 0
    rows = []
    for row in sorted(
        candidates.rows, key=lambda r: (r.target_kind, r.target_instance_id)
    ):
        index = row.target_ref_index
        if index is None:
            while next_index in reserved:
                next_index += 1
            index = next_index
            next_index += 1
        rows.append(
            GroundingRow.model_validate(row.model_dump() | {"target_ref_index": index})
        )
    return GroundingResult(image_execution_id=candidates.image_execution_id, rows=rows)


def verify_matches(d: Dispatch, matched: MatchedRuleSet) -> None:
    allowed = {r.rule_ref: set(r.applicable_subject_refs) for r in d.bundle.rules}
    if any(
        m.rule_ref not in allowed or not set(m.subject_refs) <= allowed[m.rule_ref]
        for m in matched.matches
    ):
        raise ValueError("unlocked N02 rule or subject")


def plan_graph_image(
    d: Dispatch,
    matched: MatchedRuleSet,
    grounding: GroundingResult,
    *,
    evaluations: list[RuleTargetEvaluation] | None = None,
) -> GraphImagePlan:
    return project_graph_plan(
        d.bundle,
        d.manifest,
        matched,
        grounding,
        image=d.image.image_execution_id,
        image_digest=d.image.image_input_digest,
        deployment_digest=d.bound.deployment_digest,
        evaluations=evaluations,
    )


def project_graph_plan(
    bundle: CompiledBundle,
    manifest: GraphEngineeringManifest,
    matched: MatchedRuleSet,
    grounding: GroundingResult,
    *,
    image: str,
    image_digest: str,
    deployment_digest: str,
    evaluations: list[RuleTargetEvaluation] | None = None,
) -> GraphImagePlan:
    matched = revalidate(type(matched), matched)
    g = revalidate(GroundingResult, grounding)
    profiles = {p.subject_ref for p in manifest.graph.grounding_profiles}
    if g.image_execution_id != image or any(
        r.subject_ref not in profiles for r in g.rows
    ):
        raise ValueError("foreign grounding image or subject")
    rules = {r.rule_ref: r for r in bundle.rules}
    actual = project_evaluations(bundle, matched, g)
    if evaluations is not None:

        def actual_key(e: RuleTargetEvaluation) -> tuple[str, str]:
            return e.target_instance_id, e.category_id

        if sorted(actual, key=actual_key) != sorted(
            (revalidate(RuleTargetEvaluation, e) for e in evaluations), key=actual_key
        ):
            raise ValueError("evaluation differs from grounding or matched rule")
    rows = [
        TargetReferenceEntry.model_validate(
            t.model_dump(include=set(TargetReferenceEntry.model_fields))
        )
        for t in g.rows
    ]
    targets = ImageTargetCatalog(
        image_execution_id=image, entries=rows, catalog_digest=g.catalog_digest
    )
    base = plan_bundle_image(
        bundle,
        target_catalog=targets,
        active_evaluations=actual,
        planner_version="M3.1/2",
    )
    active = {e.target_instance_id for e in actual}
    selected = [t for t in rows if t.target_instance_id in active]
    issued = ImageTargetCatalog(
        image_execution_id=image,
        entries=selected,
        catalog_digest=digest(["M3.1/n06-targets/1", image, selected]),
    )
    mapping = [
        CatalogIndexMapping(
            target_instance_id=t.target_instance_id,
            grounding_index=t.target_ref_index,
            n06_index=t.target_ref_index if t.target_instance_id in active else None,
        )
        for t in rows
    ]
    map_digest = digest(["M3.1/catalog-map/1", image, mapping])
    entries = {
        (e.template_step_id, e.target_instance_id): e for e in base.tool_plan.entries
    }
    templates = {t.template_step_id: t for t in bundle.n05_plan.steps}
    data: dict[tuple[str, str], dict[tuple[str, str, str], DependencyRead]] = (
        defaultdict(dict)
    )
    for ev in actual:
        steps = {
            b.step_key: b.template_step_id for b in rules[ev.rule_ref].tool_bindings
        }
        for edge in manifest.graph.data_edges:
            if edge.rule_ref != ev.rule_ref:
                continue

            def entry(local: str) -> str:
                step = templates[steps[local]]
                return entries[
                    step.template_step_id,
                    ev.target_instance_id if step.tool_scope == "TARGET" else None,
                ].entry_id

            reads = data[entry(edge.step_key), entry(edge.predecessor_step)]
            for read in edge.reads:
                reads[read.consumer_input_path, read.fact_key, read.use] = read
    edges = []
    for e in base.tool_plan.entries:
        for parent in e.dependency_entry_ids:
            values = data.get((e.entry_id, parent), {})
            edges.append(
                PhysicalDependencyEdge(
                    predecessor_entry_id=parent,
                    successor_entry_id=e.entry_id,
                    kind="data" if values else "order_only",
                    reads=[values[k] for k in sorted(values)],
                )
            )
    edge_digest = digest(["M3.1/physical-edges/1", edges])
    plan_digest = digest(
        [
            "M3.1/image-plan/1",
            image,
            deployment_digest,
            bundle.bundle_digest,
            image_digest,
            base.target_planning_snapshot_hash,
            g.catalog_digest,
            issued.catalog_digest,
            map_digest,
            edge_digest,
        ]
    )
    return GraphImagePlan(
        deployment_digest=deployment_digest,
        image_input_digest=image_digest,
        base=base,
        grounding_catalog=g,
        n06_request_catalog=issued,
        index_mapping=mapping,
        mapping_digest=map_digest,
        edges=edges,
        edge_digest=edge_digest,
        plan_digest=plan_digest,
    )
