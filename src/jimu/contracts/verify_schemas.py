"""Check the frozen examples and export public validation schemas to stdout."""

import argparse
import json
import sys
from collections.abc import Sequence
from importlib import import_module
from importlib.abc import MetaPathFinder
from inspect import getmembers, isclass
from pathlib import Path
from pkgutil import walk_packages
from types import ModuleType

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import JsonSchemaValue

from jimu import contracts
from jimu.contracts import (
    base,
    wp_a1_ast,
    wp_a1_trace,
    wp_a1_types,
    wp_a2_runtime,
    wp_a2_wire,
)
from jimu.contracts._golden import verify_fixtures

# Independent milestone inventory. Removing an implementation and its re-export
# must still fail the gate. Mirror this scope in docs/contracts/DECISIONS_M1_2.md.
M1_2_REQUIRED_SCHEMAS = frozenset(
    {
        "jimu.contracts.base.AssetVersionRef",
        "jimu.contracts.base.FiniteScore",
        "jimu.contracts.base.StrictModel",
        "jimu.contracts.evaluation.ResolvedFactRef",
        "jimu.contracts.evaluation.RuleTargetEvaluation",
        "jimu.contracts.wp_a2_runtime.BundleCategoryCatalog",
        "jimu.contracts.wp_a2_runtime.BundleCategoryEntry",
        "jimu.contracts.wp_a2_runtime.EvidenceRef",
        "jimu.contracts.wp_a2_runtime.IsolatedCategoryRecord",
        "jimu.contracts.wp_a2_runtime.N06RankingPolicy",
        "jimu.contracts.wp_a2_runtime.NonViolationMappingAudit",
        "jimu.contracts.wp_a2_runtime.NonViolationMappingPolicy",
        "jimu.contracts.wp_a2_runtime.ObservationFactEvidenceRef",
        "jimu.contracts.wp_a2_runtime.ResolvedCategoryCandidate",
        "jimu.contracts.wp_a2_runtime.RuntimeRankedCategory",
        "jimu.contracts.wp_a2_runtime.RuntimeTargetReferenceCatalog",
        "jimu.contracts.wp_a2_runtime.TargetJEVJudgment",
        "jimu.contracts.wp_a2_runtime.TargetReferenceEntry",
        "jimu.contracts.wp_a2_runtime.ToolFactEvidenceRef",
        "jimu.contracts.wp_a2_runtime.VisualRegionRef",
        "jimu.contracts.wp_a2_validation.IndexedEvidence",
        "jimu.contracts.wp_a2_validation.N06RequestContext",
        "jimu.contracts.wp_a2_validation.TargetValidationOutcome",
        "jimu.contracts.wp_a2_wire.FiniteUnitFloat",
        "jimu.contracts.wp_a2_wire.N06RawEnvelope",
        "jimu.contracts.wp_a2_wire.N06RawModelOutput",
        "jimu.contracts.wp_a2_wire.RawCategoryEvidence",
        "jimu.contracts.wp_a2_wire.RawRankedCategory",
        "jimu.contracts.wp_a2_wire.RawTargetJEVResult",
        "jimu.contracts.wp_a3_evidence.CategoryEvidenceCompleteness",
        "jimu.contracts.wp_a3_evidence.CompiledRuleFieldDependency",
        "jimu.contracts.wp_a3_evidence.CompiledRuleToolDependency",
        "jimu.contracts.wp_a3_evidence.EvidenceDependencyRef",
        "jimu.contracts.wp_a4_ast.CategoryCoverage",
        "jimu.contracts.wp_a4_ast.RuleJudgment",
        "jimu.contracts.wp_a4_ast.TargetASTSummary",
        "jimu.contracts.wp_a5_comparison.ComparatorInput",
        "jimu.contracts.wp_a5_comparison.ComparatorPolicyLock",
        "jimu.contracts.wp_a5_comparison.ComparisonProtocolFailure",
        "jimu.contracts.wp_a5_comparison.ComparisonProvenance",
        "jimu.contracts.wp_a5_comparison.PerCategoryDiff",
        "jimu.contracts.wp_a5_comparison.TargetComparisonResult",
        "jimu.contracts.wp_a5_comparison.TopKMetrics",
    }
)


