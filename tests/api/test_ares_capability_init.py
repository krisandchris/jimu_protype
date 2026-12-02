from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from examples.ares_v4_2_20.initialize import (
    CATALOG,
    Catalog,
    apply_plan,
    backup_database,
    plan,
    task_report,
)
from jimu.api.app import app
from jimu.contracts.observation_question import ObservationQuestionV1
from jimu.control_plane import AssetLibrary
from jimu.control_plane.assets import QuestionDefinition
from jimu.control_plane.hashing import seal_declaration


def test_ares_initialization_conflicts_partial_import_and_replay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "acceptance.sqlite"
    library = AssetLibrary(db)
    monkeypatch.setenv("JIMU_ASSET_DB", str(db))
    client = TestClient(app)
    source = Catalog.model_validate_json(CATALOG.read_bytes())
    subjects, questions = plan(source, [])
    seed = questions["ares_mouth_nose_cover_state"].asset
    assert isinstance(seed, QuestionDefinition)
    edited = seal_declaration(
        QuestionDefinition,
        {
            **seed.model_dump(exclude={"content_hash"}),
            "description": "本地用户编辑",
        },
    )
    library.import_json(edited.model_dump_json())
    shared = questions["ares_real_person_identity"].asset
    library.import_json(shared.model_dump_json())
    before = library.capability_catalog()
    backup = tmp_path / "pre-apply.sqlite"
    backup_database(db, backup)
    with pytest.raises(FileExistsError):
        backup_database(db, backup)

    subjects, questions = plan(source, before)
    derived = questions[seed.asset_id].asset
    assert derived.asset_id == edited.asset_id
    assert derived.version != edited.version
    assert derived.lifecycle_status == "draft"
    assert questions[shared.asset_id].asset.asset_ref == shared.asset_ref
    assert not questions[shared.asset_id].insert
    report = questions[seed.asset_id].report()
    assert report["other_revisions"] == [
        {
            "version": edited.version,
            "content_hash": edited.content_hash,
            "lifecycle_status": "draft",
            "changed_fields": ["description"],
        }
    ]

    after, inserted = apply_plan(
        library, before, [*subjects.values(), *questions.values()]
    )
    assert len(inserted) == 35
    assert library.get_asset("question", edited.asset_ref) == next(
        asset for asset in before if asset.asset_id == edited.asset_id
    )
    assert AssetLibrary(backup, initialize=False).capability_catalog() == before
    response = client.get("/api/v1/capabilities")
    assert response.status_code == 200
    assert response.json() == [asset.model_dump(mode="json") for asset in after]
    replay_subjects, replay_questions = plan(source, after)
    replay = [*replay_subjects.values(), *replay_questions.values()]
    assert all(not selection.insert for selection in replay)
    assert replay_questions[seed.asset_id].asset.asset_ref == derived.asset_ref
    assert apply_plan(library, after, replay) == (after, [])


def test_ares_reference_map_and_model_projections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "acceptance.sqlite"
    library = AssetLibrary(db)
    monkeypatch.setenv("JIMU_ASSET_DB", str(db))
    client = TestClient(app)
    source = Catalog.model_validate_json(CATALOG.read_bytes())
    subjects, questions = plan(source, [])
    assert len({s.asset.asset_id for s in subjects.values()}) == 8
    assert len(subjects) == 10
    assert len(questions) == 26
    tools = {row.profile: {"status": "blocked", "ref": None} for row in source.tools}
    rows = {
        task.task_id: task_report(task, subjects, questions, tools)
        for task in source.tasks
    }
    expected = {
        "open-flame": "physical_flame_present",
        "simulated-flame": "simulated_flame_present",
        "garbage-overflow": (
            "waste_container_identity garbage_container_boundary related_ground_litter"
        ),
        "manhole-missing": (
            "manhole_identity manhole_cover_state manhole_depth_reference"
        ),
        "pavement-damage": (
            "visible_pavement pavement_open_fracture pavement_material_loss "
            "pavement_pothole pavement_damage_relation pavement_break_or_displacement"
        ),
        "person-down": "real_person_identity trunk_posture trunk_support",
        "flying-wire-charging": (
            "electric_nonmotor_identity visible_power_supply cable_vehicle_connection"
        ),
        "motor-parking": "motor_vehicle_parking_state",
        "nonmotor-parking": "nonmotor_vehicle_parking_state",
        "fire-lane": "fixed_site_motor_vehicle_present",
        "staff-mask": (
            "real_person_identity person_work_area_relation assessable_mouth_nose "
            "mouth_nose_cover_state"
        ),
    }
    assert {
        task_id: [q["ref"] for q in row["questions"]] for task_id, row in rows.items()
    } == {
        task_id: [
            questions[f"ares_{name}"].asset.asset_ref.model_dump()
            for name in names.split()
        ]
        for task_id, names in expected.items()
    }
    assert rows["person-down"]["questions"][0] == rows["staff-mask"]["questions"][0]
    assert rows["person-down"]["subject"]["ref"]["asset_id"] == "person"
    assert rows["staff-mask"]["subject"]["ref"]["asset_id"] == "person"
    assert rows["person-down"]["subject"] != rows["staff-mask"]["subject"]
    assert rows["fire-lane"]["subject"] == rows["motor-parking"]["subject"]
    assert rows["open-flame"]["source_grounding"] == "skipped"
    assert subjects["physical_flame"].asset.grounding_terms is None
    assert subjects["person/person-down"].asset.grounding_terms == [
        "person",
        "person lying on the ground",
    ]
    assert subjects["person/staff-mask"].asset.grounding_terms == [
        "person",
        "cashier",
        "vendor",
        "food stall worker",
    ]
    assert subjects["non_motor_vehicle/flying-wire-charging"].asset.grounding_terms == [
        "electric bicycle",
        "electric scooter",
        "electric tricycle",
    ]
    assert subjects["non_motor_vehicle/nonmotor-parking"].asset.grounding_terms == [
        "bicycle",
        "electric bicycle",
        "electric scooter",
        "motorcycle",
        "tricycle",
    ]
    assert {
        (task, q["ref"]["asset_id"])
        for task, row in rows.items()
        for q in row["questions"]
        if q["scope"] == "GLOBAL"
    } == {
        ("open-flame", "ares_physical_flame_present"),
        ("simulated-flame", "ares_simulated_flame_present"),
        ("fire-lane", "ares_fixed_site_motor_vehicle_present"),
        ("pavement-damage", "ares_visible_pavement"),
    }
    assert {task for task, row in rows.items() if row["tool"]} == {
        "motor-parking",
        "nonmotor-parking",
    }
    after, _ = apply_plan(library, [], [*subjects.values(), *questions.values()])
    assert len(after) == 36
    for row in source.questions:
        selected = questions[row.asset_id].asset
        assert isinstance(selected, QuestionDefinition)
        question = library.get_asset("question", selected.asset_ref)
        assert isinstance(question, QuestionDefinition)
        observation = question.single_answer
        assert isinstance(observation, ObservationQuestionV1)
        assert observation == row.observation
        result = client.post(
            "/api/v1/capabilities/observation-preview",
            json={"ref": selected.asset_ref.model_dump(mode="json")},
        )
        assert result.status_code == 200
        assert result.json()["model_definition"] == {
            "target": row.observation.target,
            "output": [*row.observation.output, "unknown"],
        }
