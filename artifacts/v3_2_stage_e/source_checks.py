"""Replay source-specific negative cases on a copy of the browser evidence state."""

import gzip
import json
import os
import shutil
import subprocess
import sys
import time
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from jimu.api.scenes import SceneEngineering
from jimu.contracts.canonical import digest

work = Path(sys.argv[1]).resolve()
dest = work / "browser"
config_name = "engineering.json"
http = json.loads(gzip.decompress((dest / "http.json.gz").read_bytes()))
install = next(
    row["request"]
    for row in http
    if row["path"] == "operations/bind"
    and row["status"] == 200
    and row["response"]["policy_status"] == "registered"
)
port = int(os.environ.get("JIMU_STAGE_E_SOURCE_PORT", "24904"))
base = f"http://127.0.0.1:{port}/api/v1/"
records = []
local_http = build_opener(ProxyHandler({}))


def query(path, body=None, status=200):
    wire = json.dumps(body).encode() if body is not None else None
    req = Request(base + path, wire, {"Content-Type": "application/json"})
    try:
        response = local_http.open(req, timeout=30)
    except HTTPError as exc:
        response = exc
    with response:
        result = json.load(response)
        assert response.code == status, result
        records.append(
            {
                "path": path,
                "request": body,
                "status": response.code,
                "response": result,
            }
        )
    return result


def exact(row):
    return {
        "asset_id": row.get("subject_id", row.get("question_id")),
        "version": row["version"],
        "content_hash": row["content_hash"],
    }


with TemporaryDirectory(prefix="jimu-e-sources-") as copied:
    state = Path(copied) / "state"
    shutil.copytree(work / "state", state)
    env = os.environ | {
        "JIMU_ASSET_DB": str(state / "assets.sqlite"),
        "JIMU_DEPLOYMENT_DB": str(state / "deployment.sqlite"),
        "JIMU_POLICY_DB": str(state / "policy.sqlite"),
        "JIMU_OPERATIONS_DB": str(state / "points.sqlite"),
        "JIMU_EXECUTION_ARCHIVE": str(state / "archive"),
        "JIMU_EXECUTION_INDEX": str(state / "index.json"),
        "JIMU_SCENE_ENGINEERING": str(state / config_name),
        "JIMU_REGISTRY_FACTORY": "",
    }
    with (dest / "fastapi-source-checks.log").open("w") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "jimu_host.workbench_app:factory",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        try:
            for _ in range(90):
                try:
                    catalog = query("capabilities")
                    break
                except URLError:
                    time.sleep(0.1)
            else:
                raise RuntimeError("FastAPI source replay failed to start")
            before_hashes = [
                sha256((state / name).read_bytes()).hexdigest()
                for name in (
                    "assets.sqlite",
                    "deployment.sqlite",
                    "policy.sqlite",
                    "points.sqlite",
                )
            ]
            assert (
                query("operations/bind", install, 503)["detail"]
                == "installed_registry_unavailable"
            )
            versions = [row for row in catalog if row.get("subject_id") == "person"]
            baseline = next(row for row in versions if row["version"] == "1")
            target = next(row for row in versions if row["version"] == "stage-e-a")
            comparison = {
                "asset_type": "subject",
                "before": exact(baseline),
                "after": exact(target),
            }
            missing = query("inspection/impact", comparison)["subject_diff"]
            assert missing["before"]["source"] == "missing"
            assert missing["after"]["source"] == "declaration"
            assert missing["terms"] is None
            path = state / config_name
            engineering = json.loads(path.read_bytes())
            (profile,) = engineering["graph_settings"]["grounding_profiles"]
            assert profile["subject_ref"] == exact(baseline)
            profile["profile"]["terms"] = ["person", "pedestrian"]
            profile["profile"]["subject_ref"] = exact(baseline)
            path.write_text(json.dumps(engineering))
            profile_digest = digest(
                SceneEngineering.model_validate(
                    engineering
                ).graph_settings.grounding_profiles[0]
            )
            forward = query("inspection/impact", comparison)["subject_diff"]
            assert (
                forward["before"]["source"],
                forward["before"]["profile_digest"],
            ) == ("historical_profile", profile_digest)
            assert forward["before"]["terms"] == ["person", "pedestrian"]
            reverse = query(
                "inspection/impact",
                comparison
                | {
                    "before": comparison["after"],
                    "after": comparison["before"],
                },
            )["subject_diff"]
            assert reverse["after"]["profile_digest"] == profile_digest
            assert all(
                row["change"] in ("added", "removed") for row in reverse["terms"]
            )
            profile["profile"]["subject_ref"] = exact(target)
            path.write_text(json.dumps(engineering))
            invalid = query("inspection/impact", comparison)["subject_diff"]
            assert invalid["before"]["source"] == "unavailable"
            assert invalid["terms"] is None
            assert before_hashes == [
                sha256((state / name).read_bytes()).hexdigest()
                for name in (
                    "assets.sqlite",
                    "deployment.sqlite",
                    "policy.sqlite",
                    "points.sqlite",
                )
            ]

            question = next(
                row
                for row in catalog
                if row.get("question_id") == "person_mask_observation"
                and row["version"] == "1"
            )
            draft = query(
                "capabilities/change",
                {
                    "action": "derive",
                    "expected": question,
                    "version": "stage-e-removed",
                },
            )
            modified = query(
                "capabilities/change",
                {
                    "action": "save",
                    "expected": draft,
                    "fields": {
                        "output_fields": [
                            row
                            for row in question["output_fields"]
                            if row["field_key"] != "mask_absent"
                        ]
                    },
                },
            )
            diff = query(
                "inspection/impact",
                {
                    "asset_type": "question",
                    "before": exact(question),
                    "after": exact(modified),
                },
            )
            assert diff["diff"]["switch_blocked"]
            assert [
                (row["field_key"], row["change"], row["after"])
                for row in diff["fields"]
            ] == [("mask_absent", "removed", None)]
            (dest / "source-checks.json.gz").write_bytes(
                gzip.compress(
                    json.dumps(
                        {
                            "read_only_checks_before_explicit_question_edit": before_hashes,
                            "http": records,
                        },
                        ensure_ascii=False,
                    ).encode()
                )
            )
        finally:
            process.terminate()
            process.wait()
