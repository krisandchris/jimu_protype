"""Verify the captured HTTP, SQLite originals, process trace, and viewport sizes."""

import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PRODUCT = "1a4d02954b1049510b5d98d14ecc54c3168ade34"


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> None:
    normal = read(ROOT / "normal/run.json")
    edges = read(ROOT / "readonly/run.json")
    assert normal["sha"] == edges["sha"] == PRODUCT
    assert normal["states"] == edges["results"] == {"1440": "passed", "1280": "passed"}
    for width, height in [(1440, 900), (1280, 800)]:
        viewport = f"{width}x{height}"
        path = ROOT / "readonly" / viewport
        evidence = read(path / "evidence.json")
        assert evidence["service"]["uid"] == evidence["policyOwner"] != 0
        assert evidence["readonlyMode"] == 0o444 and evidence["restoredMode"] == 0o644
        assert evidence["preflight"]["status"] == 503
        assert evidence["preflight"]["body"] == {
            "detail": "policy_store_preflight_failed"
        }
        assert evidence["before"] == evidence["afterReadonly"]
        assert evidence["beforeCalls"] == evidence["afterReadonlyCalls"]
        for store in ["deployment", "operations", "policy"]:
            original = path / "sqlite/before-readonly" / f"{store}.sqlite"
            rejected = path / "sqlite/after-readonly-rejection" / f"{store}.sqlite"
            assert original.read_bytes() == rejected.read_bytes()
        assert evidence["writable"]["body"]["policy_status"] == "registered"
        assert evidence["partial"]["body"]["policy_status"] == "registration_failed"
        trace = read(path / "host-attempt-readback.json")
        assert evidence["partial"]["body"]["trace"] == trace
        assert evidence["recovered"]["body"]["trace"] == trace
        assert evidence["retry"]["body"] == evidence["recovered"]["body"]
        assert evidence["partialCalls"] == evidence["finalCalls"]
        assert evidence["before"]["points"] == evidence["final"]["points"]
        assert evidence["final"]["userVersion"] == [[23]]
        processes = (path / "host-execve.log").read_text()
        for job in ["build", "bind"]:
            count = sum(
                f', "{job}",' in line
                for line in processes.splitlines()
                if '"jimu_host.deployment_cli"' in line
            )
            assert count == evidence["finalCalls"][job] == 2
        errors = read(ROOT / "normal" / viewport / "normal-errors.json")
        assert errors == {"console": [], "page": []}
        edge_errors = read(path / "errors.json")
        assert not edge_errors["pageErrors"]
        assert len(edge_errors["consoleErrors"]) == 1
        assert re.search(r"\b503\b", edge_errors["consoleErrors"][0])
        screenshots = sorted(path.glob("R2-*.png"))
        assert len(screenshots) == 5
        for screenshot in screenshots:
            with screenshot.open("rb") as stream:
                assert struct.unpack(">II", stream.read(24)[16:24]) == (width, height)
        uid = evidence["service"]["uid"]
        print(
            f"{viewport}: UID {uid}, read-only Δbuild=0/Δbind=0, "
            "three byte-identical SQLite files, five screenshots, same recovery receipt"
        )


if __name__ == "__main__":
    main()
