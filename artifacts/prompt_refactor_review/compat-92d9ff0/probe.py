"""Exercise the public ASGI preview on a fresh asset database."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from examples.m3_2_mask.scene import mask_release
from jimu.api.app import app
from jimu.control_plane import AssetLibrary


def probe():
    replies = {}
    with TemporaryDirectory(prefix="jimu-preview-probe-") as tmp:
        path = Path(tmp) / "assets.sqlite"
        library = AssetLibrary(path)
        snapshot = mask_release()[0]
        library.import_json(json.dumps([a.model_dump() for a in snapshot.assets]))
        library.publish_json(snapshot.release.model_dump_json())
        question = next(
            a for a in library.capability_catalog() if a.asset_type == "question"
        )
        original_ref = question.asset_ref.model_dump()
        os.environ["JIMU_ASSET_DB"] = str(path)
        with TestClient(app) as client:
            draft_response = client.post(
                "/api/v1/capabilities/change",
                json={
                    "expected": question.model_dump(mode="json"),
                    "action": "derive",
                    "version": "compat-probe",
                },
            )
            assert draft_response.status_code == 200, draft_response.text
            draft = draft_response.json()
            ref = original_ref | {
                "version": draft["version"],
                "content_hash": draft["content_hash"],
            }

            def preview(case, body, expected):
                response = client.post(
                    "/api/v1/capabilities/observation-preview", json=body
                )
                assert response.status_code == expected, response.text
                replies[case] = {"status": response.status_code, "body": response.text}
                return response.json()

            baseline = preview("baseline", {"ref": ref}, 200)
            field = {
                "field_key": "visibility",
                "name": "观察",
                "data_type": {"kind": "enum", "values": ['含"引号"', "换行\n复核😀"]},
                "required": True,
                "unknown_allowed": False,
                "description": "按当前视野观察",
            }
            alpha = {
                "field_key": "alpha",
                "name": "附加观察",
                "data_type": {"kind": "boolean"},
                "required": False,
            }
            fields = [field, alpha]
            prompt = {"task": "先检查可见区域。"}
            valid_body = {"ref": ref, "draft_fields": fields, "draft_prompt": prompt}
            valid = preview("valid_overlay", valid_body, 200)
            assert valid["contract"] == baseline["contract"]
            assert valid["working_copy"]["baseline_ref"] == ref
            assert valid["working_copy"]["structured_prompt"] == prompt
            assert [
                field["field_key"] for field in valid["working_copy"]["output_fields"]
            ] == [
                "visibility",
                "alpha",
            ]
            assert field["data_type"]["values"][1] in valid["snippet"]["text"]
            detail = preview(
                "duplicates",
                valid_body | {"draft_fields": [field, alpha, field, alpha]},
                422,
            )["detail"]
            assert detail.index("duplicate question field: alpha") < detail.index(
                "duplicate question field: visibility"
            )
            preview("empty_fields", valid_body | {"draft_fields": []}, 422)
            invalid = field | {
                "data_type": {"kind": "enum", "values": ["同值", "同值"]}
            }
            preview("duplicate_enum", valid_body | {"draft_fields": [invalid]}, 422)
            preview(
                "published_overlay",
                valid_body | {"ref": original_ref, "draft_fields": [field, field]},
                409,
            )
            wrong = ref | {"content_hash": "sha256:" + "0" * 64}
            preview("invalid_exact_ref", valid_body | {"ref": wrong}, 422)
            assert preview("baseline_readback", {"ref": ref}, 200) == baseline

    print(json.dumps(replies, ensure_ascii=False, sort_keys=True, indent=2))


if __name__ == "__main__":
    probe()
