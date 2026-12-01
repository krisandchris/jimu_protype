"""Run or inspect a registered image execution on the local host."""

import argparse
import asyncio
import importlib
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import cast

from jimu.contracts import CompiledBundle, ImageExecutionInput, N01TaskContext
from jimu.contracts.canonical import canonical_bytes
from jimu.runtime.adapters import AdapterRegistry

from .deployment_registry import RegistryError
from .execution_tasks import ExecutionTasks, Installer, TaskError
from .observation_readback import read_observation_archive
from .physical import PhysicalArchive


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("--ledger", required=True, type=Path)
    run.add_argument("--deployment", required=True)
    run.add_argument("--build")
    run.add_argument("--image", required=True, type=Path)
    run.add_argument("--image-ref", required=True)
    run.add_argument("--n02-mode", choices=["subject", "rule_probability"])
    run.add_argument("--installer", required=True, help="Trusted module:factory")
    commands.add_parser("show")
    observation = commands.add_parser("show-n04")
    observation.add_argument("--deployment", required=True)
    observation.add_argument("--attempt")
    wire = commands.add_parser("wire")
    wire.add_argument("ref")
    for command in (run, commands.choices["show"], wire, observation):
        command.add_argument("--execution-id", required=True)
    return parser


def _installer(spec: str) -> Installer:
    module, sep, name = spec.partition(":")
    if not sep or not module or not name:
        raise TaskError("INVALID_INSTALLER", "expected module:factory")

    def install(
        bundle: CompiledBundle, archive: PhysicalArchive, image: ImageExecutionInput
    ) -> AbstractContextManager[AdapterRegistry]:
        factory = getattr(importlib.import_module(module), name, None)
        if not callable(factory):
            raise TaskError("INVALID_INSTALLER", spec)
        return cast(Installer, factory)(bundle, archive, image)

    return install


async def _execute(args: argparse.Namespace) -> bytes:
    tasks = ExecutionTasks(args.archive)
    execution_id = args.execution_id
    if args.command == "wire":
        return await tasks.wire(execution_id, args.ref)
    if args.command == "show":
        return canonical_bytes(await tasks.show(execution_id)) + b"\n"
    if args.command == "show-n04":
        return (
            canonical_bytes(
                await read_observation_archive(
                    tasks, execution_id, args.deployment, args.attempt
                )
            )
            + b"\n"
        )
    result = await tasks.run(
        args.ledger,
        _installer(args.installer),
        deployment_digest=args.deployment,
        build_digest=args.build,
        execution_id=execution_id,
        image=args.image.read_bytes(),
        image_ref=args.image_ref,
        context=N01TaskContext(n02_mode=args.n02_mode) if args.n02_mode else None,
    )
    return canonical_bytes(result) + b"\n"


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        payload = asyncio.run(_execute(args))
    except (ValueError, OSError, LookupError, ImportError, sqlite3.Error) as exc:
        code = (
            exc.code
            if isinstance(exc, (TaskError, RegistryError))
            else type(exc).__name__
        )
        sys.stderr.buffer.write(
            canonical_bytes({"code": code, "detail": str(exc)}) + b"\n"
        )
        return 1
    sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
