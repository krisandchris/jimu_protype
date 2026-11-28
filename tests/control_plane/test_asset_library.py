import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from time import time_ns
from uuid import uuid4

import pytest

from examples.m3_2_mask.scene import _mask_ast, mask_release
from examples.m3_2_parking.create_release import (
    parking_release_v2,
    stage1_selection,
)
from jimu.contracts import AssetVersionRef
from jimu.control_plane import (
    AssetImpact,
    AssetLibrary,
    BreakingImpact,
    DeclarativeSnapshot,
    ImpactReview,
    ImpactReviewRequired,
    PromptMasterDefinition,
    QuestionDefinition,
    ReferenceUse,
    RuleDefinition,
    ScenarioReleaseSpec,
    canonical_json,
    seal_declaration,
    validate_declarative_snapshot,
    verify_asset_ref,
)
from jimu_host.stage1_trigger import RouteBinding
from tests.ast_samples import binary, definition, literal, observation
from tests.control_plane.samples import asset, revise, sample_snapshot


class CLI:
    def __init__(self, root: Path):
        self.root = root
        self.db = root / "library.sqlite"
        self.inputs = root / "inputs"
        self.inputs.mkdir(parents=True)
        self.logs = root / "commands"
        self.logs.mkdir()

    def run(self, *args, payload=None, review=None, exit_code=0):
        name = f"{args[0]}-{uuid4().hex[:10]}"
        if payload is not None:
            path = self.inputs / f"{name}.json"
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            args = (*args, str(path))
        if review is not None:
            path = self.inputs / f"{name}.review.json"
            path.write_text(json.dumps(review, ensure_ascii=False), encoding="utf-8")
            args = (*args, "--review", str(path))
        command = [
            sys.executable,
            "-m",
            "jimu.control_plane.cli",
            "--db",
            str(self.db),
            *args,
        ]
        result = subprocess.run(command, capture_output=True, timeout=60, check=False)
        for suffix, value in (("stdout", result.stdout), ("stderr", result.stderr)):
            (self.logs / f"{name}.{suffix}").write_bytes(value)
        (self.logs / f"{name}.json").write_text(
            json.dumps({"argv": command, "exit_code": result.returncode}) + "\n"
        )
        if exit_code is not None:
            assert result.returncode == exit_code, result.stderr
        return result

    def admit(self, snapshot):
        self.run("import", payload=[a.model_dump(mode="json") for a in snapshot.assets])
        issued = self.run("publish", payload=snapshot.release.model_dump(mode="json"))
        return json.loads(issued.stdout)

    def counts(self):
        with sqlite3.connect(self.db) as db:
            counts = {
                table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in (
                    "assets",
                    "releases",
                    "asset_reference_index",
                    "asset_publication_reviews",
                )
            }
        (self.logs / f"counts-{time_ns()}.json").write_text(json.dumps(counts) + "\n")
        return tuple(counts.values())


def _mask_v2(base):
    question = next(a for a in base.assets if isinstance(a, QuestionDefinition))
    rule = next(a for a in base.assets if isinstance(a, RuleDefinition))
    master = next(a for a in base.assets if isinstance(a, PromptMasterDefinition))
    q2 = seal_declaration(
        QuestionDefinition,
        question.model_dump(exclude={"content_hash"})
        | {
            "version": "2",
            "observation_definition": question.observation_definition
            + "逐人独立报告。",
        },
    )
    r2 = seal_declaration(
        RuleDefinition,
        rule.model_dump(exclude={"content_hash"})
        | {
            "version": "2",
            "question_dependencies": [
                d.model_dump() | {"question_ref": q2.asset_ref}
                for d in rule.question_dependencies
            ],
            "ast_definition": _mask_ast(q2.asset_ref),
        },
    )
    (subject_ref,) = r2.applicable_subject_refs
    selection = stage1_selection(
        [RouteBinding(rule_ref=r2.asset_ref, subject_ref=subject_ref, label="person")],
        schema_version="person-visual-trigger/1",
        allowed_reasons=["threshold"],
    )
    m2 = seal_declaration(
        PromptMasterDefinition,
        master.model_dump(exclude={"content_hash"})
        | {
            "version": "2",
            "structured_prompt": selection.declaration(),
        },
    )
    release = seal_declaration(
        ScenarioReleaseSpec,
        base.release.model_dump(exclude={"content_hash"})
        | {
            "version": "2",
            "question_refs": [q2.asset_ref],
            "categories": [{"category_id": r2.category_id, "rule_ref": r2.asset_ref}],
            "prompt_master_refs": [m2.asset_ref],
        },
    )
    return DeclarativeSnapshot(
        release=release,
        assets=[a for a in base.assets if a not in (question, rule, master)]
        + [q2, r2, m2],
    )


