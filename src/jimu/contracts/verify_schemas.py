"""Check the frozen examples and export public validation schemas to stdout."""

import argparse
import json
import sys
from importlib import import_module
from inspect import getmembers, isclass
from pathlib import Path
from pkgutil import walk_packages

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import JsonSchemaValue

from jimu import contracts
from jimu.contracts import base, wp_a2_runtime, wp_a2_wire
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


def export_schemas() -> dict[str, JsonSchemaValue]:
    schemas = {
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
    missing = M1_2_REQUIRED_SCHEMAS.difference(schemas)
    if missing:
        raise ValueError(f"missing required M1.2 schemas: {', '.join(sorted(missing))}")
    for qualified in sorted(M1_2_REQUIRED_SCHEMAS):
        module_name, _, name = qualified.rpartition(".")
        if name not in contracts.__all__ or getattr(
            contracts, name, None
        ) is not getattr(import_module(module_name), name):
            raise ValueError(f"missing public M1.2 export: {qualified}")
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


if __name__ == "__main__":
    main()
