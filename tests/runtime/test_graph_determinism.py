import json
import os
import subprocess
import sys


def test_b11_x08_independent_seed_permutation_and_telemetry_replay():
    outputs = [
        subprocess.run(
            [sys.executable, "-m", "tests.runtime.graph_replay", *args],
            env=os.environ | {"PYTHONHASHSEED": seed},
            capture_output=True,
            check=True,
            timeout=90,
        ).stdout
        for seed, args in [("7", []), ("53", ["--reverse"])]
    ]
    assert outputs[0] == outputs[1]
    archive = json.loads(outputs[0])
    assert len(archive["artifacts"]) == 2 and len(archive["diagnostics"]) == 4
    assert (
        json.loads(archive["failure"])["observed_n06"]["subcode"]
        == "n06_json_parse_failed"
    )
    assert json.loads(archive["success"])["rule_evaluation_count"] == 4