def _assert_recovered(cli, original, ref):
    result = cli.run("export", payload=ref)
    wire = result.stdout.rstrip(b"\n")
    assert validate_declarative_snapshot(wire) == []
    admitted = validate_declarative_snapshot(wire, read_version=1)
    expected = validate_declarative_snapshot(original, read_version=1)
    supplied = AssetVersionRef.model_validate(ref)
    assert admitted.snapshot is not None
    assert verify_asset_ref(admitted.snapshot.release, supplied)
    assert admitted.snapshot.release.asset_ref == original.release.asset_ref
    assert canonical_json(admitted.snapshot) == canonical_json(original)
    assets = {(a.asset_type, a.asset_id): a for a in original.assets}
    assert len(assets) == len(admitted.snapshot.assets)
    for body in admitted.snapshot.assets:
        prior = assets[body.asset_type, body.asset_id]
        assert verify_asset_ref(body, prior.asset_ref)
        for field in ("name", "description", "metadata", "lifecycle_status"):
            assert getattr(body, field, None) == getattr(prior, field, None)
    assert admitted.published_inputs == expected.published_inputs
    read = cli.run("read", payload=ref)
    assert json.loads(read.stdout) == admitted.published_inputs.model_dump(mode="json")
    assert cli.run("export", payload=ref).stdout == result.stdout
    return admitted.snapshot


def test_real_releases_cross_process(tmp_path):
    cli = CLI(tmp_path)
    mask = mask_release()[0]
    parking = parking_release_v2()
    q1 = next(a for a in mask.assets if isinstance(a, QuestionDefinition))
    r1 = next(a for a in mask.assets if isinstance(a, RuleDefinition))
    mask_ref = cli.admit(mask)
    parking_ref = cli.admit(parking)
    before = cli.run("export", payload=mask_ref).stdout
    old_question = cli.run("get", "question", payload=q1.asset_ref.model_dump()).stdout
    old_rule = cli.run("get", "rule", payload=r1.asset_ref.model_dump()).stdout
    upgraded = _mask_v2(mask)
    upgraded_ref = cli.admit(upgraded)
    assert (
        cli.run("get", "question", payload=q1.asset_ref.model_dump()).stdout
        == old_question
    )
    assert cli.run("get", "rule", payload=r1.asset_ref.model_dump()).stdout == old_rule
    assert q1.output_fields == next(
        a.output_fields for a in upgraded.assets if isinstance(a, QuestionDefinition)
    )
    assert next(
        a.asset_ref for a in upgraded.assets if isinstance(a, QuestionDefinition)
    ) != (q1.asset_ref)

    cli.inputs.rename(tmp_path / "archived-import-inputs")
    cli.inputs.mkdir()
    cli.logs.rename(tmp_path / "archived-pre-upgrade-commands")
    cli.logs.mkdir()
    assert list(cli.inputs.iterdir()) == []
    historical = _assert_recovered(cli, mask, mask_ref)
    _assert_recovered(cli, parking, parking_ref)
    _assert_recovered(cli, upgraded, upgraded_ref)
    assert before == cli.run("export", payload=mask_ref).stdout
    assert canonical_json(r1.ast_definition) == canonical_json(
        next(
            a.ast_definition for a in historical.assets if isinstance(a, RuleDefinition)
        )
    )

    q_lock = q1.asset_ref.model_dump()
    for args, bad_ref, code in [
        (("get", "tool"), q_lock, "missing_revision"),
        (("get", "question"), q_lock | {"version": "missing"}, "missing_revision"),
        (
            ("get", "question"),
            q_lock | {"content_hash": "wrong"},
            "reference_hash_mismatch",
        ),
        (("export",), mask_ref | {"content_hash": "wrong"}, "reference_hash_mismatch"),
        (("export",), mask_ref | {"version": "missing"}, "missing_revision"),
    ]:
        assert (
            json.loads(cli.run(*args, payload=bad_ref, exit_code=1).stderr)["code"]
            == code
        )

    deleted = cli.run("delete", "question", payload=q_lock, exit_code=1)
    assert json.loads(deleted.stderr)["code"] == "asset_in_use"
    overwrite = q1.model_dump(mode="json", exclude={"content_hash"})
    overwrite["observation_definition"] += "已发布版本冲突"
    refused = cli.run("import", payload=overwrite, exit_code=1)
    assert json.loads(refused.stderr)["code"] == "revision_conflict"
    retired = cli.run("deprecate", "question", payload=q_lock)
    assert json.loads(retired.stdout)["lifecycle_status"] == "deprecated"
    assert cli.run("export", payload=mask_ref).stdout == before
    retry = cli.run("publish", payload=mask.release.model_dump(mode="json"))
    assert json.loads(retry.stdout) == mask_ref
    candidate = mask.release.model_dump(mode="json", exclude={"content_hash"})
    denied = cli.run("publish", payload=candidate | {"version": "retired"}, exit_code=1)
    assert any(
        issue["code"] == "lifecycle_not_published" and issue["reference"] == q_lock
        for issue in json.loads(denied.stderr)["issues"]
    )


