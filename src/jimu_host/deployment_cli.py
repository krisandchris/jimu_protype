"""Build and bind exact scene releases through the local SQLite registry."""

import argparse
import json
import sqlite3
import sys
from collections.abc import Sequence
from importlib import import_module
from pathlib import Path
from typing import TypeVar

from jimu.contracts import AssetVersionRef, DeploymentBindFailure, StrictModel
from jimu.contracts.canonical import canonical_bytes
from jimu.control_plane import AssetLibrary
from jimu.control_plane.launch_evaluation import InstallEvaluation
from jimu.control_plane.library import (
    EvaluationAdmissionRejected,
    LibraryError,
    ReleaseRejected,
)
from jimu.runtime.adapters import AdapterRegistry
from jimu.runtime.wire_json import WireObject, has_duplicate

from .deployment_registry import (
    BuildConfiguration,
    DeploymentApproval,
    DeploymentRegistry,
    RegistryError,
)

_Model = TypeVar("_Model", bound=StrictModel)


class InstallInput(StrictModel):
    configuration: BuildConfiguration
    approval: DeploymentApproval
    launch: InstallEvaluation


def _input(model: type[_Model], path: str) -> _Model:
    wire = sys.stdin.buffer.read() if path == "-" else Path(path).read_bytes()
    value = json.loads(wire, object_pairs_hook=WireObject)
    if has_duplicate(value):
        raise ValueError("duplicate JSON member")
    return model.model_validate(value)


def _registry(spec: str) -> AdapterRegistry:
    module, separator, name = spec.partition(":")
    if not (module and separator and name.isidentifier()):
        raise ValueError("registry factory must be module:callable")
    try:
        factory = getattr(import_module(module), name)
        if not callable(factory):
            raise TypeError("registry factory must be callable")
        registry = factory()
        if not isinstance(registry, AdapterRegistry):
            raise TypeError("registry factory must return AdapterRegistry")
        return registry
    except Exception as exc:
        raise RegistryError("registry_installation_failed", str(exc)) from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path, help="deployment ledger")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build")
    build.add_argument("--library", required=True, type=Path)
    build.add_argument("--evaluation-store", type=Path)
    build.add_argument("release")
    build.add_argument("configuration")
    for name in ("get-build", "export-bundle", "get-deployment", "get-attempt"):
        commands.add_parser(name).add_argument("digest")
    bind = commands.add_parser("bind")
    bind.add_argument("digest", help="build digest")
    bind.add_argument("approval", help="independent deployment approval JSON")
    bind.add_argument("--registry", required=True, help="trusted module:factory")
    install = commands.add_parser("install")
    install.add_argument("--library", required=True, type=Path)
    install.add_argument("--evaluation-store", required=True, type=Path)
    install.add_argument("--registry", required=True)
    install.add_argument("request")
    check = commands.add_parser("check-admission")
    check.add_argument("digest", help="build digest")
    for command in (bind, check):
        command.add_argument("--library", type=Path)
        command.add_argument("--evaluation-store", type=Path)
    return parser


def _execute(args: argparse.Namespace) -> tuple[bytes, int]:
    store = DeploymentRegistry(args.db)
    match args.command:
        case "build":
            release = _input(AssetVersionRef, args.release)
            config = _input(BuildConfiguration, args.configuration)
            record = store.build(
                AssetLibrary(args.library, initialize=False),
                release,
                config,
                evaluation_store=args.evaluation_store,
            )
            return canonical_bytes(record), int(bool(record.errors))
        case "get-build":
            return canonical_bytes(store.get_build(args.digest)), 0
        case "export-bundle":
            return store.export_bundle(args.digest), 0
        case "bind":
            approval = _input(DeploymentApproval, args.approval)
            library = (
                AssetLibrary(args.library, initialize=False) if args.library else None
            )
            attempt = store.bind(
                args.digest,
                approval,
                _registry(args.registry),
                library=library,
                evaluation_store=args.evaluation_store,
            )
            return canonical_bytes(attempt), int(
                isinstance(attempt.outcome, DeploymentBindFailure)
            )
        case "install":
            request = _input(InstallInput, args.request)
            registry = _registry(args.registry)
            trace = store.install(
                AssetLibrary(args.library, initialize=False),
                request.configuration,
                request.approval,
                registry,
                request.launch,
                args.evaluation_store,
            )
            return canonical_bytes(trace), 0
        case "check-admission":
            library = (
                AssetLibrary(args.library, initialize=False) if args.library else None
            )
            proof = store.check_admission(
                args.digest,
                library=library,
                evaluation_store=args.evaluation_store,
            )
            return canonical_bytes(proof), 0
        case "get-deployment":
            return canonical_bytes(store.get_deployment(args.digest)), 0
        case "get-attempt":
            return canonical_bytes(store.get_attempt(args.digest)), 0
    raise RuntimeError(f"unexpected command {args.command}")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        output, code = _execute(args)
    except (ReleaseRejected, EvaluationAdmissionRejected) as exc:
        output, code = (
            canonical_bytes(
                {"code": exc.code, "detail": str(exc), "issues": exc.issues}
            ),
            1,
        )
    except (LibraryError, RegistryError) as exc:
        output, code = canonical_bytes({"code": exc.code, "detail": str(exc)}), 1
    except (ValueError, RecursionError) as exc:
        output, code = canonical_bytes({"code": "invalid_input", "detail": str(exc)}), 1
    except (OSError, sqlite3.Error) as exc:
        output, code = canonical_bytes({"code": "storage_error", "detail": str(exc)}), 1
    stream = sys.stderr.buffer if code else sys.stdout.buffer
    stream.write(
        output if args.command == "export-bundle" and not code else output + b"\n"
    )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
