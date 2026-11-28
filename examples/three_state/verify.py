"""Run the three-state backend acceptance suite through independent CLI processes."""

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from examples.three_state.native import EXAMPLES, scene
from jimu_host.physical import byte_digest

LIBRARY = "jimu.control_plane.cli"
LEDGER = "jimu_host.deployment_cli"
EXECUTION = "jimu_host.execution_cli"
CONTROL = "tests.host.three_state_fixture"
NATIVE = "examples.three_state.native"
STAGES = ["n01", "n02", "n03", "n04", "n06"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


class Run:
    def __init__(self, root):
        self.root = root
        self.commands = []
        self.cases = {}
        self.env = {}

    def write(self, path, data):
        target = self.root / path
        target.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        return target

    def call(self, module, *args, code=0, fault=""):
        record = dict(
            argv=[sys.executable, "-m", module, *map(str, args)],
            env=self.env | {"JIMU_EXECUTION_TEST_FAULT": fault},
            expected_exit=code,
        )
        prefix = self.root / "commands" / f"{len(self.commands) + 1:03}"
        record.update(
            stdout=str(prefix.with_suffix(".stdout")),
            stderr=str(prefix.with_suffix(".stderr")),
        )
        self.commands.append(record)
        with open(record["stdout"], "wb") as out, open(record["stderr"], "wb") as err:
            try:
                proc = subprocess.run(
                    record["argv"],
                    stdout=out,
                    stderr=err,
                    env=os.environ | record["env"],
                    timeout=480,
                    check=False,
                )
                record["exit"] = proc.returncode
            except subprocess.TimeoutExpired:
                record["exit"] = "timeout"
        self.write(prefix.with_suffix(".json"), record)
        require(record["exit"] == code, f"unexpected exit; see {prefix}.json")
        return Path(record["stdout" if code == 0 else "stderr"]).read_bytes()

    def case(self, name, classification, expected, action, **details):
        row = dict(classification=classification, expected=expected, **details)
        self.cases[name] = row
        first = len(self.commands) + 1
        try:
            row["observed"] = action()
            row["passed"] = True
        except (
            ValueError,
            KeyError,
            TypeError,
            OSError,
            AssertionError,
            StopIteration,
        ) as exc:
            row.update(passed=False, error=repr(exc))
            if isinstance(exc, OSError) and exc.filename is not None:
                row["error_path"] = os.fsdecode(exc.filename)
        row["commands"] = list(range(first, len(self.commands) + 1))
        return row.get("observed")

    def wire(self, archive, execution, ref):
        data = self.call(
            EXECUTION, "--archive", archive, "wire", "--execution-id", execution, ref
        )
        require(byte_digest(data) == ref, "wire digest mismatch")
        return dict(digest=ref, bytes=len(data), path=self.commands[-1]["stdout"])

    def evidence(self, archive, execution, view):
        result = view["result"]
        graph = result.get("archive") or {}
        plan = graph.get("plan")
        n06 = graph.get("n06") or {}
        exchanges = []
        n02_dispatch = None
        for row in view["physical"]:
            packets = {
                key: self.wire(archive, execution, row[key])
                for key in (
                    "request_digest",
                    "response_digest",
                    "interpretation_digest",
                )
                if row.get(key)
            }
            exchanges.append(dict(metadata=row, packets=packets))
            if row["key"]["stage"] == "n02":
                request = json.loads(
                    Path(packets["request_digest"]["path"]).read_bytes()
                )
                n02_dispatch = (
                    "rule_probability" if "questions" in request else "subject"
                )
        return dict(
            admission=view["admission"],
            state=view["state"],
            status=result.get("status"),
            outcome=result.get("execution_outcome"),
            failure_code=result.get("failure_code"),
            failure_reason=result.get("failure_reason"),
            dispatches=view["calls"],
            n02_dispatch=n02_dispatch,
            n02=graph.get("matched"),
            target_count=result.get("target_count"),
            pairs=plan["base"]["active_evaluations"] if plan else [],
            receipts=view["receipts"],
            ast=view["ast"],
            n04=graph.get("n04"),
            n05=graph.get("n05"),
            n06_policy=n06["task"]["ranking_policy"] if n06.get("task") else None,
            n06_objects=result.get("objects"),
            n06_wire=self.wire(archive, execution, n06["raw_response_ref"])
            if n06.get("raw_response_ref")
            else None,
            exchanges=exchanges,
        )


class SceneRun:
    def __init__(self, runner, name, factory, native_inputs):
        self.run = runner
        self.name = name
        self.factory = factory
        self.root = runner.root / (name if factory == CONTROL else name + "-live")
        self.root.mkdir()
        self.archive = self.root / "archive"
        self.library = ["--db", self.root / "library.sqlite"]
        self.ledger = ["--db", self.root / "ledger.sqlite"]
        self.counts = self.root / "counted-calls"
        self.image = (
            EXAMPLES
            / f"m3_2_{name}"
            / "images"
            / ("frame-a.png" if name == "mask" else "parking.png")
        )
        self.image_ref = scene(name)[4][byte_digest(self.image.read_bytes())]
        settings = dict(scene=name, output=str(self.root))
        if native_inputs:
            source = native_inputs / name
            settings["paths"] = json.loads((source / "install.json").read_bytes())[
                "paths"
            ]
            settings["paths"]["output"] = str(self.root)
            for filename in ("assets", "release", "engineering", "approval"):
                shutil.copyfile(
                    source / f"{filename}.json", self.root / f"{filename}.json"
                )
        install = runner.write(self.root / "install.json", settings)
        runner.env = dict(
            JIMU_THREE_STATE_INSTALL=str(install),
            JIMU_EXECUTION_TEST_COUNTS=str(self.counts),
        )

    def lib(self, *args, **options):
        return self.run.call(LIBRARY, *self.library, *args, **options)

    def deploy(self, *args):
        return self.run.call(LEDGER, *self.ledger, *args)

    def register(self):
        if self.factory == CONTROL:
            self.run.call(CONTROL, fault="prepare")
        self.lib("import", self.root / "assets.json")
        release = json.loads(self.lib("publish", self.root / "release.json"))
        self.release_ref = self.run.write(self.root / "release-ref.json", release)
        self.published = self.lib("export", self.release_ref)
        sealed = json.loads(self.published)["release"]
        require(
            sealed["content_hash"] == release["content_hash"],
            "export does not match the published release lock",
        )
        build = json.loads(
            self.deploy(
                "build",
                "--library",
                self.library[1],
                self.release_ref,
                self.root / "engineering.json",
            )
        )
        self.build = build["build_digest"]
        bundle = self.deploy("export-bundle", self.build)
        require(
            byte_digest(bundle) == build["bundle_bytes_digest"], "bundle bytes mismatch"
        )
        (self.root / "bundle.json").write_bytes(bundle)
        binding = json.loads(
            self.deploy(
                "bind",
                self.build,
                self.root / "approval.json",
                "--registry",
                self.factory + ":registry",
            )
        )
        self.deployment = binding["outcome"]["deployment_digest"]
        require(
            build["release_ref"] == release,
            "build does not lock the published revision",
        )
        compiled = json.loads(bundle)
        return dict(
            release=release,
            build=build,
            binding=binding,
            category_catalog_digest=compiled["category_catalog"]["catalog_digest"],
        )

    def command(self, verb, execution, *args, **options):
        return self.run.call(
            EXECUTION,
            "--archive",
            self.archive,
            verb,
            "--execution-id",
            execution,
            *args,
            **options,
        )

    def submit(self, execution, mode, *, fault="", code=0, offline=False):
        return self.command(
            "run",
            execution,
            "--deployment",
            self.deployment,
            "--ledger",
            self.root / "missing/ledger.sqlite" if offline else self.ledger[1],
            "--build",
            self.build,
            "--image",
            self.image,
            "--image-ref",
            self.image_ref,
            "--n02-mode",
            mode,
            "--installer",
            "missing:installer" if offline else self.factory + ":installer",
            fault=fault,
            code=code,
        )

    def read(self, execution):
        return json.loads(self.command("show", execution))

    def counted(self, path):
        return path.read_text().splitlines() if path.exists() else []

    def execution(self, execution, mode, *, fault="", expected="object_rule_matching"):
        before = len(self.counted(self.counts))
        result = json.loads(self.submit(execution, mode, fault=fault))
        view = self.read(execution)
        require(view["result"] == result, "new-process show differs from run")
        evidence = self.run.evidence(self.archive, execution, view)
        evidence["adapter_counts"] = self.counted(self.counts)[before:]
        self.run.cases[execution]["observed"] = evidence
        require(view["state"] == "completed", "execution is not completed")
        require(
            view["admission"]["task"]["context"] == {"n02_mode": mode}, "mode drift"
        )
        stages = [key["stage"] for key in view["calls"]]
        require(
            evidence["n02_dispatch"] == (mode if "n02" in stages else None),
            "physical N02 dispatch differs from the effective context",
        )
        if expected == "object_rule_matching":
            scored(result, evidence)
            require(stages == STAGES, f"unexpected dispatch {stages}")
            if self.factory == NATIVE:
                require(
                    [
                        exchange["metadata"]["key"]["stage"]
                        for exchange in evidence["exchanges"]
                    ]
                    == STAGES[1:]
                    and all(
                        exchange["metadata"]["origin"] == "live"
                        and "response_digest" in exchange["packets"]
                        for exchange in evidence["exchanges"]
                    ),
                    "live calls lack physical response originals",
                )
        elif expected == "clean_frame":
            require(
                result["execution_outcome"] == expected
                and result["status"] == "succeeded"
                and result["failure_code"] is None
                and result["rule_evaluation_count"] == 0
                and stages == ["n01", "n02"],
                "expected lawful zero downstream dispatch",
            )
        elif expected == "quality_rejected":
            require(
                result["status"] == "rejected" and stages == ["n01"],
                "expected N01 quality rejection",
            )
        else:
            require(
                result["status"] == "failed"
                and result["failure_code"] == expected
                and stages == ["n01", "n02", "n03"],
                "expected explicit N03 failure",
            )
        if self.factory == CONTROL:
            require(
                evidence["adapter_counts"] == stages,
                "adapter counts differ from dispatches",
            )
        evidence["source"] = self.trace(view)
        cached = json.loads(self.submit(execution, mode, offline=True))
        require(cached == result, "historical run differs with ledger offline")
        require(
            self.counted(self.counts)[before:] == evidence["adapter_counts"],
            "historical run dispatched work",
        )
        return evidence

    def trace(self, view):
        [source] = view["admission"]["sources"]
        require(source["build"]["build_digest"] == self.build, "unexpected build")
        require(
            json.loads(self.deploy("get-build", self.build)) == source["build"],
            "history lost the exact build",
        )
        require(
            source in json.loads(self.deploy("get-deployment", self.deployment)),
            "history lost the exact deployment linkage",
        )
        exported = self.deploy("export-bundle", source["build"]["build_digest"])
        require(
            exported == (self.root / "bundle.json").read_bytes(),
            "historical Bundle bytes changed",
        )
        dumped = self.run.write(
            self.root / "traced-release.json", source["build"]["release_ref"]
        )
        require(
            self.lib("export", dumped) == self.published,
            "history lost the exact release",
        )
        return source

    def history(self):
        config = json.loads((self.root / "engineering.json").read_bytes())
        config["version"] += "-equivalent"
        revised = self.run.write(self.root / "equivalent.json", config)
        build = json.loads(
            self.deploy(
                "build", "--library", self.library[1], self.release_ref, revised
            )
        )
        alternate = build["build_digest"]
        require(alternate != self.build, "equivalent build did not get a new identity")
        binding = json.loads(
            self.deploy(
                "bind",
                alternate,
                self.root / "approval.json",
                "--registry",
                self.factory + ":registry",
            )
        )
        require(
            binding["outcome"]["deployment_digest"] == self.deployment,
            "equivalent build did not bind to the original deployment",
        )
        view = self.read("parking-subject")
        source = self.trace(view)
        second = self.read("parking-rule_probability")
        foreign = next(
            row["response_digest"]
            for row in second["physical"]
            if row["key"]["stage"] == "n06"
        )
        error = json.loads(self.command("wire", "parking-subject", foreign, code=1))
        require(
            error["code"] == "WIRE_NOT_REFERENCED", "cross-execution wire was exposed"
        )
        return dict(
            original_source=source,
            equivalent_build=build,
            equivalent_binding=binding,
            cross_execution_wire_error=error,
        )

    def missing(self):
        assets = json.loads((self.root / "assets.json").read_bytes())
        question = next(item for item in assets if item["asset_type"] == "question")
        lock = dict(
            asset_id=question["question_id"],
            version=question["version"],
            content_hash=question["content_hash"],
        )
        library = ["--db", self.root / "incomplete.sqlite"]
        self.run.call(
            LIBRARY,
            *library,
            "import",
            self.run.write(
                self.root / "incomplete.json",
                [item for item in assets if item != question],
            ),
        )
        denied = json.loads(
            self.run.call(
                LIBRARY, *library, "publish", self.root / "release.json", code=1
            )
        )
        require(
            any(
                row["code"] == "missing_reference" and row["reference"] == lock
                for row in denied["issues"]
            ),
            "missing Question was not diagnosed",
        )
        absent = json.loads(
            self.run.call(LIBRARY, *library, "export", self.release_ref, code=1)
        )
        require(absent["code"] == "missing_revision", "rejected publication exists")
        return dict(omitted=lock, error=denied, export=absent)

    def recover(self):
        execution, mode = "parking-recovery", "rule_probability"
        first = len(self.counted(self.counts))
        internal = Path(str(self.counts) + ".internal")
        mark = len(self.counted(internal))
        self.submit(execution, mode, fault="seal", code=73)
        before = self.read(execution)
        calls, work = self.counted(self.counts)[first:], self.counted(internal)[mark:]
        require(
            before["state"] == "delivery_pending" and before["seal"],
            "interruption did not commit a recoverable seal",
        )
        require(
            calls == STAGES
            and work.count("ast_evaluate") == 2
            and work.count("n06_reconcile") == 1,
            "unexpected initial controlled work",
        )
        result = json.loads(self.submit(execution, mode))
        after = self.read(execution)
        require(
            after["state"] == "completed"
            and before["seal"] == after["seal"]
            and result == after["result"]
            and before["calls"] == after["calls"],
            "recovery changed the original delivery",
        )
        require(
            self.counted(self.counts)[first:] == calls
            and self.counted(internal)[mark:] == work,
            "recovery repeated adapter or AST work",
        )
        evidence = self.run.evidence(self.archive, execution, after)
        scored(result, evidence)
        return dict(
            prior_state=before["state"],
            adapter_counts=calls,
            internal_counts=work,
            added_adapter_calls=0,
            added_ast_calls=0,
            added_score_dispatches=0,
            resumed=evidence,
        )


def scored(result, evidence):
    require(
        result["status"] == "succeeded"
        and result["failure_code"] is None
        and result["execution_outcome"] == "object_rule_matching",
        f"expected successful scoring, got {result.get('status')}"
        f"/{result.get('failure_code')}",
    )
    require(
        evidence["pairs"]
        and evidence["n06_wire"]
        and evidence["ast"]
        and len(evidence["ast"]) == len(evidence["receipts"])
        and len(evidence["pairs"]) == result["rule_evaluation_count"],
        "incomplete scored evidence",
    )
    require(result["archive"]["n05"]["entries"] == [], "unexpected N05 dispatch")
    threshold = evidence["n06_policy"]["min_candidate_score"]
    paired = {
        (row["target_instance_id"], row["rule_ref"]["content_hash"])
        for row in evidence["pairs"]
    }
    scores = set()
    for row in evidence["n06_objects"]:
        require(row["status"] == "evaluated", "object scoring failed")
        scores.update(
            (row["object_id"], score["rule_ref"]["content_hash"])
            for score in row["raw_scores"]
        )
        require(
            row["matched_rules"]
            == sorted(
                (score for score in row["raw_scores"] if score["score"] >= threshold),
                key=lambda score: (-score["score"], score["category_id"]),
            ),
            "N06 full matches differ from the released functional threshold",
        )
    require(scores == paired, "N06 did not score every dispatched target/rule pair")


def historical(runner, source, execution):
    archive = runner.root / "historical-archive"
    shutil.copytree(source, archive)
    view = json.loads(
        runner.call(
            EXECUTION, "--archive", archive, "show", "--execution-id", execution
        )
    )
    evidence = runner.evidence(archive, execution, view)
    scored(view["result"], evidence)
    require(
        all(row["metadata"]["origin"] == "live" for row in evidence["exchanges"]),
        "source is not a captured live execution",
    )
    return dict(original_archive=str(source), evidence=evidence, new_inference_calls=0)


def run_scenes(runner, native_inputs):
    for name in ("mask", "parking"):
        controlled = native_inputs is None
        origin = "controlled" if controlled else "live"
        factory = CONTROL if controlled else NATIVE
        prefix = name if controlled else name + "-live"
        registration_case = prefix + "-registration"

        def register():
            nonlocal s
            s = SceneRun(runner, name, factory, native_inputs)
            runner.cases[registration_case]["step"] = "register"
            return s.register()

        s = None
        registration = runner.case(
            registration_case,
            origin,
            "registered",
            register,
            scene=name,
            step="initialize_scene",
        )
        if registration is None:
            continue
        for mode in ("subject", "rule_probability") if controlled else ("subject",):
            execution = prefix + "-" + mode
            runner.case(
                execution,
                origin,
                "object_rule_matching",
                lambda: s.execution(execution, mode),
            )
        if name == "parking" and controlled:
            for fault, expected in (
                ("zero", "clean_frame"),
                ("quality", "quality_rejected"),
                ("failure", "n03_failed"),
            ):
                execution = name + "-" + fault
                runner.case(
                    execution,
                    "controlled_expected_state",
                    expected,
                    lambda: s.execution(
                        execution, "rule_probability", fault=fault, expected=expected
                    ),
                )
            runner.case(
                "parking-missing", "controlled_negative", "missing_reference", s.missing
            )
            runner.case(
                "parking-recovery",
                "controlled_expected_state",
                "delivery_pending -> completed without redispatch",
                s.recover,
            )
            runner.case(
                "parking-history",
                "controlled_expected_state",
                "original build after equivalent bind; foreign wire rejected",
                s.history,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", required=True, type=Path, help="new evidence directory"
    )
    parser.add_argument(
        "--native-inputs", type=Path, help="attested input directory for live runs"
    )
    parser.add_argument(
        "--historical-mask", type=Path, help="existing item 7 execution archive"
    )
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(mode=0o700)
    (output / "commands").mkdir()
    runner = Run(output)
    if args.native_inputs:
        run_scenes(runner, args.native_inputs.resolve())
    run_scenes(runner, None)
    if args.historical_mask:
        runner.env = {}
        runner.case(
            "historical-mask",
            "recorded_live_readback",
            "original wires verified",
            lambda: historical(
                runner, args.historical_mask.resolve(), "item7-mask-frame-a"
            ),
        )
    passed = all(case["passed"] for case in runner.cases.values())
    report = runner.write(
        "report.json",
        dict(version=1, passed=passed, commands=runner.commands, cases=runner.cases),
    )
    print(report)
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