def test_parking_exact_reverse_lookup_and_rebuild(tmp_path):
    cli = CLI(tmp_path)
    snapshot = parking_release_v2()
    issued = cli.admit(snapshot)
    question = next(a for a in snapshot.assets if isinstance(a, QuestionDefinition))
    ref = question.asset_ref.model_dump()
    original = cli.run("impact", "question", payload=ref).stdout
    impact = AssetImpact.model_validate_json(original)
    assert [r.model_dump() for r in impact.releases] == [issued]
    rules = {a.rule_id: a for a in snapshot.assets if isinstance(a, RuleDefinition)}
    assert set(rules) == {
        "parking_outside_marked_bay",
        "parking_wheel_on_tactile_paving",
    }
    field_uses = [use for use in impact.references if use.field_key is not None]
    assert {use.source_ref for use in field_uses} == {
        r.asset_ref for r in rules.values()
    }
    for use in field_uses:
        assert use.path == "ast_definition[$.root]"
        assert use.field_key == rules[use.source_ref.asset_id].category_id
        assert use.target == question.asset_ref
        outgoing = cli.run("references", "rule", payload=use.source_ref.model_dump())
        assert use.model_dump() in json.loads(outgoing.stdout)

    new = question.model_dump(mode="json", exclude={"content_hash"}) | {"version": "2"}
    (new_ref,) = json.loads(cli.run("import", payload=new).stdout)
    assert json.loads(cli.run("impact", "question", payload=new_ref).stdout) == {
        "references": [],
        "releases": [],
    }
    with sqlite3.connect(cli.db) as db:
        db.execute("DELETE FROM asset_reference_index")
    cli.run("rebuild-index")
    assert cli.run("impact", "question", payload=ref).stdout == original
    for model in (ReferenceUse, AssetImpact):
        assert model.model_json_schema()["additionalProperties"] is False
    assert AssetLibrary(cli.db).impact("question", question.asset_ref) == impact


