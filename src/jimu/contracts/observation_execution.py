"""D05 N04 final-attempt reconciliation and the zero-task gate."""

from collections import defaultdict
from typing import Annotated, Literal, Self, TypeAlias

from pydantic import (
    Field,
    JsonValue,
    PositiveInt,
    ValidationInfo,
    field_validator,
    model_validator,
)

from .base import AssetVersionRef, require_unique
from .bundle import CompiledBundle
from .canonical import digest
from .compiled_plans import BundleQuestionCatalog
from .evaluation import ResolvedFactRef
from .graph_engineering import (
    BoundDeployment,
    CompactExecutionConfig,
    GraphEngineeringManifest,
)
from .image_execution import ExecutionIssue, GraphImagePlan
from .image_plan import ImageTargetCatalog, ObservationTask
from .observation_shards import (
    ObservationQuestionOwner,
    ObservationShardAttempt,
    ObservationShardPlan,
    QuestionKey,
)
from .observation_visual import ObservationVisualView
from .snapshot_values import CanonicalSnapshotModel as Record
from .snapshot_values import Digest, Identifier
from .wp_a1_trace import FinalFactRecord


class RawFieldResult(Record):
    field_key: Identifier
    status: Literal["known", "unknown"]
    value: JsonValue = None
    reason: str | None = None


class RawObservationResult(Record):
    target_index: int
    question_index: int
    fields: list[RawFieldResult]


class N04RawModelOutput(Record):
    results: list[RawObservationResult]


class ObservationTaskOutcome(Record):
    task_id: Identifier
    status: Literal["complete", "partial", "missing", "error", "unavailable"]
    facts: list[FinalFactRecord]


class ObservationEnvelope(Record):
    schema_version: Literal["M3.1/1"]
    image_execution_id: Identifier
    invocation_id: Identifier
    attempt_id: Identifier
    question_catalog: BundleQuestionCatalog
    target_catalog: ImageTargetCatalog
    visual: ObservationVisualView
    expected_task_catalog: list[ObservationTask]
    raw_response_ref: Digest
    task_outcomes: list[ObservationTaskOutcome]
    issues: list[ExecutionIssue]

    @model_validator(mode="after")
    def check_task_coverage(self) -> Self:
        if (
            self.invocation_id != self.attempt_id
            or self.target_catalog.image_execution_id != self.image_execution_id
        ):
            raise ValueError("observation envelope identity mismatch")
        self.visual.check_catalog(self.target_catalog)
        keys = [(t.target_index, t.question_index) for t in self.expected_task_catalog]
        if keys != sorted(set(keys)) or [
            t.task_id for t in self.expected_task_catalog
        ] != [r.task_id for r in self.task_outcomes]:
            raise ValueError("incomplete observation task coverage")
        targets = {t.target_ref_index: t for t in self.target_catalog.entries}
        questions = {q.question_index: q for q in self.question_catalog.entries}
        for task, row in zip(
            self.expected_task_catalog, self.task_outcomes, strict=True
        ):
            q, t = questions.get(task.question_index), targets.get(task.target_index)
            if (
                q is None
                or t is None
                or task.question_ref != q.question_ref
                or (task.target_instance_id, task.target_kind)
                != (t.target_instance_id, t.target_kind)
                or task.task_id
                != task.identity(
                    self.image_execution_id,
                    t.target_instance_id,
                    q.question_ref.asset_id,
                )
            ):
                raise ValueError("unissued observation task")
            if [f.fact_ref.field_key for f in row.facts] != [
                f.field_key for f in q.output_fields
            ]:
                raise ValueError("observation fields differ from the question contract")
            for fact in row.facts:
                ref = fact.fact_ref
                if (
                    ref.source,
                    ref.image_execution_id,
                    ref.target_instance_id,
                    ref.question_ref,
                    fact.execution_ref,
                    fact.fact_id,
                ) != (
                    "observation",
                    self.image_execution_id,
                    task.target_instance_id,
                    task.question_ref,
                    self.attempt_id,
                    "obs:" + digest([self.attempt_id, task.task_id, ref.field_key]),
                ):
                    raise ValueError("foreign observation fact")
        return self


