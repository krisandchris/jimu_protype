"""Compare exact stored revisions without rewriting consumers' locked references."""

import json
from difflib import unified_diff

from jimu.contracts import AssetVersionRef, StrictModel
from jimu.contracts.snapshot_values import AssetType

from .assets import (
    QuestionDefinition,
    RuleDefinition,
    SubjectDefinition,
    ToolCapabilityDefinition,
)
from .impact_gate import BreakingImpact, breaking_change
from .library import AssetImpact, AssetLibrary, LibraryError
from .snapshot import ScenarioReleaseSpec


class RevisionDiff(StrictModel):
    before: AssetVersionRef
    after: AssetVersionRef
    downstream: AssetImpact
    changes: list[str]
    prompt_diff: list[str]
    broken_paths: list[BreakingImpact]
    switch_blocked: bool


def _lines(value: object) -> list[str]:
    return json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True).splitlines()


def _prompt_lines(value: object, path: str = "") -> list[str]:
    if isinstance(value, dict) and value:
        return [
            line
            for k in sorted(value)
            for line in _prompt_lines(
                value[k], path + "/" + k.replace("~", "~0").replace("/", "~1")
            )
        ]
    if isinstance(value, list) and value:
        return [
            line
            for i, v in enumerate(value)
            for line in _prompt_lines(v, f"{path}/{i}")
        ]
    if isinstance(value, str):
        return [
            f"{path}  {json.dumps(s, ensure_ascii=False)}" for s in value.split("\n")
        ]
    return [f"{path}  {json.dumps(value, ensure_ascii=False)}"]


def compare_versions(
    library: AssetLibrary,
    kind: AssetType,
    before: AssetVersionRef,
    after: AssetVersionRef,
) -> RevisionDiff:
    if before.asset_id != after.asset_id:
        raise LibraryError("different_assets", "select revisions of one asset")
    if kind == "scenario":
        # Releases are roots; the declaration library stores them separately.
        left_view = library.read_release(before).snapshot
        right_view = library.read_release(after).snapshot
        assert left_view is not None and right_view is not None
        return RevisionDiff(
            before=before,
            after=after,
            downstream=AssetImpact(references=[], releases=[]),
            broken_paths=[],
            changes=list(
                unified_diff(
                    _lines(left_view.release.model_dump(mode="json")),
                    _lines(right_view.release.model_dump(mode="json")),
                    lineterm="",
                )
            ),
            prompt_diff=[],
            switch_blocked=False,
        )
    old = library.get_asset(kind, before)
    new = library.get_asset(kind, after)
    impact = library.impact(kind, before)
    broken = []
    shared = (QuestionDefinition, ToolCapabilityDefinition, SubjectDefinition)
    if isinstance(old, shared) and isinstance(new, shared):
        for use in impact.references:
            if use.source_type != "rule":
                continue
            rule = library.get_asset("rule", use.source_ref)
            assert isinstance(rule, RuleDefinition)
            reason = breaking_change(old, new, rule, use.path, use.field_key)
            if reason is not None:
                broken.append(
                    BreakingImpact(
                        asset_type=old.asset_type,
                        before=before,
                        candidate=after,
                        rule_ref=rule.asset_ref,
                        path=use.path,
                        field_key=use.field_key,
                        reason=reason,
                    )
                )
    left, right = old.model_dump(mode="json"), new.model_dump(mode="json")
    return RevisionDiff(
        before=before,
        after=after,
        downstream=impact,
        broken_paths=broken,
        changes=list(unified_diff(_lines(left), _lines(right), lineterm="")),
        prompt_diff=list(
            unified_diff(
                _prompt_lines(left.get("structured_prompt")),
                _prompt_lines(right.get("structured_prompt")),
                lineterm="",
            )
        ),
        switch_blocked=bool(broken),
    )


def consumers_rebound(
    library: AssetLibrary, diff: RevisionDiff, candidate: ScenarioReleaseSpec
) -> bool:
    # Historical consumers keep their old locks. A switch in their scene must
    # account for each affected category, even when the candidate omits a rule.
    broken_refs = {impact.rule_ref for impact in diff.broken_paths}
    new_rules = {c.category_id: c.rule_ref for c in candidate.categories}
    for prior in diff.downstream.releases:
        if not broken_refs or prior.asset_id != candidate.scenario_id:
            continue
        original = library.read_release(prior).snapshot
        assert original is not None
        for category in original.release.categories:
            if category.rule_ref in broken_refs:
                replacement = new_rules.get(category.category_id)
                if (
                    replacement is None
                    or replacement.asset_id != category.rule_ref.asset_id
                    or replacement == category.rule_ref
                ):
                    return False
    return True
