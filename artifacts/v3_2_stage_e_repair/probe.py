"""Replay the three independent review failures on a fresh copy of Stage E state."""

import asyncio
import gzip
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from jimu.contracts import MatchedRuleSet, TriggerReply
from jimu.runtime.adapters import AdapterRegistry
from jimu_host.deployment_registry import DeploymentRegistry
from jimu_host.execution_tasks import ExecutionTasks
from tests.host.deployment_fixture import installed
from tests.host.test_object_matching import png
from tests.runtime.graph_host import Host


def fails_in_cli():
    if Path(sys.argv[0]).name == "deployment_cli.py":
        raise RuntimeError("controlled CLI-only registry factory refusal")
    return installed()


def clean_installer(bundle, _archive, _image):
    host = Host(bundle)
    host.override["n02"] = lambda req, _: TriggerReply(
        key=req.key, matched=MatchedRuleSet(matches=[])
    )
    return nullcontext(
        AdapterRegistry("controlled-bind-fixture", "1", host.registry.slots.values())
    )


def run(work: Path) -> None:
    root = Path.cwd()
    proof = work / "repair"
    proof.mkdir()
    state = proof / "state"
    shutil.copytree(work / "state", state)
    summary = json.loads((work / "browser/summary.json").read_bytes())["proofs"][
        "operations"
    ]
    config = {
        "ASSET_DB": "assets.sqlite",
        "OFFLINE_EVIDENCE": "rule-labels.json",
        "EVALUATION_DATASETS": "datasets.json",
        "SCENE_ENGINEERING": "engineering.json",
        "DEPLOYMENT_DB": "deployment.sqlite",
        "POLICY_DB": "policy.sqlite",
        "OPERATIONS_DB": "points.sqlite",
        "EXECUTION_INDEX": "index.json",
        "EXECUTION_ARCHIVE": "archive",
        "TEST_DISPATCH_LOG": "dispatch.log",
    }
    env = dict(os.environ, PYTHONPATH=f"{Path(__file__).parent}:{root}/src:{root}")
    env.update({f"JIMU_{k}": str(state / v) for k, v in config.items()})
    api_port = os.getenv("JIMU_REPAIR_API_PORT", "25905")
    web_port = os.getenv("JIMU_REPAIR_WEB_PORT", "25906")
    base = f"http://127.0.0.1:{api_port}"
    web = f"http://127.0.0.1:{web_port}"
    opener = build_opener(ProxyHandler({}))
    traffic = []
    outcomes = {}

    @contextmanager
    def service(name, args, url, cwd=root, **overrides):
        with (proof / f"{name}.log").open("w") as log:
            process = subprocess.Popen(
                args, env=env | overrides, cwd=cwd, stdout=log, stderr=log
            )
            try:
                for _ in range(110):
                    try:
                        opener.open(url, timeout=2).close()
                        break
                    except URLError:
                        if process.poll() is not None:
                            raise
                        time.sleep(0.1)
                else:
                    raise RuntimeError(f"service unavailable: {url}")
                yield
            finally:
                process.terminate()
                process.wait()

    def api(name, registry="tests.host.deployment_fixture:installed", **overrides):
        return service(
            name,
            [
                sys.executable,
                "-m",
                "uvicorn",
                "jimu_host.workbench_app:factory",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                api_port,
            ],
            base + "/openapi.json",
            JIMU_REGISTRY_FACTORY=registry,
            **overrides,
        )

    def query(path, body=None, method=None):
        request = Request(
            base + "/api/v1/" + path,
            None if body is None else json.dumps(body).encode(),
            {"Content-Type": "application/json"},
            method=method,
        )
        try:
            response = opener.open(request, timeout=45)
        except HTTPError as exc:
            response = exc
        with response:
            result = json.load(response)
            traffic.append(
                {
                    "path": path,
                    "method": request.get_method(),
                    "request": body,
                    "status": response.code,
                    "response": result,
                }
            )
            return response.code, result

    def hashes():
        return {
            name: hashlib.sha256((state / name).read_bytes()).hexdigest()
            if (state / name).exists()
            else None
            for name in (
                "assets.sqlite",
                "deployment.sqlite",
                "policy.sqlite",
                "points.sqlite",
                "fresh.sqlite",
            )
        }

    def unchanged(label, operation, status):
        before = hashes()
        actual, result = operation()
        after = hashes()
        assert (actual, before) == (status, after), (result, before, after)
        outcomes[label] = {"before": before, "after": after, "status": actual}
        return result

    def trigger(database, statement):
        with closing(sqlite3.connect(state / database)) as db, db:
            db.execute(statement)

    with api("fresh-cas", JIMU_OPERATIONS_DB=str(state / "fresh.sqlite")):
        point = dict(summary["point"])
        point.pop("revision")
        update = {"settings": point, "expected_revision": 1}
        assert query("operations")[0] == 200
        assert unchanged(
            "missing-file-conflict",
            lambda: query("operations/point", update, "PUT"),
            409,
        ) == {"detail": "point_settings_revision_conflict"}
        assert not (state / "fresh.sqlite").exists()
        assert query("operations")[1]["points"] == []
        first = update | {"expected_revision": 0}
        with ThreadPoolExecutor(2) as threads:
            results = list(
                threads.map(
                    lambda alert: query(
                        "operations/point",
                        first | {"settings": point | {"alert_level": alert}},
                        "PUT",
                    ),
                    ["low", "high"],
                )
            )
        assert sorted(code for code, _ in results) == [200, 409]
        winner = next(row for status, row in results if status == 200)
        assert winner["revision"] == 1
        assert query("operations")[1]["points"] == [winner]
        unchanged(
            "existing-file-conflict",
            lambda: query("operations/point", first, "PUT"),
            409,
        )
        outcomes["fresh-concurrent-cas"] = {
            "results": results,
            "winning_readback": winner,
        }

    with api("factory-refusal", "probe:fails_in_cli"):
        _, scenes = query("scenes")
        ref = next(
            row["ref"]
            for row in scenes
            if row["ref"]["asset_id"] == summary["signed"]["asset_id"]
            and row["ref"]["version"] == "2"
        )
        _, scene = query("scenes/read", {"ref": ref})
        (bundle,) = scene["bundles"]
        install = {
            "release_ref": ref,
            "bundle_digest": bundle["bundle_hash"],
            "unknown_policy": "manual_review",
            "approval": {
                "expected_bundle_digest": bundle["bundle_hash"],
                "policy_lock": bundle["policy_lock"],
            },
        }
        refusal = unchanged(
            "cli-only-factory-503", lambda: query("operations/bind", install), 503
        )
        assert refusal["detail"].startswith("registry_installation_failed:")

    with api("valid-boundary", "tests.host.deployment_fixture:wrong_renderer"):
        st, illegal = query("operations/bind", install)
        assert (
            st == 200
            and illegal["trace"]["binding"]["outcome"]["code"]
            == "ENGINEERING_LOCK_MISMATCH"
        )
        assert illegal["policy"] is None
        assert (
            unchanged(
                "valid-refusal-replay", lambda: query("operations/bind", install), 200
            )
            == illegal
        )

    with api("atomic-install"):
        new_install = install | {
            "approval": install["approval"]
            | {"expected_bundle_digest": "sha256:" + "a" * 64}
        }
        trigger(
            "deployment.sqlite",
            """
            CREATE TRIGGER reject_install_attempt BEFORE INSERT ON binding_attempts
            BEGIN SELECT RAISE(ABORT, 'controlled post-preflight attempt failure'); END
        """,
        )
        unchanged(
            "late-failure-rolls-back-both-stores",
            lambda: query("operations/bind", new_install),
            503,
        )
        trigger("deployment.sqlite", "DROP TRIGGER reject_install_attempt")
        trigger(
            "policy.sqlite",
            """
            CREATE TRIGGER reject_disposition BEFORE INSERT ON dispositions
            BEGIN SELECT RAISE(ABORT, 'controlled post-bind policy failure'); END
        """,
        )
        status, partial = query("operations/bind", install)
        assert status == 200 and partial["policy_status"] == "registration_failed"
        assert partial["launch_status"] == "recorded"
        trigger("policy.sqlite", "DROP TRIGGER reject_disposition")
        identity = partial["trace"]["binding"]
        status, installed_policy = query(
            "operations/policy",
            {
                "attempt_digest": identity["attempt_digest"],
                "deployment_digest": identity["outcome"]["deployment_digest"],
                "unknown_policy": install["unknown_policy"],
            },
            "PUT",
        )
        assert status == 200 and installed_policy["trace"] == partial["trace"]
        before = hashes()
        with ThreadPoolExecutor(2) as threads:
            repeated = list(
                threads.map(lambda _: query("operations/bind", install), range(2))
            )
        assert repeated == [(200, installed_policy)] * 2 and hashes() == before
        outcomes["bound-and-recovered"] = installed_policy

        source = summary["point"]
        execution_id = "stage-e-repair-managed-clean"
        result = asyncio.run(
            ExecutionTasks(state / "archive").run(
                DeploymentRegistry(state / "deployment.sqlite"),
                clean_installer,
                deployment_digest=source["deployment_digest"],
                execution_id=execution_id,
                image=png(),
                image_ref="controlled:stage-e-repair",
            )
        )
        assert result.execution_outcome == "clean_frame"
        assert result.archive.source_snapshot_ref.model_dump() == summary["signed"]
        assert result.archive.bundle_digest == summary["bundle"]
        now = datetime.now(UTC)
        index = json.loads((state / "index.json").read_bytes())
        index["coverage"] = [
            row
            | {
                "start": (now - timedelta(days=8)).isoformat(),
                "end": (now + timedelta(days=1)).isoformat(),
            }
            for row in index["coverage"]
        ]
        index["events"] = [
            row | {"occurred_at": (now - timedelta(hours=1)).isoformat()}
            for row in index["events"]
        ]
        index["events"].append(
            {k: source[k] for k in ("deployment_digest", "project", "point")}
            | {
                "execution_id": execution_id,
                "occurred_at": (now - timedelta(hours=1)).isoformat(),
            }
        )
        (state / "index.json").write_text(json.dumps(index))
        outcomes["linked-archive"] = result.model_dump(mode="json")
        status, feedback = query(
            "operations/feedback", {"deployment_digest": source["deployment_digest"]}
        )
        assert status == 200 and feedback["totals"]["verified_executions"] == 1
        outcomes["linked-feedback"] = feedback
        (proof / "inputs.json").write_text(json.dumps(summary, ensure_ascii=False))
        with service(
            "repair-vite",
            [
                "node",
                "node_modules/vite/bin/vite.js",
                "--config",
                "../artifacts/v3_2_stage_e/vite.config.mjs",
            ],
            web,
            root / "frontend",
            JIMU_STAGE_E_WEB_PORT=web_port,
            JIMU_STAGE_E_API=base,
        ):
            subprocess.run(
                ["node", str(Path(__file__).with_name("repair.mjs")), str(proof), web],
                env=env,
                check=True,
            )
    (proof / "storage.json").write_text(
        json.dumps(outcomes, indent=2, ensure_ascii=False)
    )
    (proof / "http.json.gz").write_bytes(
        gzip.compress(json.dumps(traffic, ensure_ascii=False).encode())
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]).resolve())