@pytest.mark.parametrize(
    "fault", ["missing_reference", "lifecycle_not_published", "reference_hash_mismatch"]
)
def test_release_gate_rejection_keeps_independent_imports(tmp_path, fault):
    cli = CLI(tmp_path)
    snapshot = parking_release_v2()
    q = next(a for a in snapshot.assets if isinstance(a, QuestionDefinition))
    assets = [a.model_dump(mode="json") for a in snapshot.assets if a is not q]
    if fault != "missing_reference":
        changed = q.model_dump(mode="json")
        if fault == "lifecycle_not_published":
            changed["lifecycle_status"] = "draft"
        else:
            changed.pop("content_hash")
            changed["observation_definition"] += "冲突"
        assets.append(changed)
    cli.run("import", payload=assets)
    counts = cli.counts()
    manifest = snapshot.release.model_dump(mode="json")
    error = cli.run("publish", payload=manifest, exit_code=1)
    issues = json.loads(error.stderr)["issues"]
    matches = [
        i
        for i in issues
        if i["code"] == fault and i["reference"] == q.asset_ref.model_dump()
    ]
    assert matches
    assert any(i["path"] in {"question_refs", "lifecycle_status"} for i in matches)
    ref = snapshot.release.asset_ref.model_dump()
    assert json.loads(cli.run("export", payload=ref, exit_code=1).stderr)["code"] == (
        "missing_revision"
    )
    assert cli.counts() == counts
    rule = next(a for a in snapshot.assets if isinstance(a, RuleDefinition))
    assert json.loads(
        cli.run("get", "rule", payload=rule.asset_ref.model_dump()).stdout
    )


def test_index_write_failure_rolls_back_release_and_preserves_imports(tmp_path):
    cli = CLI(tmp_path)
    snapshot = parking_release_v2()
    cli.run("import", payload=[a.model_dump(mode="json") for a in snapshot.assets])
    counts = cli.counts()
    with sqlite3.connect(cli.db) as db:
        db.execute("""
            CREATE TRIGGER fail_publication BEFORE INSERT ON asset_reference_index
            WHEN NEW.source_type = 'scenario' AND
                 EXISTS (SELECT 1 FROM asset_reference_index
                         WHERE source_type='scenario')
            BEGIN SELECT RAISE(ABORT, 'injected second index write failure'); END
        """)
    manifest = snapshot.release.model_dump(mode="json")
    failed = cli.run("publish", payload=manifest, exit_code=1)
    assert "injected second index write failure" in json.loads(failed.stderr)["detail"]
    cli.run("export", payload=snapshot.release.asset_ref.model_dump(), exit_code=1)
    assert cli.counts() == counts
    with sqlite3.connect(cli.db) as db:
        db.execute("DROP TRIGGER fail_publication")
    assert json.loads(cli.run("publish", payload=manifest).stdout) == (
        snapshot.release.asset_ref.model_dump()
    )


def _race(cli, command, *payloads):
    barrier = Barrier(len(payloads), timeout=10)

    def launch(payload):
        barrier.wait()
        return cli.run(command, payload=payload, exit_code=None)

    with ThreadPoolExecutor(max_workers=len(payloads)) as pool:
        return list(pool.map(launch, payloads))


