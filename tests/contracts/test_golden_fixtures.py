import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

from jimu import contracts
from jimu.contracts import wp_a5_comparison
from jimu.contracts._golden import verify_projection_inputs
from jimu.contracts.verify_schemas import export_schemas, verify_fixtures

CONTRACTS = Path(__file__).resolve().parents[2] / "docs/contracts"


def test_all_public_models_export_and_all_seventeen_pairs_verify() -> None:
    schemas = export_schemas()
    for name in contracts.__all__:
        model = getattr(contracts, name)
        if isinstance(model, type) and issubclass(model, BaseModel):
            assert schemas[f"{model.__module__}.{name}"] == model.model_json_schema()
    assert verify_fixtures(CONTRACTS) == 17


def test_policy_projection_inputs_match_the_values_in_section_nine() -> None:
    path = CONTRACTS / "fixtures/wp_a2"
    for case in ("02", "03"):
        verify_projection_inputs(case, (path / f"case_{case}.input.json").read_bytes())


@pytest.mark.parametrize(
    ("suite", "filename", "key", "wrong"),
    [
        ("wp_a1", "case_03.expected.json", "rule_judgment", "UNCERTAIN"),
        ("wp_a2", "case_01.expected.json", "active_ranking_count", 3),
        ("wp_a2", "case_02.expected.json", "top_verdict", "VIOLATION"),
        ("wp_a345", "case_04.expected.json", "comparison_status", "AGREE_TOP1"),
    ],
)
def test_verifier_fails_on_golden_drift(
    tmp_path: Path, suite: str, filename: str, key: str, wrong: object
) -> None:
    copy = tmp_path / "contracts"
    shutil.copytree(CONTRACTS, copy)
    path = copy / "fixtures" / suite / filename
    data = json.loads(path.read_bytes())
    data[key] = wrong
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="Case"):
        verify_fixtures(copy)


def test_manifest_detects_missing_implementation_and_reexport(monkeypatch) -> None:
    name = "ComparatorInput"
    monkeypatch.delattr(wp_a5_comparison, name)
    monkeypatch.delattr(contracts, name)
    monkeypatch.setattr(
        contracts, "__all__", [n for n in contracts.__all__ if n != name]
    )
    with pytest.raises(
        ValueError, match=r"missing required M1.2 schemas: .*ComparatorInput"
    ):
        export_schemas()


def test_manifest_requires_the_public_reexport(monkeypatch) -> None:
    monkeypatch.setattr(
        contracts, "__all__", [n for n in contracts.__all__ if n != "RuleJudgment"]
    )
    with pytest.raises(ValueError, match=r"missing public M1.2 export: .*RuleJudgment"):
        export_schemas()


@pytest.mark.parametrize(
    ("case", "field"),
    [
        ("02", "score"),
        ("02", "non_violation_score"),
        ("02", "margin"),
        ("02", "empty_ranking_non_violation_threshold"),
        ("03", "score"),
    ],
)
def test_schema_cli_rejects_projection_input_drift(
    tmp_path: Path, case: str, field: str
) -> None:
    copied = tmp_path / "contracts"
    shutil.copytree(CONTRACTS, copied)
    path = copied / "fixtures/wp_a2" / f"case_{case}.input.json"
    data = json.loads(path.read_bytes())
    if field == "score":
        rows = data["active_ranking"] if case == "02" else data
        rows[0]["score"] -= 0.01
    else:
        data[field] -= 0.01
    path.write_text(json.dumps(data), encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "jimu.contracts.verify_schemas",
            "--contracts-dir",
            str(copied),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert result.returncode != 0
    assert f"WP-A2 Case {case}" in result.stderr