class ModelObservationAttemptRecord(Record):
    kind: Literal["model_observation_attempt"]
    image_execution_id: Identifier
    deployment_digest: Digest
    plan_digest: Digest
    attempt_index: PositiveInt
    final_attempt_id: Identifier
    logical_request_digest: Digest
    provider_called: Literal[True]
    invocation_status: Literal["succeeded", "request_failed", "parse_failed"]
    final_reconciliation_status: Literal[
        "completed", "partial_completed", "unavailable", "reconciliation_failed"
    ]
    envelope: ObservationEnvelope | None
    raw_response_ref: Digest | None
    retryable: bool
    issues: list[ExecutionIssue]

    @field_validator("provider_called", mode="before")
    @classmethod
    def dispatched(cls, value: object) -> object:
        if value is not True:
            raise ValueError("a model attempt requires a physical dispatch")
        return value

    @model_validator(mode="after")
    def check_outcome(self) -> Self:
        allowed = {
            "succeeded": {"completed", "partial_completed"},
            "request_failed": {"unavailable"},
            "parse_failed": {"reconciliation_failed"},
        }
        if self.final_reconciliation_status not in allowed[self.invocation_status]:
            raise ValueError("N04 invocation and reconciliation statuses differ")
        if (self.envelope is not None) != (self.invocation_status == "succeeded"):
            raise ValueError("only reconciled attempts carry an observation envelope")
        if self.envelope and (
            self.envelope.attempt_id != self.final_attempt_id
            or self.envelope.image_execution_id != self.image_execution_id
            or self.envelope.raw_response_ref != self.raw_response_ref
        ):
            raise ValueError("N04 envelope identity mismatch")
        return self


class ZeroTaskReconciliationRecord(Record):
    kind: Literal["zero_task_reconciliation"]
    image_execution_id: Identifier
    deployment_digest: Digest
    bundle_digest: Digest
    plan_digest: Digest
    active_evaluation_count: PositiveInt
    expected_task_ids: list[Identifier] = Field(max_length=0)
    task_outcomes: list[ObservationTaskOutcome] = Field(max_length=0)
    facts: list[FinalFactRecord] = Field(max_length=0)
    attempt_index: Literal[0]
    final_attempt_id: Annotated[str, Field(pattern=r"^n04-zero:sha256:[0-9a-f]{64}$")]
    provider_called: Literal[False]
    retry_state: Literal["converged"]
    final_reconciliation_status: Literal["completed"]
    final_invocation_status: None
    retry_exhausted: Literal[False]

    @field_validator(
        "provider_called", "retry_exhausted", "attempt_index", mode="before"
    )
    @classmethod
    def strict_constants(cls, value: object, info: ValidationInfo) -> object:
        if info.field_name == "attempt_index":
            if type(value) is not int or value != 0:
                raise ValueError("local reconciliation has attempt index zero")
        elif value is not False:
            raise ValueError("local reconciliation requires a literal false flag")
        return value

    @model_validator(mode="after")
    def check_identity(self) -> Self:
        if self.final_attempt_id != self.identity(
            self.image_execution_id,
            self.deployment_digest,
            self.bundle_digest,
            self.plan_digest,
        ):
            raise ValueError("invalid zero-task reconciliation identity")
        return self

    @staticmethod
    def identity(image: str, deployment: str, bundle: str, plan: str) -> str:
        return "n04-zero:" + digest(
            ["M3.1/n04-zero/1", image, deployment, bundle, plan]
        )


ObservationAttemptRecord: TypeAlias = Annotated[
    ModelObservationAttemptRecord | ZeroTaskReconciliationRecord,
    Field(discriminator="kind"),
]