def test_competing_asset_and_release_versions(tmp_path):
    cli = CLI(tmp_path)
    snapshot = parking_release_v2()
    q = next(a for a in snapshot.assets if isinstance(a, QuestionDefinition))
    body = q.model_dump(mode="json", exclude={"content_hash"})
    changed = body | {"observation_definition": "并发冲突"}
    results = _race(cli, "import", body, changed)
    assert sorted(r.returncode for r in results) == [0, 1]
    winner = body if results[0].returncode == 0 else changed
    loser = changed if winner == body else body
    (winning_ref,) = json.loads(next(r.stdout for r in results if r.returncode == 0))
    conflict = next(r.stderr for r in results if r.returncode == 1)
    assert json.loads(conflict)["code"] == "revision_conflict"
    assert cli.run("import", payload=loser, exit_code=1).stderr == conflict
    assert cli.counts() == (1, 0, 0, 0)
    repeated = _race(cli, "import", winner, winner)
    assert all(
        r.returncode == 0 and json.loads(r.stdout) == [winning_ref] for r in repeated
    )
    assert cli.counts() == (1, 0, 0, 0)

    rule = next(a for a in snapshot.assets if isinstance(a, RuleDefinition))
    batch = cli.run(
        "import", payload=[rule.model_dump(mode="json"), loser], exit_code=1
    )
    assert batch.stderr == conflict
    cli.run("get", "rule", payload=rule.asset_ref.model_dump(), exit_code=1)
    assert cli.counts() == (1, 0, 0, 0)

    cli = CLI(tmp_path / "release-race")
    cli.run("import", payload=[a.model_dump(mode="json") for a in snapshot.assets])
    full = snapshot.release.model_dump(mode="json", exclude={"content_hash"})
    inactive = full | {"active_category_ids": []}
    releases = _race(cli, "publish", full, inactive)
    assert sorted(r.returncode for r in releases) == [0, 1]
    winner = full if releases[0].returncode == 0 else inactive
    release_ref = json.loads(next(r.stdout for r in releases if r.returncode == 0))
    assert json.loads(next(r.stderr for r in releases if r.returncode == 1))[
        "code"
    ] == ("revision_conflict")
    counts = cli.counts()
    assert counts[1] == 1
    repeats = _race(cli, "publish", winner, winner)
    assert all(
        r.returncode == 0 and json.loads(r.stdout) == release_ref for r in repeats
    )
    assert cli.counts() == counts
    wire = cli.run("export", payload=release_ref).stdout
    assert validate_declarative_snapshot(wire) == []
    assert sorted(json.loads(wire)["release"]["active_category_ids"]) == sorted(
        winner["active_category_ids"]
    )


def _parking_change():
    snapshot = parking_release_v2()
    old = asset(snapshot, "parked_bicycle_geometry")
    tactile = asset(snapshot, "parking_wheel_on_tactile_paving")
    broken = revise(
        old,
        version="reviewed",
        output_fields=[
            f for f in old.output_fields if f.field_key != "wheel_on_tactile_paving"
        ],
    )
    return snapshot, old, tactile, broken


def _review(impacts):
    return {
        "reviewer": "parking maintainer",
        "rationale": "Existing tactile-paving rules keep their exact historical locks.",
        "decision": "retain_exact_rule_locks",
        "impacts": impacts,
    }


def _assert_parking_rejection(result, old, tactile, broken):
    parsed = json.loads(result.stderr)
    assert parsed["code"] == "breaking_change_requires_review"
    issues = [BreakingImpact.model_validate(item) for item in parsed["impacts"]]
    assert issues == [
        BreakingImpact(
            asset_type="question",
            before=old.asset_ref,
            candidate=broken.asset_ref,
            rule_ref=tactile.asset_ref,
            path="ast_definition[$.root]",
            field_key="wheel_on_tactile_paving",
            reason="field_removed",
        )
    ]
    return parsed["impacts"]


