"""Check imports and construction of compiler-owned objects against AGENTS.md §2."""

import ast
import json
import subprocess
import sys
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
FORBIDDEN_IMPORTS = {
    "contracts": {"api", "control_plane", "compiler", "runtime"},
    "control_plane": {"api", "compiler", "runtime"},
    "compiler": {"api", "runtime"},
    "runtime": {"api", "control_plane", "compiler"},
}
COMPILER_PUBLICATION_API = {
    "jimu.control_plane.PublicationInput",
    "jimu.control_plane.PublishedRuleV1",
    "jimu.control_plane.PublishedSnapshotV1",
    "jimu.control_plane.PublishedStepV1",
    "jimu.control_plane.validate_declarative_snapshot",
}
COMPILER_PRODUCTS = {
    "CompiledBundle",
    "CompiledN04Plan",
    "CompiledN05Plan",
    "CompiledRuleSpec",
    "CompiledRuleFieldDependency",
    "CompiledRuleToolDependency",
}
MODEL_FACTORIES = {
    "model_construct",
    "model_validate",
    "model_validate_json",
    "model_validate_strings",
}


def _from_import(module: str, member: str) -> tuple[str, str]:
    name = f"{module}.{member}"
    # A package can resolve a child module. A regular module exports attributes.
    package_path = SRC.joinpath(*module.removeprefix("src.").split("."), "__init__.py")
    return name, name if package_path.is_file() else module


