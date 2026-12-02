"""Plan and atomically import the ARES V4.2.20 capability drafts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from sqlite3 import connect
from typing import Literal, Self
from urllib.request import Request, urlopen

from pydantic import Field, TypeAdapter, model_validator

from jimu.contracts import StrictModel
from jimu.contracts.base import require_unique, require_unique_keys
from jimu.contracts.observation_question import ObservationQuestionV1
from jimu.control_plane import AssetLibrary
from jimu.control_plane.assets import (
    AuthoredGroundingTerms,
    QuestionDefinition,
    RuleDefinition,
    SubjectDefinition,
    ToolCapabilityDefinition,
    single_answer_question_fields,
)
from jimu.control_plane.hashing import canonical_json, seal_declaration
from jimu.control_plane.library import ImportReceipt

CATALOG = Path(__file__).with_name("catalog.json")
VERSION = "ares-4.2.20"
CAPABILITY_KINDS = ("subject", "question", "tool", "rule")
SeedAsset = SubjectDefinition | QuestionDefinition
CatalogAsset = SeedAsset | ToolCapabilityDefinition | RuleDefinition


class Source(StrictModel):
    filename: str
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Subject(StrictModel):
    key: str
    asset_id: str
    name: str
    description: str
    grounding_terms: AuthoredGroundingTerms | None


class Question(StrictModel):
    asset_id: str
    name: str
    observation: ObservationQuestionV1


class QuestionUse(StrictModel):
    asset_id: str
    scope: Literal["GLOBAL", "OBJECT"]


class ToolBinding(StrictModel):
    service_location: str
    service_camera: str
    source_points: list[str]


class ToolEvidence(StrictModel):
    name: str
    profile: str
    job_type: str
    implementation: Literal["http"]
    semantics_to_verify: str
    source_bindings: list[ToolBinding]
    missing: list[str]


class TaskMapping(StrictModel):
    task_id: str
    name: str
    subject: str
    questions: list[QuestionUse]
    tool: str | None
    source_grounding: Literal[
        "skipped",
        "after-n02-positive",
        "whole-image-inspection-with-grounding",
        "task-grounding",
    ]
    ares_path: str
    rule_note: str


class Catalog(StrictModel):
    sources: list[Source]
    subjects: list[Subject]
    questions: list[Question]
    tools: list[ToolEvidence]
    tasks: list[TaskMapping]

    @model_validator(mode="after")
    def validate_references(self) -> Self:
        require_unique_keys((s.key for s in self.subjects), "subject revision")
        require_unique_keys((q.asset_id for q in self.questions), "question")
        require_unique_keys((t.profile for t in self.tools), "tool profile")
        require_unique_keys((t.task_id for t in self.tasks), "task")
        subjects = {s.key: s for s in self.subjects}
        questions = {q.asset_id for q in self.questions}
        tools = {t.profile for t in self.tools}
        for task in self.tasks:
            require_unique_keys((q.asset_id for q in task.questions), task.task_id)
            if (
                task.subject not in subjects
                or any(q.asset_id not in questions for q in task.questions)
                or (task.tool is not None and task.tool not in tools)
            ):
                raise ValueError(f"unresolved dependency in {task.task_id}")
            if subjects[task.subject].grounding_terms is None and (
                task.source_grounding != "skipped"
                or any(q.scope != "GLOBAL" for q in task.questions)
            ):
                raise ValueError(f"missing grounding terms in {task.task_id}")
        if (
            {t.subject for t in self.tasks} != set(subjects)
            or {q.asset_id for t in self.tasks for q in t.questions} != questions
            or {t.tool for t in self.tasks if t.tool is not None} != tools
        ):
            raise ValueError("unreferenced capability")
        return self


@dataclass(frozen=True)
class Selection:
    asset: SeedAsset
    insert: bool
    occupied: Sequence[CatalogAsset]

    def reference(self) -> dict[str, object]:
        return {
            "ref": self.asset.asset_ref.model_dump(mode="json"),
            "name": self.asset.name,
            "lifecycle_status": self.asset.lifecycle_status,
        }

    def report(self, receipt: ImportReceipt | None = None) -> dict[str, object]:
        insert = (
            self.insert if receipt is None else self.asset.asset_ref in receipt.inserted
        )
        desired = comparable_fields(self.asset)
        return {
            **self.reference(),
            "action": "insert" if insert else "reuse_exact",
            "other_revisions": [
                {
                    "version": prior.version,
                    "content_hash": prior.content_hash,
                    "lifecycle_status": prior.lifecycle_status,
                    "changed_fields": sorted(
                        field
                        for field, value in comparable_fields(prior).items()
                        if desired.get(field) != value
                    ),
                }
                for prior in self.occupied
                if prior.version != self.asset.version
            ],
        }


def comparable_fields(asset: CatalogAsset) -> dict[str, object]:
    fields: dict[str, object] = asset.model_dump(exclude={"content_hash", "version"})
    if isinstance(asset, QuestionDefinition):
        fields["output_fields"] = sorted(map(canonical_json, asset.output_fields))
    return fields


def at_version(asset: SeedAsset, version: str) -> SeedAsset:
    return seal_declaration(
        type(asset), {**asset.model_dump(exclude={"content_hash"}), "version": version}
    )


def matches(current: CatalogAsset, desired: SeedAsset) -> bool:
    return (
        type(current) is type(desired)
        and current.asset_ref == desired.asset_ref
        and current.metadata == desired.metadata
        and current.name == desired.name
        and current.description == desired.description
    )


def select(asset: SeedAsset, catalog: list[CatalogAsset]) -> Selection:
    primary = asset.version
    stem = f"{primary}-{asset.content_hash.removeprefix('sha256:')[:12]}"
    related = [
        prior
        for prior in catalog
        if isinstance(prior, (SubjectDefinition, QuestionDefinition))
        and prior.asset_type == asset.asset_type
        and prior.asset_id == asset.asset_id
    ]
    used = {prior.version: prior for prior in related}
    # Search past gaps left by a lifecycle change or a removed test fixture.
    versions = [primary, stem, *sorted(v for v in used if v.startswith(stem + "-"))]
    for version in versions:
        current = used.get(version)
        desired = at_version(asset, version)
        if (
            current is not None
            and current.lifecycle_status != "deprecated"
            and matches(current, desired)
        ):
            return Selection(current, False, related)
    version = primary
    if version in used:
        version = stem
        ordinal = 2
        while version in used:
            version = f"{stem}-{ordinal}"
            ordinal += 1
    return Selection(at_version(asset, version), True, related)


def plan(
    source: Catalog,
    existing: list[CatalogAsset],
) -> tuple[dict[str, Selection], dict[str, Selection]]:
    subjects = {}
    for row in source.subjects:
        _, _, variant = row.key.partition("/")
        version = f"{VERSION}-{variant}" if variant else VERSION
        asset = seal_declaration(
            SubjectDefinition,
            {
                "subject_id": row.asset_id,
                "name": row.name,
                "description": row.description,
                "subject_type": "object",
                "grounding_terms": row.grounding_terms,
                "version": version,
                "lifecycle_status": "draft",
            },
        )
        subjects[row.key] = select(asset, existing)
    questions = {}
    for question in source.questions:
        question_asset = seal_declaration(
            QuestionDefinition,
            {
                "question_id": question.asset_id,
                "name": question.name,
                "description": "",
                "version": VERSION,
                "lifecycle_status": "draft",
                **single_answer_question_fields(question.observation),
            },
        )
        questions[question.asset_id] = select(question_asset, existing)
    return subjects, questions


def key(asset: CatalogAsset) -> tuple[str, str, str]:
    return asset.asset_type, asset.asset_id, asset.version


def counts(assets: list[CatalogAsset]) -> dict[str, int]:
    by_kind: Counter[str] = Counter(asset.asset_type for asset in assets)
    return capability_counts(by_kind)


def capability_counts(by_kind: dict[str, int]) -> dict[str, int]:
    return {kind: by_kind.get(kind, 0) for kind in CAPABILITY_KINDS}


def request_json(url: str, payload: dict[str, object] | None = None) -> object:
    if payload is None:
        request = Request(url)
    else:
        request = Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
        )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def validate_http(api: str, selections: list[Selection]) -> None:
    for selection in selections:
        asset = selection.asset
        signed = request_json(
            f"{api}/assets/hash", {"asset_json": asset.model_dump_json()}
        )
        if signed != asset.asset_ref.model_dump(mode="json"):
            raise ValueError(f"HTTP validation disagrees for {key(asset)}")
        if isinstance(asset, QuestionDefinition):
            observation = asset.single_answer
            assert observation is not None
            preview = request_json(
                f"{api}/capabilities/new-observation-preview",
                observation.model_dump(mode="json"),
            )
            if preview != observation.model_definition().model_dump(mode="json"):
                raise ValueError(f"HTTP model projection disagrees for {key(asset)}")


def verify_http_revisions(api: str, selections: list[Selection]) -> None:
    current = request_json(f"{api}/capabilities")
    assets = TypeAdapter(list[CatalogAsset]).validate_python(current)
    require_unique((key(asset) for asset in assets), "HTTP revision")
    indexed = {key(asset): asset for asset in assets}
    for selection in selections:
        asset = selection.asset
        saved = indexed.get(key(asset))
        if (
            saved is None
            or saved.lifecycle_status != asset.lifecycle_status
            or not matches(saved, asset)
        ):
            raise ValueError(f"Exact HTTP readback failed for {key(asset)}")


def backup_database(source: Path, destination: Path) -> None:
    os.close(os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    with (
        closing(connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original,
        closing(connect(destination)) as backup,
    ):
        original.backup(backup)


def apply_plan(
    library: AssetLibrary,
    selections: list[Selection],
    receipt_id: str,
) -> ImportReceipt:
    # Include planned reuses so the write transaction checks their exact bodies.
    payload = "[" + ",".join(s.asset.model_dump_json() for s in selections) + "]"
    return library.import_json_with_receipt(payload, receipt_id=receipt_id)


def task_report(
    task: TaskMapping,
    subjects: dict[str, Selection],
    questions: dict[str, Selection],
    tools: dict[str, dict[str, object]],
) -> dict[str, object]:
    return {
        **task.model_dump(exclude={"subject", "questions", "tool"}, mode="json"),
        "status": "draft_reference_mapping",
        "subject": subjects[task.subject].reference(),
        "questions": [
            {
                **questions[use.asset_id].reference(),
                "scope": use.scope,
                "field_key": "answer",
            }
            for use in task.questions
        ],
        "tool": tools[task.tool] if task.tool is not None else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--apply", action="store_true")
    modes.add_argument(
        "--verify", action="store_true", help="Read back without writing"
    )
    modes.add_argument("--read-receipt", help="Read the committed SQLite receipt")
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--api", help="Optional base URL ending in /api/v1")
    parser.add_argument("--receipt-id", help="Unique operation ID for --apply")
    args = parser.parse_args()
    if args.apply != (args.backup is not None) or args.apply != bool(args.receipt_id):
        parser.error("--apply requires a new --backup path and --receipt-id")
    if args.read_receipt and args.api:
        parser.error("--read-receipt reads SQLite directly")
    if args.verify and not args.api:
        parser.error("--verify requires --api")
    if not args.db.is_file():
        parser.error("--db must point to an existing JIMU asset library")
    library = AssetLibrary(args.db, initialize=False)
    if args.read_receipt:
        saved = library.read_import_receipt(args.read_receipt)
        if saved is None:
            raise SystemExit(f"No committed receipt for {args.read_receipt}")
        print(saved.model_dump_json(indent=2))
        return
    if args.apply and library.read_import_receipt(args.receipt_id) is not None:
        raise SystemExit("Receipt ID already used. Use --read-receipt.")
    source_bytes = CATALOG.read_bytes()
    source = Catalog.model_validate_json(source_bytes)
    before = library.capability_catalog()
    subjects, questions = plan(source, before)
    selections = [*subjects.values(), *questions.values()]
    if args.api and not args.verify:
        validate_http(args.api, selections)
    receipt = None
    readback: dict[str, str] = {"status": "not_requested"}
    if args.apply:
        backup_database(args.db, args.backup)
        receipt = apply_plan(library, selections, args.receipt_id)
    if args.api and (args.apply or args.verify):
        try:
            if args.verify and any(selection.insert for selection in selections):
                raise ValueError("The database still has planned revisions to apply")
            verify_http_revisions(args.api, selections)
            readback = {"status": "passed"}
        except (OSError, ValueError) as exc:
            readback = {"status": "failed", "detail": str(exc)}
    tools = {
        row.profile: {**row.model_dump(mode="json"), "status": "blocked", "ref": None}
        for row in source.tools
    }
    print(
        json.dumps(
            {
                "mode": "apply" if args.apply else "verify" if args.verify else "plan",
                "catalog_sha256": hashlib.sha256(source_bytes).hexdigest(),
                "sources": [entry.model_dump(mode="json") for entry in source.sources],
                "before": capability_counts(receipt.before)
                if receipt
                else counts(before),
                "planned_additions": counts([s.asset for s in selections if s.insert]),
                "after": capability_counts(receipt.after)
                if receipt
                else counts(before),
                "inserted": (
                    [ref.model_dump(mode="json") for ref in receipt.inserted]
                    if receipt
                    else []
                ),
                "commit": receipt.model_dump(mode="json") if receipt else None,
                "api_readback": readback,
                "subjects": {k: v.report(receipt) for k, v in subjects.items()},
                "questions": {k: v.report(receipt) for k, v in questions.items()},
                "tools": list(tools.values()),
                "tasks": [
                    task_report(t, subjects, questions, tools) for t in source.tasks
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    if readback["status"] == "failed":
        sys.exit(3)


if __name__ == "__main__":
    main()