class CapacityPreflightRecord(Record):
    stage: Literal["n04", "n06"]
    image_execution_id: Identifier
    execution_config_digest: Digest
    logical_request_digest: Digest
    estimated_bytes: int = Field(ge=0)
    limit_bytes: PositiveInt
    observation_visual: ObservationVisualView | None = None

    @model_validator(mode="after")
    def check_visual(self) -> Self:
        if (self.stage == "n04") != (self.observation_visual is not None) or (
            self.observation_visual
            and self.observation_visual.image_execution_id != self.image_execution_id
        ):
            raise ValueError("invalid capacity attachment")
        return self

    @property
    def exceeded(self) -> bool:
        return self.estimated_bytes > self.limit_bytes


class N04RetrySummary(Record):
    preparation_issue: ExecutionIssue | None = None
    attempts: list[ObservationAttemptRecord]
    final_attempt_id: Identifier | None
    retry_state: Literal["converged", "exhausted", "capacity_exceeded"]
    retry_exhausted: bool
    preflight: CapacityPreflightRecord | None

    @model_validator(mode="after")
    def check_final(self) -> Self:
        for attempt in self.attempts:
            if isinstance(attempt, ModelObservationAttemptRecord) and (
                not self.preflight
                or self.preflight.stage != "n04"
                or attempt.logical_request_digest
                != self.preflight.logical_request_digest
                or (
                    attempt.envelope is not None
                    and attempt.envelope.visual != self.preflight.observation_visual
                )
            ):
                raise ValueError("N04 attempt differs from capacity preflight")
        if self.preparation_issue is not None:
            if (
                self.retry_state != "exhausted"
                or self.attempts
                or self.final_attempt_id
                or self.retry_exhausted
                or self.preflight
            ):
                raise ValueError("request preparation failed before any invocation")
            return self
        if self.retry_state == "capacity_exceeded":
            if (
                self.attempts
                or self.final_attempt_id
                or self.retry_exhausted
                or not self.preflight
                or not self.preflight.exceeded
            ):
                raise ValueError("capacity rejection cannot consume an attempt")
            return self
        if (
            not self.attempts
            or self.final_attempt_id != self.attempts[-1].final_attempt_id
        ):
            raise ValueError("missing final reconciliation attempt")
        final = self.attempts[-1]
        if isinstance(final, ZeroTaskReconciliationRecord):
            if len(self.attempts) != 1:
                raise ValueError("zero-task record cannot follow a provider attempt")
        elif [r.attempt_index for r in self.attempts] != list(
            range(1, len(self.attempts) + 1)
        ):
            raise ValueError("invalid attempt sequence")
        usable = final.final_reconciliation_status in ("completed", "partial_completed")
        if usable != (self.retry_state == "converged") or (
            usable and self.retry_exhausted
        ):
            raise ValueError("N04 final attempt contradicts retry state")
        return self

    @property
    def final_facts(self) -> list[FinalFactRecord]:
        final = self.attempts[-1] if self.attempts else None
        if isinstance(final, ModelObservationAttemptRecord) and final.envelope:
            return [fact for row in final.envelope.task_outcomes for fact in row.facts]
        return []


class CompactShardRun(Record):
    shard: ObservationShardPlan
    attempts: list[ObservationShardAttempt] = Field(min_length=1)

    @model_validator(mode="after")
    def contiguous_attempts(self) -> Self:
        if [attempt.index for attempt in self.attempts] != list(
            range(1, len(self.attempts) + 1)
        ) or any(not attempt.retryable for attempt in self.attempts[:-1]):
            raise ValueError("invalid shard retry history")
        return self


class GlobalObservationFactRef(Record):
    """Whole-image observation identity, confined to the coordinate archive."""

    source: Literal["observation"] = "observation"
    scope: Literal["GLOBAL"] = "GLOBAL"
    image_execution_id: Identifier
    target_instance_id: None = None
    question_ref: AssetVersionRef
    field_key: Identifier


