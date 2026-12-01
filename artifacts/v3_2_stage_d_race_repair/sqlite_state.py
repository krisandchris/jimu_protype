"""Read the release, report lock and storage fingerprints from the isolated library."""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

path = Path(sys.argv[1]).absolute()
scenario = sys.argv[2]
with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
    counts = {
        table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        for table in (
            "scene_management",
            "releases",
            "release_evaluation_locks",
            "asset_reference_index",
            "evaluation_reports",
        )
    }
    management = db.execute(
        "SELECT version, device_id, release_digest FROM scene_management WHERE scenario_id=?",
        (scenario,),
    ).fetchall()
    releases = [
        {"version": version, "digest": digest, "manifest": json.loads(manifest),
         "snapshot": json.loads(snapshot), "report_lock": json.loads(lock) if lock else None}
        for version, digest, manifest, snapshot, lock in db.execute(
            "SELECT r.version, r.digest, r.manifest, r.snapshot, l.body FROM releases r "
            "LEFT JOIN release_evaluation_locks l ON r.digest=l.release_digest "
            "WHERE r.id=? ORDER BY r.version",
            (scenario,),
        )
    ]
print(json.dumps({
    "file_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    "counts": counts, "management": management, "releases": releases,
}, ensure_ascii=False))
