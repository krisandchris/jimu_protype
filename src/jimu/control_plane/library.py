"""A local store for exact declaration revisions and admitted scene releases."""

import hashlib
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import closing, contextmanager
from pathlib import Path
from sqlite3 import Connection, connect
from typing import Literal, TypeVar, get_args

from pydantic import TypeAdapter, ValidationError

from jimu.contracts import AssetVersionRef, ObservationFactRef, StrictModel
from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.observation_question import ObservationQuestionV1
from jimu.contracts.snapshot_values import AssetType, ImmutableModel

from ._values import VersionedDeclaration, declaration_input
from .assets import (
    PromptMasterDefinition,
    QuestionDefinition,
    RuleDefinition,
    SubjectDefinition,
    ToolCapabilityDefinition,
    single_answer_question_fields,
)
from .evaluation_reports import (
    LegacyBoundary,
    LegacyReleaseAdmission,
    ReleaseAdmission,
    ReleaseEvaluationLock,
    ReportReleaseAdmission,
    ReportSelection,
    ReportSelectionIssue,
    SelectionError,
)
from .evaluation_store import (
    REPORT_SCHEMA,
    EvaluationProjection,
    has_rule_reports,
    open_readonly,
    project_selections,
    table_exists,
)
from .hashing import _declaration_wire, seal_declaration
from .impact_gate import BreakingImpact, ImpactReview, SharedAsset, breaking_change
from .offline_gate import OfflineEvidence
from .rule_replay import ReplayScope
from .scene_management import (
    SCENE_MANAGEMENT_SCHEMA,
    ManagedSceneDraft,
    SceneDeviceAssociation,
    SceneRegistration,
)
from .snapshot import AuthoringAsset, DeclarativeSnapshot, ScenarioReleaseSpec
from .validation import (
    PublicationReadV1,
    SnapshotIssue,
    _IntegrityCheck,
    _load_declaration_json,
    _members,
    _written_fact_refs,
    validate_declarative_snapshot,
)

_ASSET: TypeAdapter[AuthoringAsset] = TypeAdapter(AuthoringAsset)
_MODELS: dict[str, type[VersionedDeclaration]] = {
    model.model_fields["asset_type"].default: model
    for model in get_args(get_args(AuthoringAsset)[0])
}
_Declaration = TypeVar("_Declaration", bound=VersionedDeclaration)


class ReferenceUse(ImmutableModel):
    source_type: AssetType
    source_ref: AssetVersionRef
    path: str
    target_type: AssetType
    # A Subject parent is resolved by the scene's selection, so it carries only an ID.
    target: AssetVersionRef | str
    field_key: str | None = None


class AssetImpact(ImmutableModel):
    references: list[ReferenceUse]
    releases: list[AssetVersionRef]


class ImportReceipt(ImmutableModel):
    receipt_id: str
    request_sha256: str
    references: list[AssetVersionRef]
    inserted: list[AssetVersionRef]
    before: dict[str, int]
    after: dict[str, int]


_IMPORT_RECEIPTS = """
CREATE TABLE IF NOT EXISTS asset_import_receipts (
    id TEXT PRIMARY KEY,
    body TEXT NOT NULL
)
"""

_RULE_SIGNATURES = """
CREATE TABLE IF NOT EXISTS rule_signatures (
    id TEXT NOT NULL, version TEXT NOT NULL, digest TEXT NOT NULL,
    confirmations BLOB NOT NULL, PRIMARY KEY (id, version)
)
"""
_SCENE_TEMPLATE_LOCKS = """
CREATE TABLE IF NOT EXISTS scene_template_locks (
    digest TEXT PRIMARY KEY, template BLOB NOT NULL
)
"""
_ADVANCE = {
    "draft": "candidate",
    "candidate": "review",
    "review": "approved",
    "approved": "published",
}


class RuleDependencyLock(StrictModel):
    kind: Literal["subject", "question", "tool"]
    ref: AssetVersionRef


class RuleDependencyPromotion(RuleDependencyLock):
    name: str
    lifecycle_status: Literal["draft", "candidate", "review", "approved"]


