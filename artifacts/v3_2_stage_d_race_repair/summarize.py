"""Cross-check the captured Chromium requests and read-only SQLite snapshots."""

import gzip
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
db = json.loads((root / "sqlite.json").read_bytes())
with gzip.open(root / "http.json.gz", "rt") as log:
    network = json.load(log)

results = {}
for scenario, snapshots in db.items():
    size = int(scenario.removeprefix("race-fixed-"))
    view = f"{size}x{ {1280: 800, 1440: 900, 1920: 1080}[size]}"
    check = snapshots["before-gate-race"]
    assert check == snapshots["after-report-only-edit"] == snapshots["after-old-gate"] == snapshots["before-sign"]
    first = snapshots["before-any-candidate"]
    assert first == snapshots["first-missing-second-report"]
    assert first["releases"] == check["releases"] == []
    [written] = snapshots["after-one-sign"]["releases"]
    [signed] = [
        row for row in network if row["kind"] == "browser" and row["size"] == view
        and row["path"] == "/api/v1/scenes/publish"
    ]
    assert signed["status"] == 200
    submitted = json.loads(signed["request"]["snapshot_json"])["release"]
    response = signed["response"]
    assert submitted == written["manifest"] == response["snapshot"]["release"]
    assert written["digest"] == response["ref"]["content_hash"]
    assert written["report_lock"] == response["evaluation_lock"]
    assert written["report_lock"]["release_ref"] == response["ref"]
    assert len(submitted["categories"]) == len(written["report_lock"]["selections"]) == 2
    assert len(submitted["active_category_ids"]) == 1
    assert signed["request"]["evaluation_reports"] == written["report_lock"]["selections"]
    results[view] = {
        "release_ref": response["ref"],
        "categories": submitted["categories"],
        "active_category_ids": submitted["active_category_ids"],
        "reports": written["report_lock"]["selections"],
        "publish_requests": 1,
        "missing_report_asset_db_sha256": first["file_sha256"],
        "after_gate_race_asset_db_sha256": check["file_sha256"],
        "after_publish_asset_db_sha256": snapshots["after-one-sign"]["file_sha256"],
        "delivery_order": snapshots["deliveryOrder"],
    }
assert len(results) == 3
(root / "summary.json").write_text(json.dumps(results, indent=2) + "\n")
