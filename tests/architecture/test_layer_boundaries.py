"""Check imports and construction of compiler-owned objects against AGENTS.md §2."""

import ast
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
FORBIDDEN_IMPORTS = {
    "contracts": {"control_plane", "compiler", "runtime"},
    "runtime": {"control_plane", "compiler"},
}
COMPILER_PRODUCTS = {
    "CompiledBundle",
    "CompiledRuleFieldDependency",
    "CompiledRuleToolDependency",
}
MODEL_FACTORIES = {
    "model_construct",
    "model_validate",
    "model_validate_json",
    "model_validate_strings",
}


def _imports(tree: ast.Module, package: str) -> Iterator[tuple[ast.alias, str]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias, alias.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                yield alias, f"{module}.{alias.name}"


def _qualified_name(expr: ast.expr, aliases: dict[str, str]) -> str:
    head, dot, tail = ast.unparse(expr).partition(".")
    return aliases.get(head, head) + dot + tail


def _argument(call: ast.Call, index: int, name: str) -> ast.expr | None:
    if len(call.args) > index:
        return call.args[index]
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _dynamic_import(call: ast.Call, name: str, package: str) -> str | None:
    if name not in {"importlib.import_module", "__import__", "builtins.__import__"}:
        return None
    module = _argument(call, 0, "name")
    if not isinstance(module, ast.Constant) or not isinstance(module.value, str):
        return None
    if name != "importlib.import_module":
        level = _argument(call, 4, "level")
        if (
            isinstance(level, ast.Constant)
            and type(level.value) is int
            and level.value > 0
        ):
            return resolve_name("." * level.value + module.value, package)
    if not module.value.startswith("."):
        return module.value
    base = _argument(call, 1, "package")
    if isinstance(base, ast.Constant) and isinstance(base.value, str):
        return resolve_name(module.value, base.value)
    if isinstance(base, ast.Name) and base.id == "__package__":
        return resolve_name(module.value, package)
    return None


def _boundary_errors(source: str, package: str) -> list[str]:
    tree = ast.parse(source)
    layer = package.split(".")[1]
    forbidden = FORBIDDEN_IMPORTS.get(layer, set())
    errors = []
    aliases = {}
    imports = []
    for alias, target in _imports(tree, package):
        aliases[alias.asname or alias.name] = target
        imports.append((alias.lineno, target))

    for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
        name = _qualified_name(call.func, aliases)
        target = _dynamic_import(call, name, package)
        if target is not None:
            imports.append((call.lineno, target))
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
    for line, target in imports:
        parts = target.removeprefix("src.").split(".")
        if len(parts) >= 2 and parts[0] == "jimu" and parts[1] in forbidden:
            errors.append(f"line {line}: {layer} imports {target}")
    return errors


@pytest.mark.parametrize("layer", ["contracts", "control_plane", "runtime"])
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
        ("jimu.control_plane", "from ..contracts import CompiledBundle as B\nB()"),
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
        ("jimu.runtime.evidence", "from ...contracts import AssetVersionRef"),
        ("jimu.contracts", "from .base import StrictModel"),
        (
            "jimu.runtime",
            'from importlib import import_module\nimport_module("jimu.contracts")',
        ),
        (
            "jimu.control_plane",
            "from jimu.contracts import CompiledBundle\n"
            "from jimu.compiler import compile_bundle\n"
            "bundle: CompiledBundle = compile_bundle()",
        ),
    ],
)
def test_permitted_dependencies_are_accepted(package: str, source: str) -> None:
    assert _boundary_errors(source, package) == []


def test_contracts_gate_runs_without_loading_runtime_or_compiler() -> None:
    import subprocess
    import sys

    script = """
import sys
import runpy
from jimu import contracts
runpy.run_module("jimu.contracts.verify_schemas", run_name="__main__")
assert not any(n == layer or n.startswith(layer + ".") for n in sys.modules
               for layer in ("jimu.runtime", "jimu.compiler"))
for n in ('validate_n06_output', 'available_comparison_status',
          'compare_target', 'resolve_top_verdict', 'compile_rule_ast',
          'evaluate_rule', 'adjudicate_target'):
    assert not hasattr(contracts, n)
assert not hasattr(contracts.N06RankingPolicy, 'rank')
assert not hasattr(contracts.TargetASTSummary, 'from_judgments')
"""
    subprocess.run(
        [sys.executable, "-c", script],
        cwd=SRC.parent,
        stdout=subprocess.DEVNULL,
        check=True,
    )


def test_runtime_entry_points_import_in_isolation():
    import subprocess
    import sys

    script = """
import sys
sys.path.insert(0, sys.argv[1])
forbidden = ("jimu.compiler", "jimu.control_plane")
attempts = []
def forbidden_layer(name):
    return any(name == layer or name.startswith(layer + ".") for layer in forbidden)
class WatchImports:
    def find_spec(self, fullname, path, target=None):
        if forbidden_layer(fullname):
            attempts.append(fullname)
        return None
sys.meta_path.insert(0, WatchImports())
from jimu.runtime.ast_engine import evaluate_rule
from jimu.runtime.target_adjudication import adjudicate_target
from jimu.runtime.n06_ranking import validate_n06_output
from jimu.runtime.comparator import compare_target
assert not attempts, attempts
assert not any(forbidden_layer(name) for name in sys.modules)
"""
    subprocess.run([sys.executable, "-I", "-c", script, str(SRC)], check=True)