M1_3_REQUIRED_SCHEMAS = frozenset(
    {
        "jimu.contracts.wp_a1_types.ArrayType",
        "jimu.contracts.wp_a1_types.BooleanType",
        "jimu.contracts.wp_a1_types.CanonicalType",
        "jimu.contracts.wp_a1_types.CanonicalTypeDefinition",
        "jimu.contracts.wp_a1_types.EnumType",
        "jimu.contracts.wp_a1_types.GeometryType",
        "jimu.contracts.wp_a1_types.IntegerType",
        "jimu.contracts.wp_a1_types.NumberType",
        "jimu.contracts.wp_a1_types.ObjectType",
        "jimu.contracts.wp_a1_types.StringType",
        "jimu.contracts.wp_a1_ast.ASTNode",
        "jimu.contracts.wp_a1_ast.ASTNodeBase",
        "jimu.contracts.wp_a1_ast.ArrayLiteralNode",
        "jimu.contracts.wp_a1_ast.BinaryExpressionNode",
        "jimu.contracts.wp_a1_ast.CompileError",
        "jimu.contracts.wp_a1_ast.CompiledFactBinding",
        "jimu.contracts.wp_a1_ast.CompiledRuleAST",
        "jimu.contracts.wp_a1_ast.FactFieldSchema",
        "jimu.contracts.wp_a1_ast.FactRef",
        "jimu.contracts.wp_a1_ast.FactReferenceDeclaration",
        "jimu.contracts.wp_a1_ast.FactReferenceNode",
        "jimu.contracts.wp_a1_ast.GlobalToolBinding",
        "jimu.contracts.wp_a1_ast.LiteralNode",
        "jimu.contracts.wp_a1_ast.ObservationFactRef",
        "jimu.contracts.wp_a1_ast.OperandConstraint",
        "jimu.contracts.wp_a1_ast.OperatorSignature",
        "jimu.contracts.wp_a1_ast.OperatorSpec",
        "jimu.contracts.wp_a1_ast.ProducerSchema",
        "jimu.contracts.wp_a1_ast.RuleASTDefinition",
        "jimu.contracts.wp_a1_ast.RuleCompileContext",
        "jimu.contracts.wp_a1_ast.RuleCompileResult",
        "jimu.contracts.wp_a1_ast.RuleToolStep",
        "jimu.contracts.wp_a1_ast.TargetToolBinding",
        "jimu.contracts.wp_a1_ast.ToolBinding",
        "jimu.contracts.wp_a1_ast.ToolFactRef",
        "jimu.contracts.wp_a1_ast.UnaryExpressionNode",
        "jimu.contracts.wp_a1_trace.ASTNodeTrace",
        "jimu.contracts.wp_a1_trace.FinalFactRecord",
        "jimu.contracts.wp_a1_trace.FinalFactSnapshot",
        "jimu.contracts.wp_a1_trace.FinalToolOutcome",
        "jimu.contracts.wp_a1_trace.RuleEvaluationResult",
        "jimu.contracts.wp_a1_trace.RuleToolEntryBinding",
        "jimu.contracts.wp_a1_trace.RuleTrace",
        "jimu.contracts.wp_a1_trace.RuleTraceFact",
        "jimu.contracts.wp_a1_trace.TargetASTExecution",
        "jimu.contracts.wp_a1_trace.TruthValue",
        "jimu.contracts.wp_a1_trace.TruthValueModel",
    }
)


# M2.1 reuses shared value types. Declaration schemas live in control_plane.
M2_1_REQUIRED_SCHEMAS: frozenset[str] = frozenset()