class GlobalObservationFact(Record):
    fact_ref: GlobalObservationFactRef
    fact_id: Identifier
    execution_ref: Identifier
    status: Literal["KNOWN", "UNKNOWN"]
    value: str | None

    @model_validator(mode="after")
    def check_value(self) -> Self:
        if (self.status == "UNKNOWN") != (self.value is None):
            raise ValueError("only known observations carry a value")
        return self

    def _project(self, target: str) -> FinalFactRecord:
        ref = self.fact_ref
        return FinalFactRecord(
            fact_ref=ResolvedFactRef(
                source="observation",
                scope="TARGET",
                target_instance_id=target,
                image_execution_id=ref.image_execution_id,
                question_ref=ref.question_ref,
                field_key=ref.field_key,
            ),
            fact_id="obs:" + digest(["n04-global-view/1", self.fact_id, target]),
            execution_ref=self.execution_ref,
            status=self.status,
            value=self.value,
        )


def coordinate_global_rules(
    bundle: CompiledBundle,
    plan: GraphImagePlan,
) -> dict[str, list[AssetVersionRef]]:
    matched = {evaluation.rule_ref for evaluation in plan.base.active_evaluations}
    assignments: dict[str, list[AssetVersionRef]] = defaultdict(list)
    keys = {
        entry.question_ref: entry.short_key
        for entry in bundle.n04_plan.question_catalog.entries
    }
    for rule in sorted(bundle.rules, key=lambda row: row.rule_ref.asset_id):
        if rule.rule_ref in matched:
            for binding in rule.question_bindings:
                if binding.target_scope == "GLOBAL":
                    assignments[keys[binding.question_ref]].append(rule.rule_ref)
    return dict(assignments)


class RuleObservationFact(Record):
    fact: FinalFactRecord
    observation_scope: Literal["OBJECT", "OBJECT_GROUP", "GLOBAL"]
    source_fact_id: Identifier


class RuleObservationEvidence(Record):
    target_instance_id: Identifier
    rule_ref: AssetVersionRef
    observations: list[RuleObservationFact]

    @model_validator(mode="after")
    def check_facts(self) -> Self:
        ids = [row.fact.fact_id for row in self.observations]
        if ids != sorted(set(ids)) or any(
            row.fact.fact_ref.source != "observation"
            or row.fact.fact_ref.target_instance_id != self.target_instance_id
            or (row.fact.fact_id == row.source_fact_id)
            == (row.observation_scope == "GLOBAL")
            for row in self.observations
        ):
            raise ValueError("invalid candidate observation identities")
        return self


