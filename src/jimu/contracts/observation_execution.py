"""D05 N04 final-attempt reconciliation and the zero-task gate."""

from typing import Annotated, Literal, Self, TypeAlias

from pydantic import Field, JsonValue, PositiveInt, model_validator

from .canonical import digest
from .compiled_plans import BundleQuestionCatalog
from .image_execution import ExecutionIssue
from .image_plan import ImageTargetCatalog, ObservationTask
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
    expected_task_catalog: list[ObservationTask]
    raw_response_ref: Digest
    task_outcomes: list[ObservationTaskOutcome]
    issues: list[ExecutionIssue]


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
