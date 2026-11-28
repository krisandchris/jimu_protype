"""Failure dispositions cannot pass the acceptance command as empty matches."""

import json
import os
import subprocess
import sys

import pytest

from examples.three_state.verify import scored


@pytest.mark.parametrize(
    "result",
    [
        dict(
            status="failed",
            failure_code="n06_failed",
            execution_outcome="object_rule_matching",
            objects=[],
        ),
        dict(
            status="succeeded",
            failure_code=None,
            execution_outcome="clean_frame",
            objects=[],
        ),
    ],
)
def test_successful_scoring_requires_its_formal_disposition(result):
    with pytest.raises(ValueError, match="expected successful scoring"):
        scored(result, {})


def test_missing_locked_input_is_reported_by_public_command(tmp_path):
    native = tmp_path / "locked"
    for name in ("mask", "parking"):
        inputs = native / name
        inputs.mkdir(parents=True)
        # Controlled declarations and engineering locks use the same file layout.
        # Empty installation paths prevent starting a live model during the probe.
        settings = inputs / "install.json"
        settings.write_text(json.dumps(dict(scene=name, output=str(inputs), paths={})))
        subprocess.run(
            [sys.executable, "-m", "tests.host.three_state_fixture"],
            env=os.environ | {"JIMU_THREE_STATE_INSTALL": str(settings)},
            check=True,
            timeout=30,
        )
    missing = native / "mask" / "engineering.json"
    missing.unlink()
    output = tmp_path / "result"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "examples.three_state.verify",
            "--output",
            str(output),
            "--native-inputs",
            str(native),
        ],
        capture_output=True,
        timeout=180,
    )

    assert result.returncode == 1, result.stderr.decode()
    assert not result.stderr
    assert result.stdout.decode().strip() == str(output / "report.json")
    report = json.loads((output / "report.json").read_bytes())
    assert report["version"] == 1
    assert report["passed"] is False
    cases = report["cases"]
    failed = cases["mask-live-registration"]
    assert failed["passed"] is False
    assert failed["scene"] == "mask"
    assert failed["step"] == "initialize_scene"
    assert failed["error_path"] == str(missing)
    assert "FileNotFoundError" in failed["error"]
    assert failed["commands"] == []
    assert "mask-live-subject" not in cases
    assert not (output / "mask-live" / "archive").exists()
    parking = cases["parking-live-registration"]
    assert parking["step"] == "register" and parking["commands"]
    assert not (output / "parking-live" / "archive").exists()
    assert all(
        case["passed"] for case in cases.values() if case["classification"] != "live"
    )
    assert cases["mask-subject"]["passed"] and cases["parking-history"]["passed"]