class CompactN04RetrySummary(Record):
    protocol: Literal["n04-coordinate-shards/1"]
    image_execution_id: Identifier
    deployment_digest: Digest
    plan_digest: Digest
    preparation_issue: ExecutionIssue | None = None
    catalog: dict[QuestionKey, ObservationQuestionOwner]
    global_rules: dict[QuestionKey, list[AssetVersionRef]]
    global_bundle: CompiledBundle | None = None
    shards: list[CompactShardRun]
    final_attempt_id: Identifier | None
    retry_state: Literal["converged", "exhausted", "capacity_exceeded"]
    retry_exhausted: bool
    final_facts: list[FinalFactRecord | GlobalObservationFact]

    def global_views(
        self,
        bound: BoundDeployment,
        plan: GraphImagePlan,
    ) -> dict[tuple[str, AssetVersionRef], list[FinalFactRecord]]:
        """Admit the sealed rule grants and derive frozen target-only consumer views."""
        if self.preparation_issue is not None:
            return {}
        bundle = self.global_bundle
        manifest = bundle.engineering_manifest if bundle else None
        if (
            bundle is None
            or not isinstance(manifest, GraphEngineeringManifest)
            or not isinstance(manifest.graph.execution_config, CompactExecutionConfig)
            or bundle.bundle_digest != bound.bundle_digest
            or bundle.policy_lock != bound.policy_lock
            or manifest.execution_config_digest != bound.execution_config_digest
            or manifest.graph.bindings != bound.bindings
            or (self.image_execution_id, self.deployment_digest, self.plan_digest)
            != (
                plan.base.target_catalog.image_execution_id,
                bound.deployment_digest,
                plan.plan_digest,
            )
            or (plan.base.bundle_digest, plan.deployment_digest)
            != (
                bound.bundle_digest,
                bound.deployment_digest,
            )
            or bundle.n04_plan.question_catalog.coordinate_questions() != self.catalog
            or coordinate_global_rules(bundle, plan) != self.global_rules
        ):
            raise ValueError(
                "coordinate GLOBAL facts lack exact deployment and rule locks"
            )
        grants = {
            self.catalog[key].ref: set(rows) for key, rows in self.global_rules.items()
        }
        rules = {rule.rule_ref: rule for rule in bundle.rules}
        for evaluation in plan.base.active_evaluations:
            rule = rules.get(evaluation.rule_ref)
            if (
                rule is None
                or rule.category_id != evaluation.category_id
                or rule.compiled_ast.target_scope
                not in ("BOTH", evaluation.target_kind)
                or evaluation.applicable_subject_ref not in rule.applicable_subject_refs
            ):
                raise ValueError(
                    "coordinate GLOBAL grant exceeds the rule evaluation scope"
                )
        expected = {
            (e.target_instance_id, question.question_ref, e.rule_ref, e.target_kind)
            for e in plan.base.active_evaluations
            for question in rules[e.rule_ref].question_bindings
            if question.target_scope in ("BOTH", e.target_kind)
        }
        actual = {
            (task.target_instance_id, task.question_ref, rule, task.target_kind)
            for task in plan.base.observation_tasks
            for rule in task.source_rule_refs
        }
        if expected != actual:
            raise ValueError(
                "coordinate target observations differ from exact rule dependencies"
            )
        return {
            (evaluation.target_instance_id, evaluation.rule_ref): [
                fact._project(evaluation.target_instance_id)
                for fact in self.final_facts
                if isinstance(fact, GlobalObservationFact)
                and evaluation.rule_ref in grants[fact.fact_ref.question_ref]
            ]
            for evaluation in plan.base.active_evaluations
        }

    @staticmethod
    def identity(image: str, deployment: str, plan: str, attempts: list[str]) -> str:
        return "n04-frame:" + digest(
            ["n04-coordinate-shards/1", image, deployment, plan, attempts]
        )

    @model_validator(mode="after")
    def atomic_frame(self) -> Self:
        if self.preparation_issue is not None:
            if (
                self.shards
                or self.final_facts
                or self.catalog
                or self.global_rules
                or self.global_bundle is not None
                or self.final_attempt_id
                or self.retry_exhausted
                or self.retry_state == "converged"
            ):
                raise ValueError("invalid coordinate N04 preparation failure")
            return self
        if not self.shards or [row.shard.ordinal for row in self.shards] != list(
            range(len(self.shards))
        ):
            raise ValueError("invalid coordinate N04 shard coverage")
        owners = [owner for shard in self.shards for owner in shard.shard.owners]
        require_unique((owner.target_instance_id for owner in owners), "frame target")
        indices = [owner.i for owner in owners]
        if indices != list(range(indices[0], indices[0] + len(indices))) or indices[
            0
        ] not in (0, 1):
            raise ValueError("coordinate frame indices must be contiguous")
        globals_issued = set(owners[0].q) if indices[0] == 0 else set()
        if (
            self.global_bundle is None
            or globals_issued != self.global_rules.keys()
            or any(
                not rows
                or [r.asset_id for r in rows] != sorted({r.asset_id for r in rows})
                for rows in self.global_rules.values()
            )
        ):
            raise ValueError(
                "coordinate global rule locks differ from issued questions"
            )
        require_unique(
            (row.ref.asset_id for row in self.catalog.values()), "question lock"
        )
        pairs = [(owner, q) for owner in owners for q in owner.q]
        if not {q for _, q in pairs} <= self.catalog.keys():
            raise ValueError("coordinate shard has an unknown question owner")
        finals = [row.attempts[-1] for row in self.shards]
        succeeded = all(row.issue is None for row in finals)
        if self.final_attempt_id != self.identity(
            self.image_execution_id,
            self.deployment_digest,
            self.plan_digest,
            [row.attempt_id for row in finals],
        ):
            raise ValueError("coordinate N04 final identity mismatch")
        if self.retry_state != ("converged" if succeeded else "exhausted") or (
            not succeeded and self.final_facts
        ):
            raise ValueError("coordinate N04 requires atomic frame publication")
        if succeeded:
            if self.retry_exhausted or len(self.final_facts) != len(pairs):
                raise ValueError("invalid coordinate N04 committed fact coverage")
            for fact, (owner, key) in zip(self.final_facts, pairs, strict=True):
                ref = fact.fact_ref
                question = self.catalog[key]
                if (
                    fact.execution_ref != self.final_attempt_id
                    or fact.fact_id != "obs:" + digest([self.final_attempt_id, ref])
                    or ref.image_execution_id != self.image_execution_id
                    or ref.source != "observation"
                    or ref.target_instance_id != owner.target_instance_id
                    or isinstance(fact, GlobalObservationFact) != (owner.i == 0)
                    or ref.question_ref != question.ref
                    or ref.field_key != question.field_key
                    or fact.status not in ("KNOWN", "UNKNOWN")
                    or (
                        fact.status == "KNOWN"
                        and fact.value not in question.definition.known_answers
                    )
                ):
                    raise ValueError("invalid coordinate N04 committed fact identity")
        return self


