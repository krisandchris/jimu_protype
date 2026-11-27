"""WP-A3 completeness for one category's compiled, final-attempt dependency facts."""

from jimu.contracts import (
    AssetVersionRef,
    CategoryEvidenceCompleteness,
    EvidenceDependencyRef,
)
from jimu.contracts.base import require_unique


def assess_category_evidence(
    *,
    image_execution_id: str,
    target_instance_id: str,
    category_id: str,
    rule_ref: AssetVersionRef,
    dependencies: list[EvidenceDependencyRef],
    n04_final_attempt_id: str | None,
    n05_execution_id: str | None,
) -> CategoryEvidenceCompleteness:
    """Partition already resolved final N04/N05 facts within a single evaluation."""
    require_unique(((d.source, d.dependency_id) for d in dependencies), "dependency")
    failures = sorted(
        (
            d
            for d in dependencies
            if d.fact_status in {"MISSING", "ERROR", "UNAVAILABLE"}
        ),
        key=lambda d: (d.source, d.dependency_id),
    )
    required = sum(d.required for d in dependencies)
    optional = len(dependencies) - required
    required_failed = sum(d.required for d in failures)
    optional_failed = len(failures) - required_failed
    return CategoryEvidenceCompleteness(
        image_execution_id=image_execution_id,
        target_instance_id=target_instance_id,
        category_id=category_id,
        rule_ref=rule_ref,
        n04_final_attempt_id=n04_final_attempt_id,
        n05_execution_id=n05_execution_id,
        status="UNAVAILABLE"
        if required_failed
        else "PARTIAL"
        if optional_failed
        else "COMPLETE",
        required_dependency_count=required,
        required_valid_count=required - required_failed,
        required_failed_count=required_failed,
        optional_dependency_count=optional,
        optional_valid_count=optional - optional_failed,
        optional_failed_count=optional_failed,
        missing_dependency_refs=[d for d in failures if d.fact_status == "MISSING"],
        error_dependency_refs=[d for d in failures if d.fact_status == "ERROR"],
        unavailable_dependency_refs=[
            d for d in failures if d.fact_status == "UNAVAILABLE"
        ],
    )
