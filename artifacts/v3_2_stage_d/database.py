"""Read the isolated databases after browser acceptance without mutating them."""

import json
import os
from contextlib import closing
from pathlib import Path
from sqlite3 import connect

state = Path(os.environ["JIMU_STAGE_D_STATE"])
output = Path(os.environ["JIMU_STAGE_D_OUTPUT"])


def rows(database, statement):
    with closing(connect((state / database).as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(statement).fetchall()


management = rows(
    "assets.sqlite",
    "SELECT m.scenario_id, m.version, m.device_id, m.release_digest, r.digest "
    "FROM scene_management m LEFT JOIN releases r "
    "ON m.scenario_id=r.id AND m.version=r.version ORDER BY m.scenario_id",
)
locks = rows(
    "assets.sqlite",
    "SELECT release_digest, body FROM release_evaluation_locks ORDER BY release_digest",
)
assert len(management) == 3
assert all(release_digest == exact and exact for *_, release_digest, exact in management)
assert {row[3] for row in management} == {digest for digest, _ in locks}
assert all(row[2].startswith("controlled-manual-") for row in management)
bundle_dirs = Path(str(state / "assets.sqlite") + ".bundles")
bundles = [
    (path.name, bundle["compiler_version"], bundle["source_snapshot_ref"], bundle["bundle_hash"])
    for path in sorted(bundle_dirs.glob("*/*.json"))
    for bundle in [json.loads(path.read_bytes())]
]
assert len(bundles) == 6
assert {row[3] for row in management} == {row[2]["content_hash"] for row in bundles}
attempts = rows(
    "deployment.sqlite",
    "SELECT digest, build_digest, deployment_digest FROM binding_attempts ORDER BY digest",
)
assert len(attempts) == 1 and attempts[0][2]
(output / "database.json").write_text(
    json.dumps(
        {
            "scene_management_and_exact_releases": management,
            "evaluation_locks": [json.loads(body) for _, body in locks],
            "bundles": bundles,
            "binding_attempts": attempts,
        },
        ensure_ascii=False,
        indent=2,
    )
    + "\n"
)