M2_2_REQUIRED_SCHEMAS = frozenset(
    {
        "jimu.contracts.snapshot_values.CanonicalSnapshotModel",
        "jimu.contracts.snapshot_values.ImmutableModel",
        "jimu.contracts.image_plan.ImageTargetCatalog",
        "jimu.contracts.engineering_manifest.BundleEngineeringManifest",
        "jimu.contracts.engineering_manifest.BundleSceneHook",
        "jimu.contracts.engineering_manifest.ImageQualityPolicy",
        "jimu.contracts.image_plan.BundleImagePlan",
        "jimu.contracts.image_plan.ObservationTask",
        "jimu.contracts.bundle.BundleAssetLock",
        "jimu.contracts.bundle.CompiledRuleSpec",
        "jimu.contracts.bundle.CompiledBundle",
        "jimu.contracts.bundle.BundleCompileIssue",
        "jimu.contracts.bundle.BundleCompileResult",
        "jimu.contracts.compiled_plans.CompiledQuestionField",
        "jimu.contracts.compiled_plans.CompiledQuestionEntry",
        "jimu.contracts.compiled_plans.BundleQuestionCatalog",
        "jimu.contracts.compiled_plans.CompiledRuleQuestionBinding",
        "jimu.contracts.compiled_plans.ObservationDependencySource",
        "jimu.contracts.compiled_plans.CompiledObservation",
        "jimu.contracts.compiled_plans.CompiledN04Plan",
        "jimu.contracts.compiled_plans.RuleStepSource",
        "jimu.contracts.compiled_plans.CompiledToolBinding",
        "jimu.contracts.compiled_plans.CompiledToolPlanStep",
        "jimu.contracts.compiled_plans.CompiledN05Plan",
        "jimu.contracts.tool_execution_plan.ToolPlanEntry",
        "jimu.contracts.tool_execution_plan.ExecutableToolPlan",
        "jimu.contracts.wp_a1_ast.RuleQuestionScope",
    }
)


