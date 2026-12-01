"""Check an exact authoring release and report all independent integrity failures."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Hashable, Iterable, Iterator, Mapping
from typing import Literal, Self, TypeAlias, get_args, overload

from pydantic import TypeAdapter, ValidationError, model_validator

from jimu.contracts import (
    AssetVersionRef,
    CanonicalSnapshotModel,
    FactReferenceDeclaration,
    ObservationFactRef,
    StrictModel,
)
from jimu.contracts.wp_a1_types import AUDIT_INTEGER_DIGITS

from ._values import AssetType, VersionedDeclaration, declaration_input
from .assets import (
    PromptMasterDefinition,
    QuestionDefinition,
    RuleDefinition,
    SubjectDefinition,
    ToolCapabilityDefinition,
)
from .hashing import compute_content_hash
from .publication_v1 import PublicationInput, PublishedSnapshotV1, _project_release
from .snapshot import AuthoringAsset, DeclarativeSnapshot, ScenarioReleaseSpec

IssueCode: TypeAlias = Literal[
    "invalid_declaration",
    "duplicate_asset",
    "conflicting_asset_content",
    "subject_version_conflict",
    "subject_parent_cycle",
    "question_version_conflict",
    "tool_version_conflict",
    "asset_version_conflict",
    "content_hash_mismatch",
    "reference_hash_mismatch",
    "missing_reference",
    "ambiguous_reference",
    "unselected_asset",
    "unselected_reference",
    "duplicate_reference",
    "lifecycle_not_published",
    "category_rule_mismatch",
    "category_not_unique",
    "rule_not_unique",
    "orphan_rule",
    "unknown_active_category",
    "scope_mismatch",
    "invalid_step_dependency",
    "undeclared_producer",
]


class SnapshotIssue(StrictModel):
    code: IssueCode
    path: str
    detail: str
    asset_type: AssetType | None = None
    asset_id: str | None = None
    version: str | None = None
    reference: AssetVersionRef | None = None


def _issue_key(issue: SnapshotIssue) -> tuple[str, ...]:
    ref = issue.reference
    return (
        issue.code,
        issue.asset_type or "",
        issue.asset_id or "",
        issue.version or "",
        issue.path,
        ref.asset_id if ref else "",
        ref.version if ref else "",
        ref.content_hash if ref else "",
        issue.detail,
    )


_Key: TypeAlias = tuple[AssetType, str, str]
_Use: TypeAlias = tuple[AssetType, str, AssetVersionRef]
_CONFLICT: dict[AssetType, IssueCode] = {
    "subject": "subject_version_conflict",
    "question": "question_version_conflict",
    "tool": "tool_version_conflict",
}


def _members(release: ScenarioReleaseSpec) -> Iterator[_Use]:
    groups: list[tuple[AssetType, str, list[AssetVersionRef]]] = [
        ("subject", "subject_refs", release.subject_refs),
        ("question", "question_refs", release.question_refs),
        ("tool", "tool_refs", release.tool_refs),
        ("prompt_master", "prompt_master_refs", release.prompt_master_refs),
        ("shared_component", "component_refs", release.component_refs),
    ]
    for kind, path, refs in groups:
        for ref in refs:
            yield kind, path, ref
    for category in release.categories:
        yield "rule", f"categories[{category.category_id}].rule_ref", category.rule_ref
    yield "ranking_policy", "ranking_policy_ref", release.ranking_policy_ref
    yield "mapping_policy", "mapping_policy_ref", release.mapping_policy_ref


def _written_fact_refs(value: object) -> Iterator[FactReferenceDeclaration]:
    """Visit explicit asset pointers. No operator, field type or Required inference."""
    if isinstance(value, FactReferenceDeclaration):
        yield value
    elif isinstance(value, StrictModel):
        for field in type(value).model_fields:
            yield from _written_fact_refs(getattr(value, field))
    elif isinstance(value, list):
        for item in value:
            yield from _written_fact_refs(item)


class _IntegrityCheck:
    def __init__(
        self, release: ScenarioReleaseSpec | None, assets: Iterable[AuthoringAsset]
    ) -> None:
        self.release = release
        self.issues: set[SnapshotIssue] = set()
        self.bodies: dict[_Key, list[VersionedDeclaration]] = defaultdict(list)
        self.actual: dict[_Key, set[str]] = defaultdict(set)
        self.versions: dict[tuple[AssetType, str], set[str]] = defaultdict(set)
        self.members = list(_members(release)) if release is not None else []
        self.selected = {
            (kind, ref.asset_id, ref.version) for kind, _, ref in self.members
        }
        if release is not None:
            self.check_body(release)
        for asset in assets:
            key = (asset.asset_type, asset.asset_id, asset.version)
            self.bodies[key].append(asset)
            self.versions[key[:2]].add(asset.version)
            self.actual[key].add(self.check_body(asset))

    def issue(
        self,
        code: IssueCode,
        owner: VersionedDeclaration | None,
        path: str,
        detail: str,
        ref: AssetVersionRef | None = None,
    ) -> None:
        self.issues.add(
            SnapshotIssue(
                code=code,
                asset_type=owner.asset_type if owner else None,
                asset_id=owner.asset_id if owner else None,
                version=owner.version if owner else None,
                path=path,
                detail=detail,
                reference=ref,
            )
        )

    def check_body(self, asset: VersionedDeclaration) -> str:
        actual = compute_content_hash(asset)
        if asset.content_hash != actual:
            self.issue(
                "content_hash_mismatch",
                asset,
                "content_hash",
                f"declared {asset.content_hash}, computed {actual}",
            )
        if asset.lifecycle_status != "published":
            self.issue(
                "lifecycle_not_published",
                asset,
                "lifecycle_status",
                asset.lifecycle_status,
            )
        return actual

    def resolve(
        self,
        owner: VersionedDeclaration,
        use: _Use,
    ) -> VersionedDeclaration | None:
        kind, path, ref = use
        key = (kind, ref.asset_id, ref.version)
        self.versions[kind, ref.asset_id].add(ref.version)
        if self.release is not None and key not in self.selected:
            self.issue("unselected_reference", owner, path, kind, ref)
        rows = self.bodies.get(key, [])
        if not rows:
            self.issue("missing_reference", owner, path, kind, ref)
            return None
        if len(rows) != 1:
            self.issue("ambiguous_reference", owner, path, kind, ref)
            return None
        if self.actual[key] != {ref.content_hash}:
            self.issue(
                "reference_hash_mismatch",
                owner,
                path,
                f"computed {kind} digest {min(self.actual[key])}",
                ref,
            )
            return None
        return rows[0]

    def duplicates(
        self, owner: VersionedDeclaration, path: str, values: Iterable[Hashable]
    ) -> None:
        for key, count in Counter(values).items():
            if count > 1:
                self.issue(
                    "duplicate_reference", owner, path, f"{key} occurs {count} times"
                )

    def subject_cycles(self, subjects: Mapping[str, SubjectDefinition]) -> None:
        visited: set[str] = set()
        for start in subjects:
            path: list[str] = []
            current: str | None = start
            while (
                current is not None and current in subjects and current not in visited
            ):
                visited.add(current)
                path.append(current)
                current = subjects[current].parent_subject_id
            if current is None or current not in path:
                continue
            cycle = path[path.index(current) :]
            # Preserve the parent edges, with the same first ID from every start.
            first = min(cycle)
            pivot = cycle.index(first)
            self.issue(
                "subject_parent_cycle",
                subjects[first],
                "parent_subject_id",
                " -> ".join(cycle[pivot:] + cycle[:pivot] + [first]),
            )

    def categories(self, release: ScenarioReleaseSpec) -> None:
        counts = Counter(c.category_id for c in release.categories)
        rule_counts = Counter(c.rule_ref.asset_id for c in release.categories)
        declarations = Counter(
            asset.category_id
            for group in self.bodies.values()
            for asset in group
            if isinstance(asset, RuleDefinition)
        )
        for category_id in counts.keys() | declarations.keys():
            selected, defined = counts[category_id], declarations[category_id]
            if selected > 1 or defined > 1:
                self.issue(
                    "category_not_unique",
                    release,
                    "categories",
                    f"{category_id}: {selected} selections, {defined} definitions",
                )
        for rule_id, count in rule_counts.items():
            if count > 1:
                self.issue(
                    "rule_not_unique",
                    release,
                    "categories",
                    f"{rule_id} occurs in {count} selections",
                )
        self.duplicates(release, "active_category_ids", release.active_category_ids)
        for category_id in set(release.active_category_ids) - counts.keys():
            self.issue(
                "unknown_active_category", release, "active_category_ids", category_id
            )
        for c in release.categories:
            for row in self.bodies.get(
                ("rule", c.rule_ref.asset_id, c.rule_ref.version), []
            ):
                if isinstance(row, RuleDefinition) and row.category_id != c.category_id:
                    self.issue(
                        "category_rule_mismatch",
                        release,
                        f"categories[{c.category_id}].rule_ref",
                        f"rule declares {row.category_id}",
                        c.rule_ref,
                    )

    def rule(self, rule: RuleDefinition) -> None:
        for ref in rule.applicable_subject_refs:
            self.resolve(rule, ("subject", "applicable_subject_refs", ref))
        self.duplicates(
            rule,
            "applicable_subject_refs",
            (r.asset_id for r in rule.applicable_subject_refs),
        )
        self.duplicates(
            rule,
            "question_dependencies",
            (d.question_ref.asset_id for d in rule.question_dependencies),
        )
        question_refs = {d.question_ref for d in rule.question_dependencies}
        for dep in rule.question_dependencies:
            path = f"question_dependencies[{dep.question_ref.asset_id}]"
            question = self.resolve(rule, ("question", path, dep.question_ref))
            if (
                dep.target_scope == "GLOBAL"
                and isinstance(question, QuestionDefinition)
                and question.single_answer is not None
            ):
                continue
            kinds = (
                {"OBJECT", "OBJECT_GROUP"}
                if dep.target_scope == "BOTH"
                else {dep.target_scope}
            )
            if not kinds.issubset(rule.target_kinds):
                self.issue(
                    "scope_mismatch", rule, path, dep.target_scope, dep.question_ref
                )
        keys = {step.step_key for step in rule.tool_plan_steps}
        self.duplicates(
            rule, "tool_plan_steps", (s.step_key for s in rule.tool_plan_steps)
        )
        for step in rule.tool_plan_steps:
            path = f"tool_plan_steps[{step.step_key}]"
            tool = self.resolve(rule, ("tool", path + ".tool_ref", step.tool_ref))
            needed = (
                {"GLOBAL"} if step.tool_scope == "GLOBAL" else set(rule.target_kinds)
            )
            if isinstance(tool, ToolCapabilityDefinition) and not needed.issubset(
                tool.supported_scopes
            ):
                self.issue(
                    "scope_mismatch",
                    rule,
                    path + ".tool_scope",
                    ", ".join(sorted(needed - set(tool.supported_scopes))),
                    step.tool_ref,
                )
            self.duplicates(
                rule, path + ".depends_on_step_keys", step.depends_on_step_keys
            )
            for predecessor in step.depends_on_step_keys:
                if predecessor not in keys or predecessor == step.step_key:
                    self.issue(
                        "invalid_step_dependency",
                        rule,
                        path + ".depends_on_step_keys",
                        predecessor,
                    )

        locked_steps = {
            (s.step_key, s.tool_ref, s.tool_scope) for s in rule.tool_plan_steps
        }
        for declaration in _written_fact_refs(rule.ast_definition):
            path = f"ast_definition[{declaration.source_ast_path}]"
            fact = declaration.fact_ref
            if isinstance(fact, ObservationFactRef):
                self.resolve(rule, ("question", path, fact.question_ref))
                if fact.question_ref not in question_refs:
                    self.issue(
                        "undeclared_producer", rule, path, "question", fact.question_ref
                    )
            else:
                self.resolve(rule, ("tool", path, fact.tool_ref))
                if (
                    fact.step_key,
                    fact.tool_ref,
                    fact.binding.scope,
                ) not in locked_steps:
                    self.issue(
                        "undeclared_producer", rule, path, fact.step_key, fact.tool_ref
                    )

    def run(self) -> set[SnapshotIssue]:
        release = self.release
        subject_locks: Counter[str] = Counter()
        if release is not None:
            subject_locks.update(ref.asset_id for ref in set(release.subject_refs))
            subjects: dict[str, SubjectDefinition] = {}
            for use in self.members:
                asset = self.resolve(release, use)
                if (
                    isinstance(asset, SubjectDefinition)
                    and subject_locks[asset.subject_id] == 1
                ):
                    subjects[asset.subject_id] = asset
            self.subject_cycles(subjects)
            self.duplicates(
                release,
                "members",
                ((kind, ref.asset_id, ref.version) for kind, _, ref in self.members),
            )
            self.categories(release)
        for key, rows in self.bodies.items():
            for row in rows:
                if len(rows) > 1:
                    self.issue("duplicate_asset", row, "assets", f"{len(rows)} bodies")
                if len(self.actual[key]) > 1:
                    self.issue(
                        "conflicting_asset_content",
                        row,
                        "content_hash",
                        ", ".join(sorted(self.actual[key])),
                    )
                if release is not None and key not in self.selected:
                    code: IssueCode = (
                        "orphan_rule"
                        if isinstance(row, RuleDefinition)
                        else "unselected_asset"
                    )
                    self.issue(code, row, "assets", "missing release selection")
                if isinstance(row, RuleDefinition):
                    self.rule(row)
                elif isinstance(row, PromptMasterDefinition):
                    for ref in row.component_refs:
                        self.resolve(row, ("shared_component", "component_refs", ref))
                elif (
                    isinstance(row, SubjectDefinition)
                    and row.parent_subject_id is not None
                    and release is not None
                    and row.parent_subject_id not in subject_locks
                ):
                    self.issue(
                        "missing_reference",
                        row,
                        "parent_subject_id",
                        row.parent_subject_id,
                    )
        for (kind, asset_id), versions in self.versions.items():
            if len(versions) > 1:
                self.issue(
                    _CONFLICT.get(kind, "asset_version_conflict"),
                    self.release,
                    f"{kind}[{asset_id}]",
                    ", ".join(sorted(versions)),
                )
        return self.issues


_INPUT_ASSET: TypeAdapter[AuthoringAsset] = TypeAdapter(AuthoringAsset)
_INTEGER = TypeAdapter(int)


def _parse_int(token: str) -> int:
    if len(token.removeprefix("-")) > AUDIT_INTEGER_DIGITS:
        raise ValueError("integer exceeds the audit domain")
    return _INTEGER.validate_json(token)


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON object key")
    return result


def _load_declaration_json(payload: str | bytes) -> object:
    return json.loads(payload, object_pairs_hook=_object, parse_int=_parse_int)


_ID_FIELDS = (
    "rule_id",
    "subject_id",
    "question_id",
    "tool_id",
    "policy_id",
    "scenario_id",
    "component_id",
    "master_id",
)


def _structural_path(loc: tuple[int | str, ...], raw: object) -> str:
    parts = []
    item = raw
    for key in loc:
        if isinstance(key, str):
            parts.append(key)
            if isinstance(item, Mapping) and key in item:
                item = item[key]
        else:
            item = (
                item[key] if isinstance(item, list) and 0 <= key < len(item) else None
            )
            # Use stable identities for unordered declarations in error locations.
            label = "*"
            if isinstance(item, Mapping):
                for field in (
                    *_ID_FIELDS,
                    "step_key",
                    "field_key",
                    "fact_key",
                    "category_id",
                    "asset_id",
                ):
                    if isinstance(item.get(field), str):
                        label = item[field]
                        break
            parts.append(f"[{label}]")
    return ".".join(parts) or "$"


def _structural_issues(exc: ValidationError, raw: object) -> list[SnapshotIssue]:
    issues = []
    for error in exc.errors(include_input=False, include_context=False):
        loc = error["loc"]
        owner: object = None
        if isinstance(raw, Mapping) and loc:
            if loc[0] == "release":
                owner = raw.get("release")
            elif loc[0] == "assets" and len(loc) > 1 and isinstance(loc[1], int):
                assets = raw.get("assets")
                if isinstance(assets, list) and loc[1] < len(assets):
                    owner = assets[loc[1]]
        if not isinstance(owner, Mapping):
            owner = {}
        ident = next(
            (owner[k] for k in _ID_FIELDS if isinstance(owner.get(k), str)), None
        )
        kind = owner.get("asset_type", "scenario" if loc[:1] == ("release",) else None)
        version = owner.get("version")
        issues.append(
            SnapshotIssue(
                code="invalid_declaration",
                path=_structural_path(loc, raw),
                detail=error["msg"],
                asset_type=kind if kind in get_args(AssetType) else None,
                asset_id=ident,
                version=version if isinstance(version, str) else None,
            )
        )
    return issues


def _validated_declaration(
    snapshot: PublicationInput,
) -> tuple[DeclarativeSnapshot | None, list[SnapshotIssue]]:
    if isinstance(snapshot, (str, bytes)):
        try:
            raw: object = _load_declaration_json(snapshot)
        except (ValueError, RecursionError) as exc:
            return None, [
                SnapshotIssue(code="invalid_declaration", path="$", detail=str(exc))
            ]
    else:
        try:
            raw = declaration_input(snapshot)
        except ValueError as exc:
            return None, [
                SnapshotIssue(code="invalid_declaration", path="$", detail=str(exc))
            ]
    try:
        typed = DeclarativeSnapshot.model_validate(raw)
    except ValidationError as exc:
        issues = _structural_issues(exc, raw)
        # Continue checking the independent, well-shaped bodies of a damaged envelope.
        if isinstance(raw, Mapping) and isinstance(raw.get("assets"), list):
            try:
                release: ScenarioReleaseSpec | None = (
                    ScenarioReleaseSpec.model_validate(raw.get("release"))
                )
            except ValidationError:
                release = None
            assets = []
            for row in raw["assets"]:
                try:
                    assets.append(_INPUT_ASSET.validate_python(row))
                except ValidationError:
                    continue
            issues.extend(_IntegrityCheck(release, assets).run())
    else:
        issues = list(_IntegrityCheck(typed.release, typed.assets).run())
        if not issues:
            return typed, []
    return None, sorted(issues, key=_issue_key)


class PublicationReadV1(CanonicalSnapshotModel):
    read_version: Literal[1] = 1
    snapshot: DeclarativeSnapshot | None
    issues: list[SnapshotIssue]

    @property
    def published_inputs(self) -> PublishedSnapshotV1 | None:
        """Narrow, immutable compiler inputs from the same admitted release."""
        return _project_release(self.snapshot) if self.snapshot is not None else None

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        if (self.snapshot is None) != bool(self.issues):
            raise ValueError(
                "a publication read contains either a verified snapshot or issues"
            )
        return self


@overload
def validate_declarative_snapshot(
    snapshot: PublicationInput,
) -> list[SnapshotIssue]: ...


@overload
def validate_declarative_snapshot(
    snapshot: PublicationInput, *, read_version: Literal[1]
) -> PublicationReadV1: ...


def validate_declarative_snapshot(
    snapshot: PublicationInput,
    *,
    read_version: Literal[1] | None = None,
) -> list[SnapshotIssue] | PublicationReadV1:
    """Validate once. Request V1 to read the exact release that passed the gate."""
    if read_version is not None and (
        type(read_version) is not int or read_version != 1
    ):
        raise ValueError("unsupported publication read version")
    valid, issues = _validated_declaration(snapshot)
    if read_version is None:
        return issues
    return PublicationReadV1(snapshot=valid, issues=issues)


def requested_rule_locks(source: str) -> list[AssetVersionRef]:
    """Read declared active evaluation locks even if a member fails validation."""
    try:
        raw = _load_declaration_json(source)
        if not isinstance(raw, dict):
            return []
        release = ScenarioReleaseSpec.model_validate(raw.get("release"))
    except (ValueError, RecursionError):
        return []
    return [
        c.rule_ref
        for c in sorted(release.categories, key=lambda c: c.category_id)
        if c.category_id in release.active_category_ids
    ]