ObservationSummary: TypeAlias = N04RetrySummary | CompactN04RetrySummary


def rule_observation_evidence(
    summary: ObservationSummary,
    bound: BoundDeployment,
    plan: GraphImagePlan,
) -> list[RuleObservationEvidence]:
    """Materialize only dependencies issued for each exact target and rule."""
    if not bound.rule_scoped_n06:
        raise ValueError("candidate evidence requires a bound coordinate N06 protocol")
    if not isinstance(summary, CompactN04RetrySummary):
        if summary.final_facts or plan.base.observation_tasks:
            raise ValueError(
                "coordinate scoring requires coordinate observation evidence"
            )
        return [
            RuleObservationEvidence(
                target_instance_id=e.target_instance_id,
                rule_ref=e.rule_ref,
                observations=[],
            )
            for e in plan.base.active_evaluations
        ]
    views = summary.global_views(bound, plan)
    direct = {
        (fact.fact_ref.target_instance_id, fact.fact_ref.question_ref): fact
        for fact in summary.final_facts
        if isinstance(fact, FinalFactRecord)
    }
    global_sources = {
        fact.fact_ref.question_ref: fact.fact_id
        for fact in summary.final_facts
        if isinstance(fact, GlobalObservationFact)
    }
    by_rule: dict[tuple[str, AssetVersionRef], list[RuleObservationFact]] = defaultdict(
        list
    )
    expected = {
        (task.target_instance_id, task.question_ref)
        for task in plan.base.observation_tasks
    }
    if summary.retry_state == "converged" and set(direct) != expected:
        raise ValueError("final target observations differ from the exact issued tasks")
    for task in plan.base.observation_tasks:
        fact = direct.get((task.target_instance_id, task.question_ref))
        if fact is None:
            continue
        for rule in task.source_rule_refs:
            by_rule[task.target_instance_id, rule].append(
                RuleObservationFact(
                    fact=fact,
                    observation_scope=task.target_kind,
                    source_fact_id=fact.fact_id,
                )
            )
    for (target, rule), facts in views.items():
        for fact in facts:
            ref = fact.fact_ref.question_ref
            assert ref is not None
            by_rule[target, rule].append(
                RuleObservationFact(
                    fact=fact,
                    observation_scope="GLOBAL",
                    source_fact_id=global_sources[ref],
                )
            )
    return [
        RuleObservationEvidence(
            target_instance_id=e.target_instance_id,
            rule_ref=e.rule_ref,
            observations=sorted(
                by_rule[e.target_instance_id, e.rule_ref],
                key=lambda row: row.fact.fact_id,
            ),
        )
        for e in plan.base.active_evaluations
    ]