class LibraryError(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code


class ReleaseRejected(LibraryError):
    def __init__(self, issues: list[SnapshotIssue]) -> None:
        super().__init__("release_rejected", "declarative snapshot failed the gate")
        self.issues = issues


class EvaluationAdmissionRejected(LibraryError):
    def __init__(self, issues: list[ReportSelectionIssue]) -> None:
        super().__init__(issues[0].code, "invalid exact release evaluation selection")
        self.issues = issues


class ReleaseEvaluationLockCorrupt(LibraryError):
    def __init__(self, release_ref: AssetVersionRef) -> None:
        super().__init__(
            "release_evaluation_lock_corrupt",
            "persisted release evaluation lock mismatch",
        )
        self.release_ref = release_ref


class ImpactReviewRequired(LibraryError):
    def __init__(self, impacts: list[BreakingImpact], *, stale: bool = False) -> None:
        code = "impact_review_mismatch" if stale else "breaking_change_requires_review"
        super().__init__(
            code, "publication requires review of the current exact impacts"
        )
        self.impacts = impacts


def _sealed(model: type[_Declaration], payload: object) -> _Declaration:
    if not isinstance(payload, Mapping):
        raise LibraryError("invalid_declaration", "expected a JSON object")
    return seal_declaration(model, payload)


def _asset(payload: object) -> AuthoringAsset:
    if not isinstance(payload, Mapping):
        raise LibraryError("invalid_declaration", "expected an asset object")
    kind = payload.get("asset_type")
    model = _MODELS.get(kind) if isinstance(kind, str) else None
    if model is None:
        raise LibraryError(
            "invalid_asset_type", f"unknown authoring asset type {kind!r}"
        )
    return _ASSET.validate_python(declaration_input(_sealed(model, payload)))


def _reference_uses(owner: VersionedDeclaration) -> Iterator[ReferenceUse]:
    source = owner.asset_ref

    def use(
        kind: AssetType,
        path: str,
        target: AssetVersionRef | str,
        field_key: str | None = None,
    ) -> ReferenceUse:
        return ReferenceUse(
            source_type=owner.asset_type,
            source_ref=source,
            path=path,
            target_type=kind,
            target=target,
            field_key=field_key,
        )

    if isinstance(owner, RuleDefinition):
        for ref in owner.applicable_subject_refs:
            yield use("subject", "applicable_subject_refs", ref)
        for dep in owner.question_dependencies:
            yield use("question", "question_dependencies", dep.question_ref)
        for step in owner.tool_plan_steps:
            yield use(
                "tool", f"tool_plan_steps[{step.step_key}].tool_ref", step.tool_ref
            )
        for edge in _written_fact_refs(owner.ast_definition):
            fact = edge.fact_ref
            path = f"ast_definition[{edge.source_ast_path}]"
            if isinstance(fact, ObservationFactRef):
                yield use("question", path, fact.question_ref, fact.field_key)
            else:
                yield use("tool", path, fact.tool_ref, fact.fact_key)
    elif isinstance(owner, SubjectDefinition) and owner.parent_subject_id is not None:
        yield use("subject", "parent_subject_id", owner.parent_subject_id)
    elif isinstance(owner, PromptMasterDefinition):
        for index, ref in enumerate(owner.component_refs):
            yield use("shared_component", f"component_refs[{index}]", ref)
    elif isinstance(owner, ScenarioReleaseSpec):
        for kind, path, ref in _members(owner):
            yield use(kind, path, ref)


_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS assets (
    kind TEXT NOT NULL, id TEXT NOT NULL, version TEXT NOT NULL,
    digest TEXT NOT NULL, body BLOB NOT NULL, deprecated INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (kind, id, version)
);
CREATE TABLE IF NOT EXISTS releases (
    id TEXT NOT NULL, version TEXT NOT NULL, digest TEXT NOT NULL,
    manifest BLOB NOT NULL, snapshot BLOB NOT NULL,
    PRIMARY KEY (id, version)
);
CREATE TABLE IF NOT EXISTS asset_reference_index (
    source_type TEXT NOT NULL, source_id TEXT NOT NULL, source_version TEXT NOT NULL,
    target_type TEXT NOT NULL, target_id TEXT NOT NULL,
    target_version TEXT NOT NULL, target_hash TEXT NOT NULL,
    use_json BLOB NOT NULL PRIMARY KEY
);
CREATE INDEX IF NOT EXISTS reference_target
    ON asset_reference_index(target_type, target_id, target_version, target_hash);
CREATE INDEX IF NOT EXISTS reference_source
    ON asset_reference_index(source_type, source_id, source_version);
CREATE TABLE IF NOT EXISTS asset_publication_reviews (
    kind TEXT NOT NULL, id TEXT NOT NULL, version TEXT NOT NULL,
    digest TEXT NOT NULL, review BLOB NOT NULL,
    PRIMARY KEY (kind, id, version)
);
{REPORT_SCHEMA}
CREATE TABLE IF NOT EXISTS release_evaluation_locks (
    release_digest TEXT PRIMARY KEY NOT NULL, body BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS release_legacy_admissions (
    release_digest TEXT PRIMARY KEY NOT NULL,
    boundary TEXT NOT NULL
        CHECK(boundary IN ('pre_report_schema', 'before_rule_reports'))
);
{SCENE_MANAGEMENT_SCHEMA};
"""


def evaluation_rule_refs(release: ScenarioReleaseSpec) -> list[AssetVersionRef]:
    return list(
        dict.fromkeys(
            category.rule_ref
            for category in sorted(
                release.categories, key=lambda item: item.category_id
            )
        )
    )


def _breaking_impacts(
    db: Connection, candidate: SharedAsset
) -> Iterator[BreakingImpact]:
    rows = db.execute(
        """
        SELECT edge.use_json, producer.body, consumer.body
        FROM asset_reference_index AS edge
        JOIN assets AS producer
            ON producer.kind = edge.target_type AND producer.id = edge.target_id
            AND producer.version = edge.target_version
            AND producer.digest = edge.target_hash
        JOIN assets AS consumer
            ON consumer.kind = 'rule' AND consumer.kind = edge.source_type
            AND consumer.id = edge.source_id AND consumer.version = edge.source_version
        WHERE edge.target_type = ? AND edge.target_id = ?
            AND edge.target_version <> ? AND consumer.deprecated = 0
        """,
        (candidate.asset_type, candidate.asset_id, candidate.version),
    )
    target = candidate.asset_ref
    kind = candidate.asset_type
    for use_json, producer_json, consumer_json in rows:
        use = ReferenceUse.model_validate_json(use_json)
        before = _ASSET.validate_python(_load_declaration_json(producer_json))
        rule = RuleDefinition.model_validate(_load_declaration_json(consumer_json))
        if rule.lifecycle_status != "published":
            continue
        assert isinstance(
            before, (SubjectDefinition, QuestionDefinition, ToolCapabilityDefinition)
        )
        reason = breaking_change(before, candidate, rule, use.path, use.field_key)
        if reason is not None:
            assert isinstance(use.target, AssetVersionRef)
            yield BreakingImpact(
                asset_type=kind,
                before=use.target,
                candidate=target,
                rule_ref=use.source_ref,
                path=use.path,
                field_key=use.field_key,
                reason=reason,
            )


def _review_publication(
    db: Connection,
    candidates: list[SharedAsset],
    review: ImpactReview | None,
) -> None:
    if not candidates:
        return
    impacts = sorted(
        (impact for asset in candidates for impact in _breaking_impacts(db, asset)),
        key=_declaration_wire,
    )
    if review is None:
        if impacts:
            raise ImpactReviewRequired(impacts)
        return
    if set(review.impacts) != set(impacts):
        raise ImpactReviewRequired(impacts, stale=True)
    for asset in candidates:
        ref = asset.asset_ref
        asset_impacts = [
            impact
            for impact in impacts
            if impact.asset_type == asset.asset_type and impact.candidate == ref
        ]
        if asset_impacts:
            record = review.model_copy(update={"impacts": asset_impacts})
            db.execute(
                "INSERT INTO asset_publication_reviews VALUES (?,?,?,?,?)",
                (
                    asset.asset_type,
                    asset.asset_id,
                    asset.version,
                    asset.content_hash,
                    _declaration_wire(record),
                ),
            )


class AssetLibrary:
    """Operations own their SQLite transaction and work across processes."""

    def __init__(self, path: str | Path, *, initialize: bool = True) -> None:
        self.path = Path(path).absolute()
        if initialize:
            self.initialize()

    def initialize(self) -> None:
        with self._transaction(write=True) as db:
            # Only a store predating both Stage C tables proves its existing
            # releases predate report selection. Report-era gaps fail closed.
            pre_reports = not any(
                table_exists(db, name)
                for name in (
                    "evaluation_reports",
                    "release_evaluation_locks",
                    "release_legacy_admissions",
                )
            )
            for statement in _SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            if pre_reports:
                db.execute(
                    "INSERT INTO release_legacy_admissions "
                    "SELECT digest, 'pre_report_schema' FROM releases"
                )

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[Connection]:
        connection = (
            connect(self.path, timeout=30) if write else open_readonly(self.path)
        )
        with closing(connection) as db, db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db

    @staticmethod
    def _index(db: Connection, owners: Iterable[VersionedDeclaration]) -> None:
        for owner in owners:
            for use in _reference_uses(owner):
                target = use.target
                key = (
                    (target, "", "")
                    if isinstance(target, str)
                    else (target.asset_id, target.version, target.content_hash)
                )
                db.execute(
                    "INSERT INTO asset_reference_index VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT(use_json) DO NOTHING",
                    (
                        owner.asset_type,
                        owner.asset_id,
                        owner.version,
                        use.target_type,
                        *key,
                        _declaration_wire(use),
                    ),
                )

    def import_json(
        self,
        payload: str | bytes,
        *,
        review: ImpactReview | None = None,
    ) -> list[AssetVersionRef]:
        """Insert one asset or an array atomically. Use a new version for a revision."""
        return self._import_json(payload, review=review)[0]

    def import_json_with_receipt(
        self,
        payload: str | bytes,
        *,
        receipt_id: str,
        review: ImpactReview | None = None,
    ) -> ImportReceipt:
        """Persist the actual inserts under a caller-chosen ID in the same commit."""
        if not receipt_id or receipt_id != receipt_id.strip():
            raise LibraryError("invalid_receipt_id", "use a nonblank receipt ID")
        _, receipt = self._import_json(payload, review=review, receipt_id=receipt_id)
        assert receipt is not None
        return receipt

    def read_import_receipt(self, receipt_id: str) -> ImportReceipt | None:
        with self._transaction() as db:
            if not table_exists(db, "asset_import_receipts"):
                return None
            row = db.execute(
                "SELECT body FROM asset_import_receipts WHERE id=?", (receipt_id,)
            ).fetchone()
            return ImportReceipt.model_validate_json(row[0]) if row else None

    def _import_json(
        self,
        payload: str | bytes,
        *,
        review: ImpactReview | None,
        receipt_id: str | None = None,
    ) -> tuple[list[AssetVersionRef], ImportReceipt | None]:
        raw = _load_declaration_json(payload)
        assets = [_asset(row) for row in (raw if isinstance(raw, list) else [raw])]
        references = [asset.asset_ref for asset in assets]
        if review is not None:
            review = ImpactReview.model_validate(declaration_input(review))
        receipt = None
        inserted: list[AssetVersionRef] = []
        with self._transaction(write=True) as db:
            before: dict[str, int] = {}
            if receipt_id is not None:
                db.execute(_IMPORT_RECEIPTS)
                if (
                    db.execute(
                        "SELECT 1 FROM asset_import_receipts WHERE id=?", (receipt_id,)
                    ).fetchone()
                    is not None
                ):
                    raise LibraryError(
                        "import_receipt_exists", f"receipt {receipt_id} already exists"
                    )
                before = self._asset_counts(db)
            candidates: list[SharedAsset] = []
            for asset, ref in zip(assets, references, strict=True):
                key = (asset.asset_type, asset.asset_id, asset.version)
                wire = _declaration_wire(asset)
                prior = db.execute(
                    "SELECT body,deprecated FROM assets "
                    "WHERE kind=? AND id=? AND version=?",
                    key,
                ).fetchone()
                if prior is not None:
                    if prior[0] != wire or (receipt_id is not None and prior[1]):
                        raise _conflict(*key)
                    continue
                db.execute(
                    "INSERT INTO assets(kind,id,version,digest,body)"
                    " VALUES (?,?,?,?,?)",
                    (*key, asset.content_hash, wire),
                )
                inserted.append(ref)
                self._index(db, [asset])
                if asset.lifecycle_status == "published" and isinstance(
                    asset,
                    (QuestionDefinition, SubjectDefinition, ToolCapabilityDefinition),
                ):
                    candidates.append(asset)
            # Include the staged Rule edges regardless of input order.
            _review_publication(db, candidates, review)
            if receipt_id is not None:
                content = (
                    payload.encode("utf-8") if isinstance(payload, str) else payload
                )
                receipt = ImportReceipt(
                    receipt_id=receipt_id,
                    request_sha256=hashlib.sha256(content).hexdigest(),
                    references=references,
                    inserted=inserted,
                    before=before,
                    after=self._asset_counts(db),
                )
                db.execute(
                    "INSERT INTO asset_import_receipts (id,body) VALUES (?,?)",
                    (receipt_id, receipt.model_dump_json()),
                )
        return references, receipt

    @staticmethod
    def _asset_counts(db: Connection) -> dict[str, int]:
        return dict(db.execute("SELECT kind,count(*) FROM assets GROUP BY kind"))

    @staticmethod
    def _lookup(
        db: Connection,
        kind: AssetType,
        ref: AssetVersionRef,
        *,
        require_hash: bool = True,
    ) -> AuthoringAsset:
        row = db.execute(
            "SELECT digest,body,deprecated FROM assets"
            " WHERE kind=? AND id=? AND version=?",
            (kind, ref.asset_id, ref.version),
        ).fetchone()
        _check_lookup(row, kind, ref, require_hash=require_hash)
        asset = _ASSET.validate_python(_load_declaration_json(row[1]))
        if row[2]:
            asset = asset.model_copy(update={"lifecycle_status": "deprecated"})
        return asset

    def get_asset(self, kind: AssetType, ref: AssetVersionRef) -> AuthoringAsset:
        with self._transaction() as db:
            return self._lookup(db, kind, ref)

    @classmethod
    def _rule_dependencies(
        cls, db: Connection, rule: RuleDefinition
    ) -> list[SharedAsset]:
        locks: list[tuple[AssetType, AssetVersionRef]] = [
            *(("subject", ref) for ref in rule.applicable_subject_refs),
            *(("question", item.question_ref) for item in rule.question_dependencies),
            *(("tool", step.tool_ref) for step in rule.tool_plan_steps),
        ]
        assets: list[SharedAsset] = []
        for kind, ref in sorted(
            set(locks),
            key=lambda row: (
                row[0],
                row[1].asset_id,
                row[1].version,
                row[1].content_hash,
            ),
        ):
            asset = cls._lookup(db, kind, ref)
            assert isinstance(
                asset, (SubjectDefinition, QuestionDefinition, ToolCapabilityDefinition)
            )
            assets.append(asset)
        return assets

    @staticmethod
    def _rule_promotions(assets: list[SharedAsset]) -> list[RuleDependencyPromotion]:
        promotions = []
        for asset in assets:
            match asset.lifecycle_status:
                case "published":
                    continue
                case "draft" | "candidate" | "review" | "approved" as state:
                    promotions.append(
                        RuleDependencyPromotion(
                            kind=asset.asset_type,
                            ref=asset.asset_ref,
                            name=asset.name,
                            lifecycle_status=state,
                        )
                    )
                case _:
                    raise LibraryError(
                        "rule_dependency_unavailable",
                        f"{asset.asset_id}: {asset.lifecycle_status}",
                    )
        return promotions

    def rule_release_plan(self, ref: AssetVersionRef) -> list[RuleDependencyPromotion]:
        with self._transaction() as db:
            rule = self._lookup(db, "rule", ref)
            assert isinstance(rule, RuleDefinition)
            if rule.lifecycle_status != "draft":
                raise LibraryError("rule_not_draft", rule.lifecycle_status)
            return self._rule_promotions(self._rule_dependencies(db, rule))

    def sign_rule(
        self, ref: AssetVersionRef, confirmed: list[RuleDependencyLock]
    ) -> RuleDefinition:
        """Commit the exact draft and confirmed promotions in one transaction."""
        if len(confirmed) != len({(item.kind, item.ref) for item in confirmed}):
            raise LibraryError("duplicate_rule_dependency_confirmation", ref.asset_id)
        confirmations = canonical_bytes(sorted(confirmed, key=_declaration_wire))
        with self._transaction(write=True) as db:
            db.execute(_RULE_SIGNATURES)
            rule = self._lookup(db, "rule", ref)
            assert isinstance(rule, RuleDefinition)
            key = (ref.asset_id, ref.version)
            prior = db.execute(
                "SELECT digest,confirmations FROM rule_signatures "
                "WHERE id=? AND version=?",
                key,
            ).fetchone()
            if prior is not None:
                if (
                    prior == (ref.content_hash, confirmations)
                    and rule.lifecycle_status == "published"
                ):
                    return rule
                raise LibraryError("rule_signature_conflict", ref.asset_id)
            if rule.lifecycle_status != "draft":
                raise LibraryError("rule_not_draft", rule.lifecycle_status)
            for (body,) in db.execute(
                "SELECT body FROM assets WHERE kind='rule' AND id<>? AND deprecated=0",
                (rule.rule_id,),
            ):
                other = RuleDefinition.model_validate(_load_declaration_json(body))
                if (
                    other.lifecycle_status == "published"
                    and other.category_id == rule.category_id
                ):
                    raise LibraryError("rule_category_already_owned", rule.category_id)
            assets = self._rule_dependencies(db, rule)
            planned = {(item.kind, item.ref) for item in self._rule_promotions(assets)}
            if {(item.kind, item.ref) for item in confirmed} != planned:
                raise LibraryError(
                    "rule_promotion_plan_changed", "复核精确能力及待晋级状态后重新确认"
                )
            signed = rule.model_copy(update={"lifecycle_status": "published"})
            promoted = [
                asset.model_copy(update={"lifecycle_status": "published"})
                for asset in assets
                if (asset.asset_type, asset.asset_ref) in planned
            ]
            issues = _IntegrityCheck(
                None,
                [
                    signed,
                    *[
                        asset
                        for asset in assets
                        if asset.lifecycle_status == "published"
                    ],
                    *promoted,
                ],
            ).run()
            if issues:
                raise ReleaseRejected(sorted(issues, key=_declaration_wire))
            _review_publication(db, promoted, None)
            for asset in [*promoted, signed]:
                db.execute(
                    "UPDATE assets SET body=? WHERE kind=? AND id=? AND version=?",
                    (
                        _declaration_wire(asset),
                        asset.asset_type,
                        asset.asset_id,
                        asset.version,
                    ),
                )
            db.execute(
                "INSERT INTO rule_signatures VALUES (?,?,?,?)",
                (*key, ref.content_hash, confirmations),
            )
            return signed

    def capability_catalog(self) -> list[SharedAsset | RuleDefinition]:
        """Read working revisions and their rule graph in a single snapshot."""
        result: list[SharedAsset | RuleDefinition] = []
        with self._transaction() as db:
            for body, deprecated in db.execute(
                "SELECT body,deprecated FROM assets "
                "WHERE kind IN ('subject','question','tool','rule')"
                " ORDER BY kind,id,version"
            ):
                asset = _ASSET.validate_python(_load_declaration_json(body))
                assert isinstance(
                    asset,
                    (
                        SubjectDefinition,
                        QuestionDefinition,
                        ToolCapabilityDefinition,
                        RuleDefinition,
                    ),
                )
                if deprecated:
                    asset = asset.model_copy(update={"lifecycle_status": "deprecated"})
                result.append(asset)
        return result

    def work_on_capability(
        self,
        expected: SharedAsset,
        action: Literal["save", "derive", "advance"],
        *,
        fields: Mapping[str, object] | None = None,
        version: str | None = None,
        observation: ObservationQuestionV1 | None = None,
    ) -> SharedAsset:
        """Compare the entire revision, including lifecycle, under the write lock."""
        with self._transaction(write=True) as db:
            current = self._lookup(db, expected.asset_type, expected.asset_ref)
            if _declaration_wire(current) != _declaration_wire(expected):
                raise LibraryError("stale_revision", "资产已变更，请刷新后重试")
            changes: dict[str, object] = {}
            if action == "derive":
                if not version or fields is not None or observation is not None:
                    raise LibraryError("invalid_revision", "派生需要指定新版本")
                changes.update(version=version, lifecycle_status="draft")
            elif action == "save":
                allowed = {"description"}
                if isinstance(current, QuestionDefinition):
                    if current.single_answer is None:
                        allowed.update(
                            (
                                "observation_definition",
                                "structured_prompt",
                                "output_fields",
                            )
                        )
                    else:
                        allowed.add("name")
                if isinstance(current, SubjectDefinition):
                    allowed.add("grounding_terms")
                if isinstance(current, ToolCapabilityDefinition):
                    allowed.update(("input_schema", "output_schema"))
                if (
                    current.lifecycle_status != "draft"
                    or (not fields and observation is None)
                    or (fields is not None and set(fields) - allowed)
                    or (
                        fields is not None
                        and "grounding_terms" in fields
                        and fields["grounding_terms"] is None
                    )
                    or version
                ):
                    raise LibraryError("draft_edit_rejected", "仅可编辑草稿的声明字段")
                changes.update(fields or {})
                if observation is not None:
                    if (
                        not isinstance(current, QuestionDefinition)
                        or current.single_answer is None
                    ):
                        raise LibraryError(
                            "invalid_observation_revision", "请选择单答案观察问题草稿"
                        )
                    changes.update(
                        single_answer_question_fields(
                            observation, field_key=current.output_fields[0].field_key
                        )
                    )
            elif action == "advance":
                next_state = _ADVANCE.get(current.lifecycle_status)
                if (
                    not next_state
                    or fields is not None
                    or version
                    or observation is not None
                ):
                    raise LibraryError(
                        "invalid_lifecycle_transition", current.lifecycle_status
                    )
                changes["lifecycle_status"] = next_state
            else:
                raise LibraryError("invalid_operation", str(action))
            body = current.model_dump(exclude={"content_hash"})
            candidate = _asset({**body, **changes})
            if (
                isinstance(current, QuestionDefinition)
                and isinstance(candidate, QuestionDefinition)
                and (current.single_answer is None) != (candidate.single_answer is None)
            ):
                raise LibraryError(
                    "observation_protocol_change", "请创建明确的新协议版本"
                )
            assert isinstance(
                candidate,
                (SubjectDefinition, QuestionDefinition, ToolCapabilityDefinition),
            )
            key = (candidate.asset_type, candidate.asset_id, candidate.version)
            wire = _declaration_wire(candidate)
            if action == "derive":
                if db.execute(
                    "SELECT 1 FROM assets WHERE kind=? AND id=? AND version=?", key
                ).fetchone():
                    raise _conflict(*key)
                db.execute(
                    "INSERT INTO assets(kind,id,version,digest,body) VALUES(?,?,?,?,?)",
                    (*key, candidate.content_hash, wire),
                )
            else:
                if (
                    candidate.content_hash != current.content_hash
                    and db.execute(
                        "SELECT 1 FROM asset_reference_index "
                        "WHERE target_type=? AND target_id=? "
                        "AND target_version=? AND target_hash=?",
                        (*key, current.content_hash),
                    ).fetchone()
                ):
                    raise LibraryError("asset_in_use", "该草稿已被精确引用，请派生修订")
                if candidate.lifecycle_status == "published":
                    _review_publication(db, [candidate], None)
                db.execute(
                    "UPDATE assets SET digest=?,body=? "
                    "WHERE kind=? AND id=? AND version=?",
                    (candidate.content_hash, wire, *key),
                )
            self._index(db, [candidate])
            return candidate

    def references(self, kind: AssetType, ref: AssetVersionRef) -> list[ReferenceUse]:
        """Return declared outgoing dependencies, with AST field locations."""
        with self._transaction() as db:
            self._lookup(db, kind, ref)
            rows = db.execute(
                "SELECT use_json FROM asset_reference_index"
                " WHERE source_type=? AND source_id=? AND source_version=?"
                " ORDER BY use_json",
                (kind, ref.asset_id, ref.version),
            )
            return [ReferenceUse.model_validate_json(row[0]) for row in rows]

    def impact(self, kind: AssetType, ref: AssetVersionRef) -> AssetImpact:
        """Return direct dependents and releases selecting the exact revision."""
        with self._transaction() as db:
            self._lookup(db, kind, ref)
            rows = db.execute(
                "SELECT use_json FROM asset_reference_index"
                " WHERE target_type=? AND target_id=? AND"
                " ((target_version=? AND target_hash=?) OR target_version='')"
                " ORDER BY use_json",
                (kind, ref.asset_id, ref.version, ref.content_hash),
            )
            uses = [ReferenceUse.model_validate_json(row[0]) for row in rows]
        # Every admitted release directly selects its entire exact dependency closure.
        releases = {use.source_ref for use in uses if use.source_type == "scenario"}
        return AssetImpact(
            references=uses,
            releases=sorted(
                releases, key=lambda r: (r.asset_id, r.version, r.content_hash)
            ),
        )

    def deprecate(self, kind: AssetType, ref: AssetVersionRef) -> AuthoringAsset:
        """Retire a published revision from new releases, retaining historical bytes."""
        with self._transaction(write=True) as db:
            asset = self._lookup(db, kind, ref)
            if asset.lifecycle_status not in ("published", "deprecated"):
                raise LibraryError(
                    "invalid_lifecycle_transition", asset.lifecycle_status
                )
            db.execute(
                "UPDATE assets SET deprecated=1 WHERE kind=? AND id=? AND version=?",
                (kind, ref.asset_id, ref.version),
            )
        return asset.model_copy(update={"lifecycle_status": "deprecated"})

    def delete(self, kind: AssetType, ref: AssetVersionRef) -> None:
        """Physical revision deletion is closed in the local library."""
        impact = self.impact(kind, ref)
        if impact.references:
            raise LibraryError("asset_in_use", f"{kind} {ref.asset_id}@{ref.version}")
        raise LibraryError("immutable_revision", f"{kind} {ref.asset_id}@{ref.version}")

    def register_scene(self, registration: SceneRegistration) -> ManagedSceneDraft:
        draft = ManagedSceneDraft(**registration.model_dump(), version="1")
        with self._transaction(write=True) as db:
            db.execute(SCENE_MANAGEMENT_SCHEMA)
            existing = db.execute(
                "SELECT id FROM releases WHERE id=? UNION ALL "
                "SELECT scenario_id FROM scene_management WHERE scenario_id=?",
                (draft.scenario_id, draft.scenario_id),
            ).fetchone()
            if existing is not None:
                raise LibraryError("scenario_already_exists", draft.scenario_id)
            db.execute(
                "INSERT INTO scene_management (scenario_id, version, device_id) "
                "VALUES (?, ?, ?)",
                (draft.scenario_id, draft.version, draft.device_id),
            )
        return draft

    def managed_scene_drafts(self) -> list[ManagedSceneDraft]:
        with self._transaction() as db:
            if not table_exists(db, "scene_management"):
                return []
            rows = db.execute(
                "SELECT scenario_id, version, device_id FROM scene_management "
                "WHERE release_digest IS NULL ORDER BY scenario_id, version"
            ).fetchall()
        return [
            ManagedSceneDraft(scenario_id=scene, version=version, device_id=device)
            for scene, version, device in rows
        ]

    def scene_releases(
        self,
    ) -> list[tuple[ScenarioReleaseSpec, SceneDeviceAssociation | None]]:
        with self._transaction() as db:
            rows = db.execute(
                "SELECT id, version, digest, snapshot FROM releases "
                "ORDER BY id, version"
            ).fetchall()
            output = []
            for asset_id, version, digest, raw in rows:
                ref = AssetVersionRef(
                    asset_id=asset_id, version=version, content_hash=digest
                )
                snapshot = self._snapshot_read(raw, ref).snapshot
                assert snapshot is not None
                release = snapshot.release
                output.append((release, self._scene_device(db, ref)))
            return output

    def scene_device(self, ref: AssetVersionRef) -> SceneDeviceAssociation | None:
        with self._transaction() as db:
            return self._scene_device(db, ref)

    @staticmethod
    def _scene_device(
        db: Connection, ref: AssetVersionRef
    ) -> SceneDeviceAssociation | None:
        if not table_exists(db, "scene_management"):
            return None
        row = db.execute(
            "SELECT device_id FROM scene_management "
            "WHERE scenario_id=? AND version=? AND release_digest=?",
            (ref.asset_id, ref.version, ref.content_hash),
        ).fetchone()
        if row is None:
            return None
        return SceneDeviceAssociation(release_ref=ref, device_id=row[0])

    @staticmethod
    def _pending_scene(db: Connection, ref: AssetVersionRef) -> bool:
        return (
            table_exists(db, "scene_management")
            and db.execute(
                "SELECT 1 FROM scene_management "
                "WHERE scenario_id=? AND version=? AND release_digest IS NULL",
                (ref.asset_id, ref.version),
            ).fetchone()
            is not None
        )

    @staticmethod
    def _check_scene_template(
        db: Connection, release: ScenarioReleaseSpec, ref: AssetVersionRef
    ) -> None:
        row = db.execute(
            "SELECT manifest,snapshot FROM releases "
            "WHERE id=? AND version=? AND digest=?",
            (ref.asset_id, ref.version, ref.content_hash),
        ).fetchone()
        if row is None:
            raise LibraryError("scene_template_not_found", ref.asset_id)
        try:
            snapshot = AssetLibrary._snapshot_read(row[1], ref).snapshot
        except ValueError as exc:
            raise LibraryError("scene_template_invalid", ref.asset_id) from exc
        assert snapshot is not None
        template = snapshot.release
        if _declaration_wire(template) != row[0]:
            raise LibraryError("scene_template_invalid", ref.asset_id)
        components = {
            component
            for master in snapshot.assets
            if isinstance(master, PromptMasterDefinition)
            for component in master.component_refs
        }
        if (
            template.ranking_policy_ref != release.ranking_policy_ref
            or template.mapping_policy_ref != release.mapping_policy_ref
            or set(template.prompt_master_refs) != set(release.prompt_master_refs)
            or components != set(release.component_refs)
        ):
            raise LibraryError("scene_template_lock_mismatch", ref.asset_id)

    def scene_template(self, ref: AssetVersionRef) -> AssetVersionRef | None:
        with self._transaction() as db:
            return self._scene_template(db, ref)

    @staticmethod
    def _scene_template(db: Connection, ref: AssetVersionRef) -> AssetVersionRef | None:
        if not table_exists(db, "scene_template_locks"):
            return None
        row = db.execute(
            "SELECT template FROM scene_template_locks WHERE digest=?",
            (ref.content_hash,),
        ).fetchone()
        return AssetVersionRef.model_validate_json(row[0]) if row else None

    def check_scene_template(
        self, release: ScenarioReleaseSpec, template: AssetVersionRef | None
    ) -> bool:
        with self._transaction() as db:
            return self._managed_scene_admission(db, release, template)

    def _managed_scene_admission(
        self,
        db: Connection,
        release: ScenarioReleaseSpec,
        template: AssetVersionRef | None,
    ) -> bool:
        ref = release.asset_ref
        managed = self._pending_scene(db, ref)
        if managed:
            if template is None:
                raise LibraryError("scene_template_required", release.scenario_id)
            self._check_scene_template(db, release, template)
        elif self._scene_device(db, ref) is None and self._signed_rule_refs(
            db, evaluation_rule_refs(release)
        ):
            raise LibraryError(
                "scene_device_registration_required", release.scenario_id
            )
        elif template is not None and template != self._scene_template(db, ref):
            raise LibraryError("scene_template_lock_mismatch", release.scenario_id)
        return managed

    @staticmethod
    def _signed_rule_refs(
        db: Connection, refs: list[AssetVersionRef]
    ) -> list[AssetVersionRef]:
        if not table_exists(db, "rule_signatures"):
            return []
        return [
            ref
            for ref in refs
            if db.execute(
                "SELECT 1 FROM rule_signatures WHERE id=? AND version=? AND digest=?",
                (ref.asset_id, ref.version, ref.content_hash),
            ).fetchone()
        ]

    @classmethod
    def _required_replay_scopes(
        cls, db: Connection, ref: AssetVersionRef, refs: list[AssetVersionRef]
    ) -> dict[AssetVersionRef, frozenset[ReplayScope]]:
        required = (
            refs if cls._pending_scene(db, ref) else cls._signed_rule_refs(db, refs)
        )
        scopes: dict[AssetVersionRef, frozenset[ReplayScope]] = {}
        for rule_ref in required:
            try:
                rule = cls._lookup(db, "rule", rule_ref)
            except LibraryError:
                # Missing declarations also fail the structural gate.
                scopes[rule_ref] = frozenset()
                continue
            assert isinstance(rule, RuleDefinition)
            scopes[rule_ref] = frozenset(
                ReplayScope(subject_ref=subject, target_kind=kind)
                for subject in rule.applicable_subject_refs
                for kind in rule.target_kinds
            )
        return scopes

    def publish_json(
        self,
        payload: str | bytes,
        *,
        evaluation_reports: list[ReportSelection] | None = None,
        legacy_evidence: Callable[[], OfflineEvidence] | None = None,
        template_ref: AssetVersionRef | None = None,
    ) -> AssetVersionRef:
        release = _sealed(ScenarioReleaseSpec, _load_declaration_json(payload))
        wire = _declaration_wire(release)
        key = (release.asset_id, release.version)
        rule_refs = evaluation_rule_refs(release)
        if not self.path.is_file():
            raise LibraryError("asset_library_initialization_required", str(self.path))
        with self._transaction(write=True) as db:
            if not table_exists(db, "release_legacy_admissions"):
                raise LibraryError(
                    "asset_library_initialization_required", str(self.path)
                )
            prior = db.execute(
                "SELECT manifest FROM releases WHERE id=? AND version=?", key
            ).fetchone()
            if prior is not None and prior[0] != wire:
                raise _conflict("scenario", *key)
            projection = self._project_release(
                db,
                release.asset_ref,
                rule_refs,
                evaluation_reports,
                legacy_evidence or _empty_evidence,
                require_signed=False,
            )
            if projection.issues:
                raise EvaluationAdmissionRejected(projection.issues)
            if (
                legacy_evidence is not None
                and not projection.selections
                and any(
                    row.status != "passed"
                    for row in projection.evidence.assess(rule_refs)
                )
            ):
                raise LibraryError("offline_gate_blocked", "legacy P/R gate blocked")
            managed = self._managed_scene_admission(db, release, template_ref)
            if prior is not None:
                return release.asset_ref
            assets: dict[tuple[AssetType, str, str], AuthoringAsset] = {}
            for kind, _, ref in _members(release):
                try:
                    # Give the existing gate the actual body for a mismatched lock.
                    asset = self._lookup(db, kind, ref, require_hash=False)
                except LibraryError as exc:
                    if exc.code != "missing_revision":
                        raise
                else:
                    assets[kind, ref.asset_id, ref.version] = asset
            snapshot = DeclarativeSnapshot(
                release=release, assets=list(assets.values())
            )
            admitted = _admit(snapshot)
            db.execute(
                "INSERT INTO releases VALUES (?,?,?,?,?)",
                (*key, release.content_hash, wire, _declaration_wire(admitted)),
            )
            if projection.selections:
                lock = ReleaseEvaluationLock.freeze(
                    release.asset_ref, projection.selections
                )
                db.execute(
                    "INSERT INTO release_evaluation_locks VALUES (?,?)",
                    (release.content_hash, canonical_bytes(lock)),
                )
            else:
                db.execute(
                    "INSERT INTO release_legacy_admissions "
                    "VALUES (?, 'before_rule_reports')",
                    (release.content_hash,),
                )
            self._index(db, [release])
            if managed:
                if template_ref is not None:
                    db.execute(_SCENE_TEMPLATE_LOCKS)
                    db.execute(
                        "INSERT INTO scene_template_locks VALUES (?,?)",
                        (release.content_hash, canonical_bytes(template_ref)),
                    )
                db.execute(
                    "UPDATE scene_management SET release_digest=? "
                    "WHERE scenario_id=? AND version=? AND release_digest IS NULL",
                    (release.content_hash, *key),
                )
        return release.asset_ref

    @staticmethod
    def _evaluation_lock(
        db: Connection, ref: AssetVersionRef
    ) -> ReleaseEvaluationLock | None:
        if not table_exists(db, "release_evaluation_locks"):
            return None
        row = db.execute(
            "SELECT body FROM release_evaluation_locks WHERE release_digest=?",
            (ref.content_hash,),
        ).fetchone()
        if row is None:
            return None
        try:
            lock = ReleaseEvaluationLock.model_validate_json(row[0])
        except (ValidationError, TypeError) as exc:
            raise ReleaseEvaluationLockCorrupt(ref) from exc
        if (
            lock != ReleaseEvaluationLock.freeze(ref, lock.selections)
            or canonical_bytes(lock) != row[0]
        ):
            raise ReleaseEvaluationLockCorrupt(ref)
        return lock

    def project_release(
        self,
        ref: AssetVersionRef,
        refs: list[AssetVersionRef],
        selected: list[ReportSelection] | None,
        legacy: Callable[[], OfflineEvidence],
        *,
        require_signed: bool = False,
    ) -> EvaluationProjection:
        with self._transaction() as db:
            return self._project_release(
                db, ref, refs, selected, legacy, require_signed=require_signed
            )

    @classmethod
    def _project_release(
        cls,
        db: Connection,
        ref: AssetVersionRef,
        refs: list[AssetVersionRef],
        selected: list[ReportSelection] | None,
        legacy: Callable[[], OfflineEvidence],
        *,
        require_signed: bool,
    ) -> EvaluationProjection:
        existing = (
            db.execute(
                "SELECT 1 FROM releases WHERE id=? AND version=? AND digest=?",
                (ref.asset_id, ref.version, ref.content_hash),
            ).fetchone()
            is not None
        )
        try:
            lock = cls._evaluation_lock(db, ref) if existing else None
        except ReleaseEvaluationLockCorrupt:
            return _release_issue(refs, "release_evaluation_lock_corrupt")
        if lock is not None:
            if [item.rule_ref for item in lock.selections] != refs:
                return _release_issue(refs, "release_evaluation_lock_corrupt")
            persisted = project_selections(db, refs, lock.selections)
            if any(
                issue.code == "report_identity_mismatch" for issue in persisted.issues
            ):
                return _release_issue(refs, "release_evaluation_lock_corrupt")
            if persisted.issues or selected is None:
                return persisted
            projected = project_selections(db, refs, selected)
            if not projected.issues and projected.selections != lock.selections:
                return _release_issue(refs, "release_evaluation_conflict")
            return projected
        historical = existing and cls._legacy_boundary(db, ref) is not None
        if historical:
            if selected is not None:
                return _release_issue(refs, "release_evaluation_conflict")
            return EvaluationProjection(evidence=legacy(), selections=[], issues=[])
        if existing:
            return _release_issue(refs, "release_evaluation_unproven")
        scopes = cls._required_replay_scopes(db, ref, refs)
        if selected is None and not scopes and not has_rule_reports(db, refs):
            return EvaluationProjection(evidence=legacy(), selections=[], issues=[])
        projected = project_selections(db, refs, selected or [], required_scopes=scopes)
        if require_signed and not projected.issues:
            return _release_issue(refs, "release_evaluation_not_published")
        return projected

    @staticmethod
    def _legacy_boundary(db: Connection, ref: AssetVersionRef) -> LegacyBoundary | None:
        if table_exists(db, "release_legacy_admissions"):
            row = db.execute(
                "SELECT boundary FROM release_legacy_admissions WHERE release_digest=?",
                (ref.content_hash,),
            ).fetchone()
            return TypeAdapter(LegacyBoundary).validate_python(row[0]) if row else None
        if not any(
            table_exists(db, name)
            for name in (
                "evaluation_reports",
                "release_evaluation_locks",
            )
        ):
            return "pre_report_schema"
        return None

    def release_evaluation_lock(
        self, ref: AssetVersionRef
    ) -> ReleaseEvaluationLock | None:
        with self._transaction() as db:
            row = db.execute(
                "SELECT digest,manifest FROM releases WHERE id=? AND version=?",
                (ref.asset_id, ref.version),
            ).fetchone()
            _check_lookup(row, "scenario", ref)
            lock = self._evaluation_lock(db, ref)
            if lock is not None and [item.rule_ref for item in lock.selections] != (
                evaluation_rule_refs(ScenarioReleaseSpec.model_validate_json(row[1]))
            ):
                raise ReleaseEvaluationLockCorrupt(ref)
            return lock

    def _read_snapshot(self, ref: AssetVersionRef) -> tuple[bytes, PublicationReadV1]:
        with self._transaction() as db:
            row = db.execute(
                "SELECT digest,snapshot FROM releases WHERE id=? AND version=?",
                (ref.asset_id, ref.version),
            ).fetchone()
            _check_lookup(row, "scenario", ref)
            snapshot: bytes = row[1]
        return snapshot, self._snapshot_read(snapshot, ref)

    @staticmethod
    def _snapshot_read(snapshot: bytes, ref: AssetVersionRef) -> PublicationReadV1:
        read = validate_declarative_snapshot(snapshot, read_version=1)
        if read.snapshot is None:
            raise ReleaseRejected(read.issues)
        if read.snapshot.release.asset_ref != ref:
            raise LibraryError(
                "reference_hash_mismatch", f"stored release differs: {ref}"
            )
        return read

    def export_snapshot(self, ref: AssetVersionRef) -> bytes:
        """Export the admitted bytes by release lock."""
        return self._read_snapshot(ref)[0]

    def read_release(self, ref: AssetVersionRef) -> PublicationReadV1:
        return self._read_snapshot(ref)[1]

    def deployment_source(self, ref: AssetVersionRef) -> tuple[bytes, ReleaseAdmission]:
        """Return the exact signed snapshot and its verified admission."""
        wire, read = self._read_snapshot(ref)
        assert read.snapshot is not None
        refs = evaluation_rule_refs(read.snapshot.release)
        with self._transaction() as db:
            projection = self._project_release(
                db,
                ref,
                refs,
                None,
                _empty_evidence,
                require_signed=True,
            )
            if projection.issues:
                raise EvaluationAdmissionRejected(projection.issues)
            lock = self._evaluation_lock(db, ref)
            if lock is not None:
                return wire, ReportReleaseAdmission(lock=lock)
            boundary = self._legacy_boundary(db, ref)
            if boundary is None:
                raise LibraryError("release_evaluation_unproven", ref.asset_id)
            return wire, LegacyReleaseAdmission(release_ref=ref, boundary=boundary)

    def rebuild_reference_index(self) -> None:
        with self._transaction(write=True) as db:
            db.execute("DELETE FROM asset_reference_index")
            self._index(
                db,
                (
                    _ASSET.validate_python(_load_declaration_json(row[0]))
                    for row in db.execute("SELECT body FROM assets")
                ),
            )
            self._index(
                db,
                (
                    ScenarioReleaseSpec.model_validate(_load_declaration_json(row[0]))
                    for row in db.execute("SELECT manifest FROM releases")
                ),
            )


def _empty_evidence() -> OfflineEvidence:
    return OfflineEvidence(runs=[])


def _release_issue(
    refs: list[AssetVersionRef], code: SelectionError
) -> EvaluationProjection:
    return EvaluationProjection(
        evidence=_empty_evidence(),
        selections=[],
        issues=[ReportSelectionIssue(code=code, rule_ref=ref) for ref in refs],
    )


def _check_lookup(
    row: tuple[object, ...],
    kind: AssetType,
    ref: AssetVersionRef,
    *,
    require_hash: bool = True,
) -> None:
    label = f"{kind} {ref.asset_id}@{ref.version}"
    if row is None:
        raise LibraryError("missing_revision", label)
    if require_hash and row[0] != ref.content_hash:
        raise LibraryError(
            "reference_hash_mismatch",
            f"{label}: expected {row[0]}, got {ref.content_hash}",
        )


def _conflict(kind: str, asset_id: str, version: str) -> LibraryError:
    return LibraryError(
        "revision_conflict", f"{kind} {asset_id}@{version} already exists"
    )


def _admit(snapshot: DeclarativeSnapshot) -> DeclarativeSnapshot:
    read = validate_declarative_snapshot(_declaration_wire(snapshot), read_version=1)
    if read.snapshot is not None:
        return read.snapshot
    refs = {
        (asset.asset_type, asset.asset_id, asset.version): asset.asset_ref
        for asset in [*snapshot.assets, snapshot.release]
    }
    issues = []
    for issue in read.issues:
        if issue.code == "lifecycle_not_published":
            key = (issue.asset_type, issue.asset_id, issue.version)
            if key in refs:
                issue = issue.model_copy(update={"reference": refs[key]})
        issues.append(issue)
    raise ReleaseRejected(issues)


def preview_asset_hash(source: str) -> AssetVersionRef:
    """Hash edited declaration content, including a draft without its self-digest."""
    data = _load_declaration_json(source)
    if not isinstance(data, dict):
        raise LibraryError("invalid_declaration", "expected a JSON object")
    body = dict(data)
    body.pop("content_hash", None)
    if body.get("asset_type") == "scenario":
        return seal_declaration(ScenarioReleaseSpec, body).asset_ref
    return _asset(body).asset_ref