def test_impact_gate_public_cli_review_and_historical_read(tmp_path):
    cli = CLI(tmp_path)
    snapshot, old, tactile, broken = _parking_change()
    issued = cli.admit(snapshot)
    historical = cli.run("export", payload=issued).stdout
    counts = cli.counts()
    implicit = broken.model_dump(
        mode="json", exclude={"content_hash", "lifecycle_status"}
    )
    explicit = broken.model_dump(mode="json")
    for body in (implicit, explicit):
        rejection = cli.run("import", payload=body, exit_code=1)
        impacts = _assert_parking_rejection(rejection, old, tactile, broken)
    assert cli.counts() == counts
    denied_get = cli.run(
        "get", "question", payload=broken.asset_ref.model_dump(), exit_code=1
    )
    assert json.loads(denied_get.stderr)["code"] == "missing_revision"

    safe = revise(
        old, version="compatible", observation_definition="Observe each wheel."
    )
    assert json.loads(
        cli.run("import", payload=safe.model_dump(mode="json")).stdout
    ) == [safe.asset_ref.model_dump()]
    review = _review(impacts)
    stale = _review([impacts[0] | {"field_key": "outside_marked_bay"}])
    denied = cli.run("import", payload=implicit, review=stale, exit_code=1)
    assert json.loads(denied.stderr)["code"] == "impact_review_mismatch"
    approved = cli.run("import", payload=implicit, review=review)
    assert json.loads(approved.stdout) == [broken.asset_ref.model_dump()]
    assert cli.run("import", payload=explicit).stdout == approved.stdout
    assert cli.run("import", payload=explicit, review=review).stdout == approved.stdout
    assert cli.counts()[-1] == 1
    with sqlite3.connect(cli.db) as db:
        digest, document = db.execute(
            "SELECT digest, review FROM asset_publication_reviews"
        ).fetchone()
    assert digest == broken.content_hash and json.loads(document) == review

    # Give the new scene its own Rule revision with an exact lock on the new Question.
    outside = asset(snapshot, "parking_outside_marked_bay")
    payload = outside.model_dump(mode="json", exclude={"content_hash"})
    qref = broken.asset_ref.model_dump()
    payload["question_dependencies"][0]["question_ref"] = qref
    payload["ast_definition"]["root"]["declaration"]["fact_ref"]["question_ref"] = qref
    replacement = seal_declaration(RuleDefinition, payload | {"version": "reviewed"})
    cli.run("import", payload=replacement.model_dump(mode="json"))
    manifest = revise(
        snapshot.release,
        version="reviewed",
        question_refs=[broken.asset_ref],
        categories=[
            {"category_id": replacement.category_id, "rule_ref": replacement.asset_ref}
        ],
        active_category_ids=[replacement.category_id],
        prompt_master_refs=[],
    )
    new_ref = json.loads(
        cli.run("publish", payload=manifest.model_dump(mode="json")).stdout
    )
    new_wire = cli.run("export", payload=new_ref).stdout
    assert validate_declarative_snapshot(new_wire) == []
    assert cli.run("export", payload=issued).stdout == historical
    assert validate_declarative_snapshot(historical) == []


def test_impact_gate_sees_batch_rules_and_rolls_back_regardless_of_order(tmp_path):
    cli = CLI(tmp_path)
    snapshot, old, tactile, broken = _parking_change()
    baseline = [a.model_dump(mode="json") for a in snapshot.assets if a != tactile]
    cli.run("import", payload=baseline)
    counts = cli.counts()
    bodies = [broken.model_dump(mode="json"), tactile.model_dump(mode="json")]
    for batch in (bodies, list(reversed(bodies))):
        result = cli.run("import", payload=batch, exit_code=1)
        _assert_parking_rejection(result, old, tactile, broken)
        assert cli.counts() == counts
    assert (
        json.loads(
            cli.run(
                "get", "rule", payload=tactile.asset_ref.model_dump(), exit_code=1
            ).stderr
        )["code"]
        == "missing_revision"
    )


def test_impact_gate_rechecks_review_after_new_consumer_and_serializes_retries(
    tmp_path,
):
    cli = CLI(tmp_path)
    snapshot, old, tactile, broken = _parking_change()
    cli.admit(snapshot)
    body = broken.model_dump(mode="json")
    result = cli.run("import", payload=body, exit_code=1)
    initial = _assert_parking_rejection(result, old, tactile, broken)
    next_rule = revise(tactile, version="also-uses-tactile")
    cli.run("import", payload=next_rule.model_dump(mode="json"))
    counts = cli.counts()
    stale = cli.run("import", payload=body, review=_review(initial), exit_code=1)
    updated = json.loads(stale.stderr)
    assert updated["code"] == "impact_review_mismatch"
    assert {u["rule_ref"]["version"] for u in updated["impacts"]} == {
        tactile.version,
        next_rule.version,
    }
    assert cli.counts() == counts
    review = _review(updated["impacts"])
    barrier = Barrier(2, timeout=10)

    def run(_):
        barrier.wait()
        return cli.run("import", payload=body, review=review)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(run, range(2))
    assert first.stdout == second.stdout
    assert cli.counts() == (counts[0] + 1, counts[1], counts[2], counts[3] + 1)


