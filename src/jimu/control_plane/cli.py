"""JSON command-line access to the local declaration library."""

import argparse
import os
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import get_args

from pydantic import TypeAdapter, ValidationError

from jimu.contracts import AssetVersionRef
from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.snapshot_values import AssetType

from .evaluation_reports import ReportSelection
from .impact_gate import ImpactReview
from .library import (
    AssetLibrary,
    EvaluationAdmissionRejected,
    ImpactReviewRequired,
    LibraryError,
    ReleaseRejected,
)
from .offline_gate import OfflineEvidence
from .validation import _load_declaration_json


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("import", "publish", "export", "read", "read-evaluation-lock"):
        command = commands.add_parser(name)
        command.add_argument("json_file", help="JSON file or - for stdin")
        if name == "import":
            command.add_argument("--review", type=Path, help="exact impact review JSON")
        if name == "publish":
            command.add_argument("--evaluation-reports", type=Path)
            command.add_argument("--offline-evidence", type=Path)
    for name in ("get", "references", "impact", "deprecate", "delete"):
        command = commands.add_parser(name)
        command.add_argument(
            "asset_type",
            choices=[kind for kind in get_args(AssetType) if kind != "scenario"],
        )
        command.add_argument(
            "json_file", help="AssetVersionRef JSON file or - for stdin"
        )
    commands.add_parser("rebuild-index")
    commands.add_parser("initialize")
    return parser


def _execute(args: argparse.Namespace) -> bytes:
    command = args.command
    library = AssetLibrary(args.db, initialize=False)
    if command == "initialize":
        library.initialize()
        return b'{"initialized":true}'
    if command == "rebuild-index":
        library.rebuild_reference_index()
        return b'{"rebuilt":true}'

    payload = (
        sys.stdin.buffer.read()
        if args.json_file == "-"
        else Path(args.json_file).read_bytes()
    )
    if command == "import":
        if not library.path.exists():
            library.initialize()
        review = (
            ImpactReview.model_validate(
                _load_declaration_json(args.review.read_bytes())
            )
            if args.review is not None
            else None
        )
        return canonical_bytes(library.import_json(payload, review=review))
    if command == "publish":
        reports = (
            TypeAdapter(list[ReportSelection]).validate_json(
                args.evaluation_reports.read_bytes()
            )
            if args.evaluation_reports is not None
            else None
        )

        configured = os.getenv("JIMU_OFFLINE_EVIDENCE")
        source = args.offline_evidence or (Path(configured) if configured else None)

        def evidence() -> OfflineEvidence:
            assert source is not None
            return OfflineEvidence.model_validate_json(source.read_bytes())

        return canonical_bytes(
            library.publish_json(
                payload,
                evaluation_reports=reports,
                legacy_evidence=evidence if source is not None else None,
            )
        )
    ref = AssetVersionRef.model_validate(_load_declaration_json(payload))
    if command == "export":
        return library.export_snapshot(ref)
    if command == "read":
        return canonical_bytes(library.read_release(ref).published_inputs)
    if command == "read-evaluation-lock":
        return canonical_bytes(library.release_evaluation_lock(ref))
    kind: AssetType = args.asset_type
    match command:
        case "get":
            return canonical_bytes(library.get_asset(kind, ref))
        case "references":
            return canonical_bytes(library.references(kind, ref))
        case "impact":
            return canonical_bytes(library.impact(kind, ref))
        case "deprecate":
            return canonical_bytes(library.deprecate(kind, ref))
        case "delete":
            library.delete(kind, ref)
            return b"null"
    raise RuntimeError(f"unexpected command {command}")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        output = _execute(args)
    except ImpactReviewRequired as exc:
        error = {"code": exc.code, "detail": str(exc), "impacts": exc.impacts}
    except ReleaseRejected as exc:
        error = {"code": exc.code, "detail": str(exc), "issues": exc.issues}
    except EvaluationAdmissionRejected as exc:
        error = {"code": exc.code, "detail": str(exc), "issues": exc.issues}
    except LibraryError as exc:
        error = {"code": exc.code, "detail": str(exc)}
    except ValidationError as exc:
        error = {"code": "invalid_declaration", "detail": str(exc)}
    except (ValueError, RecursionError) as exc:
        error = {"code": "invalid_input", "detail": str(exc)}
    except (OSError, sqlite3.Error) as exc:
        error = {"code": "storage_error", "detail": str(exc)}
    else:
        sys.stdout.buffer.write(output + b"\n")
        return 0
    sys.stderr.buffer.write(canonical_bytes(error) + b"\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