M3_1_REQUIRED_SCHEMAS = frozenset(
    {
        "jimu.contracts.observation_visual.ObservationMark",
        "jimu.contracts.observation_visual.ObservationVisualView",
        "jimu.contracts.observation_visual.SoMMember",
        "jimu.contracts.source_revisions.RuleRevisionBody",
        "jimu.contracts.source_revisions.SourceQuestionDependency",
        "jimu.contracts.source_revisions.SourceToolOutput",
        "jimu.contracts.source_revisions.SourceToolStep",
        "jimu.contracts.source_revisions.ToolRevisionBody",
        "jimu.contracts.adapter_io.AdapterFailure",
        "jimu.contracts.adapter_io.AdapterResponse",
        "jimu.contracts.adapter_io.ContentReference",
        "jimu.contracts.adapter_io.GroundingInput",
        "jimu.contracts.adapter_io.GroundingReply",
        "jimu.contracts.adapter_io.JEVInput",
        "jimu.contracts.adapter_io.LogicalNodeRequest",
        "jimu.contracts.adapter_io.NodeAdapterRequest",
        "jimu.contracts.adapter_io.ObservationInput",
        "jimu.contracts.adapter_io.OperationalMetadata",
        "jimu.contracts.adapter_io.PendingCallKey",
        "jimu.contracts.adapter_io.QualityInput",
        "jimu.contracts.adapter_io.QualityReply",
        "jimu.contracts.adapter_io.RenderedRequest",
        "jimu.contracts.adapter_io.SceneHookInput",
        "jimu.contracts.adapter_io.SceneHookReply",
        "jimu.contracts.adapter_io.SceneHookRequest",
        "jimu.contracts.adapter_io.ToolInput",
        "jimu.contracts.adapter_io.ToolOutputValue",
        "jimu.contracts.adapter_io.ToolReply",
        "jimu.contracts.adapter_io.TriggerInput",
        "jimu.contracts.adapter_io.TriggerReply",
        "jimu.contracts.adapter_io.WireReply",
        "jimu.contracts.execution_archive.ArchiveReceipt",
        "jimu.contracts.execution_archive.DeliveryCheckpoint",
        "jimu.contracts.execution_archive.DeliverySeal",
        "jimu.contracts.execution_archive.ExpectedTargetAST",
        "jimu.contracts.execution_archive.PublishedDelivery",
        "jimu.contracts.execution_archive.ImageExecutionArchive",
        "jimu.contracts.execution_archive.ImageExecutionProtocolFailure",
        "jimu.contracts.execution_archive.ImageInferenceResult",
        "jimu.contracts.execution_archive.N01TechnicalFailure",
        "jimu.contracts.execution_archive.N06Observation",
        "jimu.contracts.execution_archive.NodeExecutionRecord",
        "jimu.contracts.execution_archive.SceneHookReceipt",
        "jimu.contracts.graph_engineering.BoundDeployment",
        "jimu.contracts.graph_engineering.DependencyRead",
        "jimu.contracts.graph_engineering.DeploymentBindFailure",
        "jimu.contracts.graph_engineering.ExecutionConfig",
        "jimu.contracts.graph_engineering.GraphCompilationSettings",
        "jimu.contracts.graph_engineering.GraphEngineeringManifest",
        "jimu.contracts.graph_engineering.GroundingProfile",
        "jimu.contracts.graph_engineering.HookSchedule",
        "jimu.contracts.graph_engineering.LocalDataEdge",
        "jimu.contracts.graph_engineering.NodeAdapterBinding",
        "jimu.contracts.graph_engineering.PromptProjection",
        "jimu.contracts.graph_engineering.RegistrySnapshotRef",
        "jimu.contracts.graph_engineering.RuleSelectionSemantics",
        "jimu.contracts.graph_engineering.ToolCapabilityProjection",
        "jimu.contracts.graph_engineering.ToolOutputContract",
        "jimu.contracts.image_execution.ArchiveConflictDetail",
        "jimu.contracts.image_execution.CatalogIndexMapping",
        "jimu.contracts.image_execution.ExecutionIssue",
        "jimu.contracts.image_execution.GraphImagePlan",
        "jimu.contracts.image_execution.GroundingCandidateRow",
        "jimu.contracts.image_execution.GroundingCandidates",
        "jimu.contracts.image_execution.GroundingResult",
        "jimu.contracts.image_execution.GroundingRow",
        "jimu.contracts.image_execution.ImageExecutionInput",
        "jimu.contracts.image_execution.ImageQualityAssessment",
        "jimu.contracts.image_execution.MatchedRuleSet",
        "jimu.contracts.image_execution.PhysicalDependencyEdge",
        "jimu.contracts.image_execution.RuleMatch",
        "jimu.contracts.observation_execution.CapacityPreflightRecord",
        "jimu.contracts.observation_execution.ModelObservationAttemptRecord",
        "jimu.contracts.observation_execution.N04RawModelOutput",
        "jimu.contracts.observation_execution.N04RetrySummary",
        "jimu.contracts.observation_execution.ObservationAttemptRecord",
        "jimu.contracts.observation_execution.ObservationEnvelope",
        "jimu.contracts.observation_execution.ObservationTaskOutcome",
        "jimu.contracts.observation_execution.RawFieldResult",
        "jimu.contracts.observation_execution.RawObservationResult",
        "jimu.contracts.observation_execution.ZeroTaskReconciliationRecord",
        "jimu.contracts.tool_execution.N05ExecutionSummary",
        "jimu.contracts.tool_execution.PreconditionEvaluationProof",
        "jimu.contracts.tool_execution.PreconditionInput",
        "jimu.contracts.tool_execution.PredecessorRun",
        "jimu.contracts.tool_execution.ToolEntryRecord",
        "jimu.contracts.tool_execution.ToolExecutionEnvelope",
    }
)


