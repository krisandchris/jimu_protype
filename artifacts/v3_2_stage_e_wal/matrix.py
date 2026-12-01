"""Exercise the four binding journal combinations with retained and fresh stores."""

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
from contextlib import closing, contextmanager
from itertools import product
from pathlib import Path
from threading import Barrier
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from tests.host.deployment_fixture import installed


def factory_error():
    if Path(sys.argv[0]).name == "deployment_cli.py":
        raise RuntimeError("isolated factory failure before ledger write")
    return installed()


def main():
    source, work = (Path(arg).resolve() for arg in sys.argv[1:3])
    dataset = sys.argv[3]
    assert dataset in {"retained", "fresh", "fresh-first"}
    work.mkdir()
    root = Path.cwd()
    port = os.getenv("JIMU_WAL_MATRIX_PORT", "26010")
    base = f"http://127.0.0.1:{port}"
    client = build_opener(ProxyHandler({}))
    traffic, scenarios = [], {}
    databases = ("assets.sqlite", "deployment.sqlite", "policy.sqlite", "points.sqlite")
    mapping = {
        "ASSET_DB": "assets.sqlite",
        "OFFLINE_EVIDENCE": "rule-labels.json",
        "EVALUATION_DATASETS": "datasets.json",
        "SCENE_ENGINEERING": "engineering.json",
        "DEPLOYMENT_DB": "deployment.sqlite",
        "POLICY_DB": "policy.sqlite",
        "OPERATIONS_DB": "points.sqlite",
        "TEST_DISPATCH_LOG": "dispatch.log",
    }

    def apply(path, sql):
        with closing(sqlite3.connect(path)) as db, db:
            return db.execute(sql).fetchall()

    def snapshot(state):
        result = {}
        for name in databases:
            path = state / name
            if not path.exists():
                result[name] = None
                continue
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                names = db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
                tables = {
                    name: sorted(
                        hashlib.sha256(repr(row).encode()).hexdigest()
                        for row in db.execute(f'SELECT * FROM "{name}"')
                    )
                    for (name,) in names
                }
                result[name] = {
                    "journal": db.execute("PRAGMA journal_mode").fetchone()[0],
                    "tables": tables,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                }
        return result

    @contextmanager
    def server(state, band, registry="tests.host.deployment_fixture:installed"):
        env = os.environ | {
            "PYTHONPATH": f"{Path(__file__).parent}:{root}/src:{root}",
            "JIMU_REGISTRY_FACTORY": registry,
        }
        env.update(
            {f"JIMU_{name}": str(state / path) for name, path in mapping.items()}
        )
        current = state / (band + ".log")
        with current.open("w") as log:
            child = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "jimu_host.workbench_app:factory",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    port,
                ],
                cwd=root,
                env=env,
                stdout=log,
                stderr=log,
            )
            try:
                for _ in range(100):
                    try:
                        client.open(base + "/openapi.json", timeout=3).close()
                        break
                    except URLError:
                        if child.poll() is not None:
                            raise
                        time.sleep(0.1)
                else:
                    raise RuntimeError("matrix service unavailable")
                yield env
            finally:
                child.terminate()
                child.wait()

    def query(case, path, payload=None, method=None, status=200):
        req = Request(
            base + "/api/v1/" + path,
            json.dumps(payload).encode() if payload is not None else None,
            {"Content-Type": "application/json"},
            method=method,
        )
        try:
            response = client.open(req, timeout=55)
        except HTTPError as exc:
            response = exc
        with response:
            body = json.load(response)
            traffic.append(
                {
                    "combination": label,
                    "case": case,
                    "path": path,
                    "method": req.get_method(),
                    "request": payload,
                    "status": response.code,
                    "response": body,
                }
            )
            assert response.code == status, (case, response.code, body)
            return body

    def immutable(case, action):
        before = snapshot(state)
        response = action()
        after = snapshot(state)
        assert before == after, (label, case, before, after)
        facts[case] = {"before": before, "after": after}
        return response

    def bind(case, body, status=200):
        return query(case, "operations/bind", body, status=status)

    def cli(env, name, digest):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "jimu_host.deployment_cli",
                "--db",
                str(state / "deployment.sqlite"),
                name,
                digest,
            ],
            env=env,
            capture_output=True,
            check=True,
        )
        return json.loads(result.stdout)

    for host_mode, policy_mode in product(("delete", "wal"), repeat=2):
        label = host_mode + "-" + policy_mode
        facts = scenarios[label] = {}
        state = work / label
        shutil.copytree(source, state)
        host = state / "deployment.sqlite"
        policies = state / "policy.sqlite"
        if dataset != "retained":
            for name in ("deployment.sqlite", "policy.sqlite", "points.sqlite"):
                (state / name).unlink(missing_ok=True)
        for path, mode in ((host, host_mode), (policies, policy_mode)):
            assert apply(path, "PRAGMA journal_mode=" + mode) == [(mode,)]
        facts["initial"] = snapshot(state)
        with server(state, "factory-failure", "matrix:factory_error"):
            scenes = query("scenes", "scenes")
            ref = next(
                x["ref"]
                for x in scenes
                if x["ref"]["asset_id"] == "stage-e-managed"
                and x["ref"]["version"] == "2"
            )
            scene = query("scene", "scenes/read", {"ref": ref})
            (bundle,) = scene["bundles"]
            body = {
                "release_ref": ref,
                "bundle_digest": bundle["bundle_hash"],
                "unknown_policy": "manual_review",
                "approval": {
                    "expected_bundle_digest": bundle["bundle_hash"],
                    "policy_lock": bundle["policy_lock"],
                },
            }
            error = immutable(
                "factory-failure", lambda: bind("factory-failure", body, 503)
            )
            assert error["detail"].startswith("registry_installation_failed:")

        if dataset == "fresh-first":
            with server(state, "compatible-first") as env:
                first = bind("compatible-first", body)
                assert first["policy_status"] == "registered"
                assert (
                    first["launch_evaluation"]["evaluation_reports"]
                    == scene["evaluation_lock"]["selections"]
                )
                attempt = first["trace"]["binding"]["attempt_digest"]
                assert cli(env, "get-attempt", attempt) == first["trace"]
                assert (
                    immutable(
                        "compatible-first-replay",
                        lambda: bind("compatible-first-replay", body),
                    )
                    == first
                )
                final = facts["final"] = snapshot(state)
                assert final["deployment.sqlite"]["journal"] == host_mode
                assert final["policy.sqlite"]["journal"] == policy_mode
                assert all(
                    len(rows) == 1
                    for rows in final["deployment.sqlite"]["tables"].values()
                )
                facts["independent-host-readback"] = first
            with server(state, "compatible-restart"):
                assert query("compatible-restart", "operations")["attempts"] == [first]
            continue

        with server(
            state,
            "engineering-rejection",
            "tests.host.deployment_fixture:wrong_renderer",
        ) as env:
            rejected = bind("engineering-refusal", body)
            rejection = rejected["trace"]["binding"]
            assert (
                rejected["policy"] is None
                and rejection["outcome"]["code"] == "ENGINEERING_LOCK_MISMATCH"
            )
            assert (
                immutable("refusal-replay", lambda: bind("refusal-replay", body))
                == rejected
            )
            assert (
                cli(env, "get-attempt", rejection["attempt_digest"])
                == rejected["trace"]
            )
            facts["after-refusal"] = snapshot(state)

        with server(state, "atomic-and-partial"):
            if dataset == "retained":
                prior = next(
                    row
                    for row in query("old-directory", "operations")["attempts"]
                    if row["trace"]["build"]["release_ref"]["asset_id"]
                    == "stage-e-managed"
                    and row["trace"]["build"]["release_ref"]["version"] == "1"
                    and row["policy"]
                )
                assert prior["launch_evaluation"]["evaluation_reports"]
                old = {
                    "release_ref": prior["trace"]["build"]["release_ref"],
                    "bundle_digest": prior["trace"]["build"]["bundle_digest"],
                    "approval": prior["trace"]["binding"]["approval"],
                    "unknown_policy": prior["policy"]["unknown_policy"],
                }
                assert (
                    immutable(
                        "old-install-replay", lambda: bind("old-install-replay", old)
                    )
                    == prior
                )
                facts["historical-receipt"] = prior
            invalid = body | {
                "approval": body["approval"]
                | {"expected_bundle_digest": "sha256:" + "a" * 64}
            }
            apply(
                host,
                "CREATE TRIGGER reject_launch BEFORE INSERT ON workbench_launch_evaluations "
                "BEGIN SELECT RAISE(ABORT,'launch fault'); END",
            )
            immutable("launch-failure", lambda: bind("launch-failure", invalid, 503))
            apply(host, "DROP TRIGGER reject_launch")
            apply(
                host,
                "CREATE TRIGGER ignore_attempt BEFORE INSERT ON binding_attempts "
                "BEGIN SELECT RAISE(IGNORE); END",
            )
            immutable(
                "attempt-not-persisted",
                lambda: bind("attempt-not-persisted", invalid, 503),
            )
            apply(host, "DROP TRIGGER ignore_attempt")
            apply(
                host,
                "CREATE TRIGGER reject_bad_attempt BEFORE INSERT ON binding_attempts "
                "WHEN NEW.deployment_digest IS NULL BEGIN SELECT RAISE(ABORT,'attempt fault'); END",
            )
            apply(
                policies,
                "CREATE TABLE IF NOT EXISTS dispositions (id TEXT PRIMARY KEY, receipt TEXT NOT NULL, bundle TEXT NOT NULL)",
            )
            apply(
                policies,
                "CREATE TRIGGER reject_policy BEFORE INSERT ON dispositions "
                "BEGIN SELECT RAISE(ABORT,'policy fault'); END",
            )
            before = snapshot(state)
            barrier = Barrier(2)

            def attempt(fail):
                barrier.wait()
                return bind(
                    "race-fault" if fail else "race-success",
                    invalid if fail else body,
                    503 if fail else 200,
                )

            with ThreadPoolExecutor(2) as threads:
                _, partial = threads.map(attempt, (True, False))
            after = snapshot(state)
            assert (
                partial["policy_status"] == "registration_failed"
                and partial["launch_status"] == "recorded"
            )
            traces = before["deployment.sqlite"]["tables"]
            actual = after["deployment.sqlite"]["tables"]
            assert set(traces) == set(actual)
            assert all(
                set(actual[key]) == set(traces[key])
                for key in traces
                if key != "binding_attempts"
            )
            assert (
                len(set(actual["binding_attempts"]) - set(traces["binding_attempts"]))
                == 1
            )
            assert set(traces["binding_attempts"]) <= set(actual["binding_attempts"])
            assert all(
                before[name] == after[name]
                for name in databases
                if name != "deployment.sqlite"
            )
            facts["race"] = {"before": before, "after": after, "partial": partial}
            apply(host, "DROP TRIGGER reject_bad_attempt")
            apply(policies, "DROP TRIGGER reject_policy")

        with server(state, "restart-and-recover") as env:
            trace = partial["trace"]
            attempt = trace["binding"]
            assert cli(env, "get-attempt", attempt["attempt_digest"]) == trace
            checked = cli(env, "check-admission", trace["build"]["build_digest"])
            assert (
                checked["release"]["lock"]["selections"]
                == scene["evaluation_lock"]["selections"]
            )
            recovery = {
                "attempt_digest": attempt["attempt_digest"],
                "deployment_digest": attempt["outcome"]["deployment_digest"],
                "unknown_policy": body["unknown_policy"],
            }
            receipt = query("recover", "operations/policy", recovery, "PUT")
            assert (
                receipt["policy_status"] == "registered" and receipt["trace"] == trace
            )
            assert (
                receipt["launch_evaluation"]["evaluation_reports"]
                == checked["release"]["lock"]["selections"]
            )
            assert (
                immutable("successful-replay", lambda: bind("successful-replay", body))
                == receipt
            )
            assert (
                immutable(
                    "recovery-replay",
                    lambda: query(
                        "recovery-replay", "operations/policy", recovery, "PUT"
                    ),
                )
                == receipt
            )
            facts["independent-host-readback"] = {
                "trace": trace,
                "admission": checked,
                "policy": receipt["policy"],
            }
            facts["final"] = snapshot(state)
            assert facts["final"]["deployment.sqlite"]["journal"] == host_mode
            assert facts["final"]["policy.sqlite"]["journal"] == policy_mode
    (work / "storage.json").write_text(
        json.dumps(scenarios, ensure_ascii=False, indent=2) + "\n"
    )
    (work / "http.json.gz").write_bytes(
        gzip.compress(json.dumps(traffic, ensure_ascii=False).encode())
    )
    print(dataset, "four combinations passed")


if __name__ == "__main__":
    main()