def test_impact_gate_python_canonical_contracts_and_actual_consumption(tmp_path):
    library = AssetLibrary(tmp_path / "library.sqlite")
    snapshot = sample_snapshot()
    library.import_json(
        json.dumps([a.model_dump(mode="json") for a in snapshot.assets])
    )
    q = asset(snapshot, "condition")
    visible = next(f for f in q.output_fields if f.field_key == "visible")
    unused_change = revise(q, version="unused-change", output_fields=[visible])
    assert library.import_json(unused_change.model_dump_json()) == [
        unused_change.asset_ref
    ]
    typed_change = revise(
        q,
        version="type-change",
        output_fields=[
            visible.model_dump() | {"data_type": {"kind": "integer"}},
        ],
    )
    with pytest.raises(ImpactReviewRequired) as exc:
        library.import_json(typed_change.model_dump_json())
    assert {u.before for u in exc.value.impacts} == {q.asset_ref}
    assert {(u.reason, u.field_key) for u in exc.value.impacts} == {
        ("field_type_changed", "visible"),
    }
    assert {u.rule_ref.asset_id for u in exc.value.impacts} == {
        "rule-parking",
        "rule-blocked",
    }

    state = next(f for f in q.output_fields if f.field_key == "state")
    state_rule = revise(
        asset(snapshot, "rule-blocked"),
        version="reads-state",
        ast_definition=definition(
            binary(
                "eq",
                observation("state", producer=q.asset_ref),
                literal("moving", state.data_type.model_dump()),
            )
        ),
    )
    library.import_json(state_rule.model_dump_json())
    narrowed_state = state.model_dump(exclude={"enum_values"}) | {
        "data_type": {"kind": "enum", "values": ["parked"]},
    }
    narrowed = revise(
        q, version="enum-narrowed", output_fields=[visible, narrowed_state]
    )
    with pytest.raises(ImpactReviewRequired) as exc:
        library.import_json(narrowed.model_dump_json())
    (enum_impact,) = exc.value.impacts
    assert enum_impact.rule_ref == state_rule.asset_ref
    assert enum_impact.field_key == "state"
    assert enum_impact.path == "ast_definition[$.root.left]"
    assert enum_impact.reason == "field_type_changed"

    tool = asset(snapshot, "detection")
    subject = asset(snapshot, "bicycle")
    changed_tool = revise(
        tool, version="scope-change", supported_scopes=["GLOBAL", "OBJECT"]
    )
    changed_subject = revise(subject, version="class-change", subject_type="new-kind")
    with pytest.raises(ImpactReviewRequired) as exc:
        library.import_json(
            json.dumps(
                [
                    changed_subject.model_dump(mode="json"),
                    changed_tool.model_dump(mode="json"),
                ]
            )
        )
    impacts = exc.value.impacts
    tools = [u for u in impacts if u.asset_type == "tool"]
    assert [(u.reason, u.path, u.rule_ref.asset_id) for u in tools] == [
        ("tool_scope_removed", "tool_plan_steps[measure].tool_ref", "rule-parking"),
    ]
    subject_impacts = [u for u in impacts if u.asset_type == "subject"]
    assert {u.reason for u in subject_impacts} == {"subject_classification_changed"}
    assert {u.rule_ref for u in subject_impacts} == {
        asset(snapshot, "rule-blocked").asset_ref,
        asset(snapshot, "rule-parking").asset_ref,
        state_rule.asset_ref,
    }
    review = ImpactReview.model_validate(_review([u.model_dump() for u in impacts]))
    assert library.import_json(
        json.dumps(
            [
                changed_subject.model_dump(mode="json"),
                changed_tool.model_dump(mode="json"),
            ]
        ),
        review=review,
    ) == [changed_subject.asset_ref, changed_tool.asset_ref]
    for model in (BreakingImpact, ImpactReview):
        assert model.model_json_schema()["additionalProperties"] is False
