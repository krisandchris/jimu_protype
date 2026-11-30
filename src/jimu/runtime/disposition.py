"""Versioned downstream routing for an UNCERTAIN judgment on a bound deployment."""

from contextlib import closing
from pathlib import Path
from sqlite3 import connect
from typing import Literal

from jimu.contracts import BoundDeployment, CompiledBundle, RuleJudgment, StrictModel
from jimu.contracts.canonical import digest

UnknownPolicy = Literal["manual_review", "silent_log", "recapture"]


class PolicyReceipt(StrictModel):
    deployment: BoundDeployment
    unknown_policy: UnknownPolicy
    policy_digest: str


class UnknownDisposition(StrictModel):
    policy_digest: str
    rule_trace_ref: str
    action: UnknownPolicy | None


class DeploymentPolicies:
    def __init__(self, path: Path) -> None:
        self.path = path

    def register(
        self, bound: BoundDeployment, bundle: CompiledBundle, policy: UnknownPolicy
    ) -> PolicyReceipt:
        if bound.bundle_digest != bundle.bundle_hash:
            raise ValueError("deployment and bundle differ")
        receipt = PolicyReceipt(
            deployment=bound,
            unknown_policy=policy,
            policy_digest=digest(
                ["unknown-disposition/1", bound.deployment_digest, policy]
            ),
        )
        with closing(connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS dispositions "
                "(id TEXT PRIMARY KEY, receipt TEXT NOT NULL, bundle TEXT NOT NULL)"
            )
            db.execute(
                "INSERT OR IGNORE INTO dispositions VALUES (?,?,?)",
                (
                    receipt.policy_digest,
                    receipt.model_dump_json(),
                    bundle.model_dump_json(),
                ),
            )
        return receipt

    def resolve(self, policy_digest: str, judgment: RuleJudgment) -> UnknownDisposition:
        if not self.path.is_file():
            raise ValueError("policy not registered")
        with closing(connect(self.path)) as db:
            row = db.execute(
                "SELECT receipt,bundle FROM dispositions WHERE id=?", (policy_digest,)
            ).fetchone()
        if row is None:
            raise ValueError("policy not registered")
        receipt = PolicyReceipt.model_validate_json(row[0])
        bundle = CompiledBundle.model_validate_json(row[1])
        if (
            receipt.policy_digest != policy_digest
            or receipt.deployment.bundle_digest != bundle.bundle_hash
            or digest(
                [
                    "unknown-disposition/1",
                    receipt.deployment.deployment_digest,
                    receipt.unknown_policy,
                ]
            )
            != policy_digest
        ):
            raise ValueError("policy identity mismatch")
        if not any(
            rule.category_id == judgment.category_id
            and rule.rule_ref == judgment.rule_ref
            for rule in bundle.rules
        ):
            raise ValueError("judgment does not belong to the bound rule catalog")
        return UnknownDisposition(
            policy_digest=policy_digest,
            rule_trace_ref=judgment.rule_trace_ref,
            action=receipt.unknown_policy if judgment.status == "UNCERTAIN" else None,
        )