M3_2_REQUIRED_SCHEMAS = frozenset(
    {
        "jimu.contracts.object_matching.MatchToolResult",
        "jimu.contracts.object_matching.ObjectMatchRequest",
        "jimu.contracts.object_matching.ObjectMatchResult",
        "jimu.contracts.object_matching.ObjectMatchRule",
        "jimu.contracts.object_matching.ObjectMatchTask",
        "jimu.contracts.object_matching.ObjectRuleScore",
        "jimu.contracts.object_matching.ObjectScoreRow",
        "jimu.contracts.object_matching.ObjectScoreWire",
        "jimu.contracts.object_matching.ObjectScoreWireFailure",
        "jimu.contracts.object_matching.ResolvedObjectRuleScore",
        "jimu.contracts.execution_archive.ImageObjectRuleResult",
        "jimu.contracts.execution_archive.ObjectMatchObservation",
        "jimu.contracts.execution_archive.ObjectMatchWireArchiveFailure",
        "jimu.contracts.tool_execution.ScoringToolExecution",
        "jimu.contracts.image_execution.N02JointSelection",
        "jimu.contracts.image_execution.N01TaskContext",
        "jimu.contracts.image_execution.TaskImageExecutionInput",
        "jimu.contracts.image_execution.N02TaskSubjectSelection",
        "jimu.contracts.execution_archive.TaskImageExecutionArchive",
        "jimu.contracts.image_execution.N02SubjectSelection",
        "jimu.contracts.image_execution.N02RuleScore",
        "jimu.contracts.image_execution.N02SubjectScore",
    }
)


N04_COORDINATE_REQUIRED_SCHEMAS = frozenset(
    {
        "jimu.contracts.graph_engineering.CompactExecutionConfig",
        "jimu.contracts.adapter_io.ScopedJEVInput",
        "jimu.contracts.execution_archive.ScopedObjectMatchObservation",
        "jimu.contracts.execution_archive.ScopedObjectMatchWireArchiveFailure",
        "jimu.contracts.object_matching.ObjectRuleCitations",
        "jimu.contracts.object_matching.ScopedObjectMatchRequest",
        "jimu.contracts.object_matching.ScopedObjectRuleScore",
        "jimu.contracts.observation_archive_view.ArchivedObservationAttempt",
        "jimu.contracts.observation_archive_view.ArchivedObservationDetail",
        "jimu.contracts.observation_archive_view.ObservationArchive",
        "jimu.contracts.observation_execution.RuleObservationEvidence",
        "jimu.contracts.observation_execution.RuleObservationFact",
        "jimu.contracts.observation_execution.CompactN04RetrySummary",
        "jimu.contracts.observation_execution.CompactShardRun",
        "jimu.contracts.observation_execution.GlobalObservationFact",
        "jimu.contracts.observation_execution.GlobalObservationFactRef",
        "jimu.contracts.observation_question.ModelObservationQuestion",
        "jimu.contracts.observation_question.ObservationQuestionV1",
        "jimu.contracts.observation_shards.CompactObservationInput",
        "jimu.contracts.observation_shards.ObservationOwner",
        "jimu.contracts.observation_shards.ObservationQuestionOwner",
        "jimu.contracts.observation_shards.ObservationShardAttempt",
        "jimu.contracts.observation_shards.ObservationShardPlan",
        "jimu.contracts.observation_shards.ObservationShardWire",
        "jimu.contracts.observation_shards.ObservationWireAnswer",
        "jimu.contracts.observation_shards.ObservationWireTask",
    }
)