def _imports(tree: ast.Module, package: str) -> Iterator[tuple[ast.alias, str, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias, alias.name, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield (alias, *_from_import(module, alias.name))


def _qualified_name(expr: ast.expr, aliases: dict[str, str]) -> str:
    head, dot, tail = ast.unparse(expr).partition(".")
    return aliases.get(head, head) + dot + tail


def _argument(call: ast.Call, index: int, name: str) -> ast.expr | None:
    if len(call.args) > index:
        return call.args[index]
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _dynamic_import(
    call: ast.Call, name: str, package: str, constants: dict[str, str]
) -> str | None:
    if name not in {"importlib.import_module", "__import__", "builtins.__import__"}:
        return None
    module = _argument(call, 0, "name")
    if isinstance(module, ast.Name):
        module_name = constants.get(module.id)
    elif isinstance(module, ast.Constant) and isinstance(module.value, str):
        module_name = module.value
    else:
        module_name = None
    if module_name is None:
        return None
    if name != "importlib.import_module":
        level = _argument(call, 4, "level")
        if (
            isinstance(level, ast.Constant)
            and type(level.value) is int
            and level.value > 0
        ):
            return resolve_name("." * level.value + module_name, package)
    if not module_name.startswith("."):
        return module_name
    base = _argument(call, 1, "package")
    if isinstance(base, ast.Constant) and isinstance(base.value, str):
        return resolve_name(module_name, base.value)
    if isinstance(base, ast.Name) and base.id == "__package__":
        return resolve_name(module_name, package)
    return None


def _boundary_errors(source: str, package: str) -> list[str]:
    tree = ast.parse(source)
    layer = package.split(".")[1]
    forbidden = FORBIDDEN_IMPORTS.get(layer, set())
    errors = []
    aliases = {}
    imports = []
    for alias, target, module in _imports(tree, package):
        aliases[alias.asname or alias.name] = target
        imports.append((alias.lineno, target, module))

    constants = {
        target.id: node.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
        name = _qualified_name(call.func, aliases)
        target = _dynamic_import(call, name, package, constants)
        if target is not None:
            members = _argument(call, 3, "fromlist")
            if (
                name in {"__import__", "builtins.__import__"}
                and isinstance(members, (ast.List, ast.Tuple))
                and members.elts
                and all(
                    isinstance(item, ast.Constant) and isinstance(item.value, str)
                    for item in members.elts
                )
            ):
                for item in members.elts:
                    imports.append((call.lineno, *_from_import(target, item.value)))
            else:
                imports.append((call.lineno, target, target))
        if layer == "control_plane":
            if (
                isinstance(call.func, ast.Attribute)
                and call.func.attr in MODEL_FACTORIES
            ):
                name = _qualified_name(call.func.value, aliases)
            name = name.removeprefix("src.")
            if name in COMPILER_PRODUCTS or (
                name.startswith("jimu.")
                and name.rsplit(".", 1)[-1] in COMPILER_PRODUCTS
            ):
                errors.append(f"line {call.lineno}: {layer} constructs {name}")
    for line, target, module in imports:
        name = target.removeprefix("src.")
        parts = name.split(".")
        if parts[0] == "jimu_host" or (
            len(parts) >= 2 and parts[0] == "jimu" and parts[1] in forbidden
        ):
            errors.append(f"line {line}: {layer} imports {target}")
        elif (
            len(parts) >= 2
            and parts[0] == "jimu"
            and parts[1] != layer
            and any(
                p.startswith("_") for p in module.removeprefix("src.").split(".")[2:]
            )
        ):
            errors.append(f"line {line}: {layer} imports private module {module}")
        elif (
            layer == "compiler"
            and parts[:2] == ["jimu", "control_plane"]
            and name not in COMPILER_PUBLICATION_API
        ):
            errors.append(
                f"line {line}: compiler imports outside the publication API: {target}"
            )
        elif layer == "control_plane" and not (
            parts[0] in sys.stdlib_module_names
            or parts[0] == "pydantic"
            or parts[:2] in (["jimu", "control_plane"], ["jimu", "contracts"])
        ):
            errors.append(f"line {line}: undeclared control-plane dependency {target}")
    return errors


@pytest.mark.parametrize(
    "layer", ["contracts", "control_plane", "compiler", "runtime", "api"]
)
def test_layer_boundaries(layer: str) -> None:
    paths = sorted((SRC / "jimu" / layer).rglob("*.py"))
    assert paths, f"Missing source package jimu.{layer}"
    errors = []
    for path in paths:
        package = ".".join(path.parent.relative_to(SRC).parts)
        for error in _boundary_errors(path.read_text(encoding="utf-8"), package):
            errors.append(f"{path.relative_to(SRC)}: {error}")
    assert not errors, "\n".join(errors)


@pytest.mark.parametrize(
    ("package", "source"),
    [
        ("jimu.compiler", "from ..runtime import comparator"),
        ("jimu.compiler", "from jimu.control_plane._values import declaration_input"),
        ("jimu.compiler", "from jimu.control_plane import RuleDefinition"),
        ("jimu.compiler", "import jimu.control_plane as authoring"),
        (
            "jimu.compiler",
            "from importlib import import_module as load\n"
            'load("jimu.control_plane.assets")',
        ),
        ("jimu.runtime", "from jimu.contracts import _bundle_values"),
        ("jimu.runtime", '__import__("jimu.contracts", fromlist=["_bundle_values"])'),
        ("jimu.runtime", '__import__("jimu", fromlist=["compiler"])'),
        ("jimu.compiler", "from jimu.control_plane import *"),
        (
            "jimu.compiler",
            "from jimu.control_plane.publication_v1 import PublishedRuleV1",
        ),
        ("jimu.control_plane", "from ..contracts._bundle_values import ordered"),
        (
            "jimu.runtime",
            "from importlib import import_module\n"
            'import_module("..contracts._bundle_values", "jimu.runtime")',
        ),
        (
            "jimu.compiler",
            "from importlib import import_module\n"
            'import_module("jimu.control_plane._values")',
        ),
        (
            "jimu.compiler",
            'from importlib import import_module as load\nload("jimu.runtime")',
        ),
        ("jimu.contracts", "import jimu.compiler.packing as packing"),
        ("jimu.contracts", "from src.jimu import runtime"),
        ("jimu.contracts", "from ..control_plane import assets"),
        ("jimu.runtime.evidence", "from ... import control_plane as assets"),
        ("jimu.runtime", "from jimu import compiler"),
        (
            "jimu.runtime",
            "from importlib import import_module\n"
            'import_module("jimu.compiler.operators")',
        ),
        (
            "jimu.runtime",
            'import importlib as il\nil.import_module(name="jimu.control_plane")',
        ),
        (
            "jimu.contracts",
            "from importlib import import_module as load\n"
            'load("..runtime", __package__)',
        ),
        ("jimu.runtime", '__import__("jimu.compiler.rule_ast")'),
        (
            "jimu.runtime",
            'from importlib import import_module\nimport_module("jimu_host")',
        ),
        ("jimu.contracts", "from jimu_host import vllm_observation"),
        (
            "jimu.runtime",
            "from importlib import import_module as load\n"
            'load("jimu.control_plane.assets")',
        ),
        ("jimu.control_plane", "from jimu.compiler import compile_bundle"),
        ("jimu.control_plane", "from ..runtime import comparator"),
        (
            "jimu.control_plane",
            "from importlib import import_module as load\n"
            'load("..compiler", __package__)',
        ),
        (
            "jimu.control_plane",
            'import importlib as il\nil.import_module("jimu.runtime")',
        ),
        ("jimu.contracts", '__import__("jimu.control_plane.assets")'),
        (
            "jimu.control_plane",
            'import importlib\nmod = "jimu.compiler.operators"\n'
            "def dispatch(): return importlib.import_module(mod)",
        ),
        ("jimu.contracts", "from jimu.api import app"),
        ("jimu.control_plane", "from .. import api"),
        ("jimu.compiler", "import jimu.api.app"),
        ("jimu.runtime", '__import__("jimu.api.app")'),
        ("jimu.api", "from jimu_host import execution_tasks"),
        ("jimu.control_plane", "from fastapi import FastAPI"),
        ("jimu.control_plane", "from ..contracts import CompiledBundle as B\nB()"),
        (
            "jimu.control_plane",
            "from ..contracts import CompiledN05Plan as P\nP.model_validate_json('{}')",
        ),
        (
            "jimu.control_plane.api",
            "from ... import contracts as c\nc.CompiledRuleFieldDependency()",
        ),
        (
            "jimu.control_plane",
            "from ..contracts import CompiledRuleToolDependency as Dep\n"
            "Dep.model_validate({})",
        ),
    ],
)
def test_forbidden_dependencies_are_detected(package: str, source: str) -> None:
    assert _boundary_errors(source, package)


@pytest.mark.parametrize(
    ("package", "source"),
    [
        (
            "jimu.compiler",
            "from jimu.control_plane import validate_declarative_snapshot",
        ),
        ("jimu.compiler", "from jimu.control_plane import PublishedSnapshotV1"),
        ("jimu.runtime.evidence", "from ...contracts import AssetVersionRef"),
        ("jimu.contracts", "from .base import StrictModel"),
        (
            "jimu.runtime",
            'from importlib import import_module\nimport_module("jimu.contracts")',
        ),
        (
            "jimu.control_plane",
            "from jimu.contracts import AssetVersionRef\n"
            "from .assets import RuleDefinition\nfrom pydantic import Field\n"
            "from hashlib import sha256",
        ),
    ],
)
def test_permitted_dependencies_are_accepted(package: str, source: str) -> None:
    assert _boundary_errors(source, package) == []


@pytest.mark.parametrize(
    ("layer", "probe"),
    [
        ("contracts", False),
        ("control_plane", False),
        ("compiler", False),
        ("runtime", False),
        pytest.param("runtime", True, id="socket-hook-at-import"),
    ],
)
def test_public_entry_points_import_in_isolation(layer: str, probe: bool) -> None:
    from tests.bundle_samples import engineering_locks
    from tests.control_plane.samples import sample_snapshot
    from tests.graph_samples import graph_bundle

    script = """
import sys
network = []
blocked_io = (
    "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.sendto",
)
def offline(event, args):
    if event in blocked_io:
        network.append(event)
        raise RuntimeError(event)
sys.addaudithook(offline)

import json
import runpy

src, layer, probe, *forbidden = sys.argv[1:]
sys.path.insert(0, src)
sys.argv = ["verify_schemas"]
attempts = []
def forbidden_layer(name):
    return any(name == base or name.startswith(base + ".") for base in forbidden)
class WatchImports:
    def find_spec(self, fullname, path, target=None):
        if probe == "1" and fullname in ("jimu", "tests.runtime.graph_host"):
            try:
                sys.audit("socket.connect", None, None)
            except RuntimeError as exc:
                assert exc.args == ("socket.connect",)
            else:
                raise AssertionError("network guard missing at import: " + fullname)
        if forbidden_layer(fullname):
            attempts.append(fullname)
        return None
sys.meta_path.insert(0, WatchImports())
if layer == "contracts":
    from jimu import contracts
    runpy.run_module("jimu.contracts.verify_schemas", run_name="__main__")
    for name in ("validate_n06_output", "available_comparison_status", "compare_target",
                 "resolve_top_verdict", "compile_rule_ast", "evaluate_rule",
                 "adjudicate_target", "validate_declarative_snapshot", "compile_bundle",
                 "adjudicate_bundle_target", "plan_bundle_image"):
        assert not hasattr(contracts, name)
    assert not hasattr(contracts.N06RankingPolicy, "rank")
    assert not hasattr(contracts.TargetASTSummary, "from_judgments")
elif layer == "control_plane":
    from jimu.control_plane import DeclarativeSnapshot, validate_declarative_snapshot
    DeclarativeSnapshot.model_json_schema()
    assert validate_declarative_snapshot(sys.stdin.read()) == []
elif layer == "compiler":
    import json
    from jimu.compiler import compile_bundle
    from jimu.contracts import BundleEngineeringManifest
    release, manifest = json.load(sys.stdin)
    locks = BundleEngineeringManifest.model_validate(manifest)
    assert compile_bundle(release, engineering_manifest=locks).bundle is not None
else:
    from jimu.runtime import adjudicate_bundle_target, plan_bundle_image
    import asyncio
    from pathlib import Path
    from jimu.runtime.orchestrator import run_image, resume_delivery
    from jimu.runtime.ast_engine import evaluate_rule
    from jimu.runtime.target_adjudication import adjudicate_target
    from jimu.runtime.n06_ranking import validate_n06_output
    from jimu.runtime.comparator import compare_target
    from jimu.contracts import CompiledBundle
    sys.path.append(str(Path(src).parent))
    from tests.runtime.graph_host import Host
    host = Host(CompiledBundle.model_validate_json(sys.stdin.read()))
    result = asyncio.run(host.run())
    assert result.execution_outcome == "evaluated" and len(result.archive.receipts) == 2
assert network == (["socket.connect"] * 2 if probe == "1" else []), network
loaded = sorted(n for n in sys.modules if forbidden_layer(n))
audit = {"loaded": loaded, "imports": attempts}
assert audit == {"loaded": [], "imports": []}, audit
print(layer, json.dumps(audit), file=sys.stderr)
"""
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            script,
            str(SRC),
            layer,
            str(int(probe)),
            "jimu_host",
            *("jimu." + name for name in sorted(FORBIDDEN_IMPORTS[layer])),
            *(
                (
                    "httpx",
                    "requests",
                    "aiohttp",
                    "urllib3",
                    "urllib.request",
                    "openai",
                    "vllm",
                    "torch",
                    "transformers",
                    "onnxruntime",
                )
                if layer == "runtime"
                else ()
            ),
        ],
        input=(
            json.dumps(
                [sample_snapshot().model_dump(), engineering_locks().model_dump()]
            )
            if layer == "compiler"
            else sample_snapshot().model_dump_json()
            if layer == "control_plane"
            else graph_bundle().model_dump_json()
            if layer == "runtime"
            else ""
        ),
        text=True,
        cwd=SRC.parent,
        stdout=subprocess.DEVNULL,
        check=True,
    )


def test_standalone_schema_gate_rejects_a_loaded_authoring_layer():
    script = """
import runpy, sys
sys.path.insert(0, sys.argv.pop())
import jimu.control_plane
runpy.run_module("jimu.contracts.verify_schemas", run_name="__main__")
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", script, str(SRC)],
        cwd=SRC.parent,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert result.returncode != 0 and "Schema import audit failed" in result.stderr
    assert '"jimu.control_plane"' in result.stderr