def export_schemas() -> dict[str, JsonSchemaValue]:
    schemas = {
        "jimu.contracts.observation_execution.ObservationAttemptRecord": TypeAdapter(
            contracts.ObservationAttemptRecord
        ).json_schema(),
        "jimu.contracts.wp_a1_types.CanonicalType": TypeAdapter(
            wp_a1_types.CanonicalType
        ).json_schema(),
        "jimu.contracts.wp_a1_ast.FactRef": TypeAdapter(
            wp_a1_ast.FactRef
        ).json_schema(),
        "jimu.contracts.wp_a1_ast.ToolBinding": TypeAdapter(
            wp_a1_ast.ToolBinding
        ).json_schema(),
        "jimu.contracts.wp_a1_ast.ASTNode": TypeAdapter(
            wp_a1_ast.ASTNode
        ).json_schema(),
        "jimu.contracts.wp_a1_trace.TruthValue": TypeAdapter(
            wp_a1_trace.TruthValue
        ).json_schema(),
        f"{base.__name__}.FiniteScore": TypeAdapter(base.FiniteScore).json_schema(),
        f"{wp_a2_wire.__name__}.FiniteUnitFloat": TypeAdapter(
            wp_a2_wire.FiniteUnitFloat
        ).json_schema(),
        f"{wp_a2_runtime.__name__}.EvidenceRef": TypeAdapter(
            wp_a2_runtime.EvidenceRef
        ).json_schema(),
    }
    modules = [contracts.__name__]
    modules.extend(m.name for m in walk_packages(contracts.__path__, "jimu.contracts."))
    for module_name in modules:
        for _, model in getmembers(import_module(module_name), isclass):
            if (
                model.__module__ != module_name
                or model.__name__.startswith("_")
                or not issubclass(model, BaseModel)
            ):
                continue
            name = f"{module_name}.{model.__qualname__}"
            if not issubclass(model, base.StrictModel):
                raise TypeError(f"{name} must inherit StrictModel")
            schemas[name] = model.model_json_schema()
    for milestone, required in (
        ("M1.2", M1_2_REQUIRED_SCHEMAS),
        ("M1.3", M1_3_REQUIRED_SCHEMAS),
        ("M2.1", M2_1_REQUIRED_SCHEMAS),
        ("M2.2", M2_2_REQUIRED_SCHEMAS),
        ("M3.1", M3_1_REQUIRED_SCHEMAS),
        ("M3.2", M3_2_REQUIRED_SCHEMAS),
        ("N04 coordinate v1", N04_COORDINATE_REQUIRED_SCHEMAS),
    ):
        missing = required.difference(schemas)
        if missing:
            raise ValueError(
                f"missing required {milestone} schemas: {', '.join(sorted(missing))}"
            )
        for qualified in sorted(required):
            module_name, _, name = qualified.rpartition(".")
            if name not in contracts.__all__ or getattr(
                contracts, name, None
            ) is not getattr(import_module(module_name), name):
                raise ValueError(f"missing public {milestone} export: {qualified}")
    return schemas


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--contracts-dir", type=Path, default=Path("docs/contracts"))
    args = parser.parse_args()
    schemas = export_schemas()
    count = verify_fixtures(args.contracts_dir)
    print(json.dumps(dict(sorted(schemas.items())), indent=2, allow_nan=False))
    print(
        f"Verified {len(schemas)} schemas and {count} golden fixture pairs.",
        file=sys.stderr,
    )


class _LayerImportAudit(MetaPathFinder):
    """Observe all module resolutions during the standalone schema gate."""

    def __init__(self) -> None:
        self.attempts: set[str] = set()

    @staticmethod
    def forbidden(name: str) -> bool:
        return ".".join(name.split(".")[:2]) in {
            "jimu.control_plane",
            "jimu.compiler",
            "jimu.runtime",
        }

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> None:
        if self.forbidden(fullname):
            self.attempts.add(fullname)

    def verify(self) -> None:
        loaded = sorted(name for name in sys.modules if self.forbidden(name))
        report = json.dumps({"loaded": loaded, "imports": sorted(self.attempts)})
        if loaded or self.attempts:
            raise RuntimeError(f"Schema import audit failed: {report}")
        print(f"Schema import audit {report}", file=sys.stderr)


if __name__ == "__main__":
    audit = _LayerImportAudit()
    sys.meta_path.insert(0, audit)
    try:
        main()
    finally:
        sys.meta_path.remove(audit)
        audit.verify()
