"""Machine-checked vectors from the approved M3.1 decisions and archive invariants."""

import asyncio
import json
import re
from pathlib import Path

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from jimu import contracts
from jimu.contracts import ImageExecutionArchive, ZeroTaskReconciliationRecord
from jimu.contracts.canonical import digest
from jimu.contracts.verify_schemas import M3_1_REQUIRED_SCHEMAS
from tests.runtime.graph_host import Host


def signed_vectors():
    text = (
        Path(__file__).resolve().parents[2] / "docs/contracts/DECISIONS_M3_1.md"
    ).read_text()
    blocks = [
        json.loads(b) for b in re.findall(r"```json\n(.*?)\n```", text, flags=re.S)
    ]
    record = next(
        x
        for x in blocks
        if isinstance(x, dict) and x.get("kind") == "zero_task_reconciliation"
    )
    projection = next(
        x for x in blocks if isinstance(x, list) and x[0] == "M3.1/image-plan/1"
    )
    return record, projection


def test_b11_approved_zero_task_vector_and_schema_inventory():
    data, vector = signed_vectors()
    proof = ZeroTaskReconciliationRecord.model_validate_json(json.dumps(data))
    assert proof.plan_digest == digest(vector)
    assert proof.model_dump() == data and len(data) == 16
    assert (
        ZeroTaskReconciliationRecord.model_validate_json(proof.model_dump_json())
        == proof
    )
    for name in M3_1_REQUIRED_SCHEMAS:
        cls = getattr(contracts, name.rsplit(".", 1)[1])
        schema = TypeAdapter(cls).json_schema()
        if isinstance(cls, type) and issubclass(cls, BaseModel):
            assert name == cls.__module__ + "." + cls.__name__
            assert schema["additionalProperties"] is False
        else:
            assert "oneOf" in schema or "enum" in schema or "anyOf" in schema


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("attempt_index", False),
        ("provider_called", 0),
        ("retry_exhausted", 0),
        ("active_evaluation_count", 0),
        ("final_attempt_id", "fake"),
        ("expected_task_ids", ["real"]),
    ],
)
def test_x04_zero_task_constants_are_strict_on_json_readback(key, value):
    rec, _ = signed_vectors()
    with pytest.raises(ValidationError):
        ZeroTaskReconciliationRecord.model_validate_json(json.dumps(rec | {key: value}))


@pytest.mark.parametrize(
    "defect",
    [
        "foreign_fact",
        "wrong_run",
        "duplicate_outcome",
        "foreign_attempt",
        "unissued_index",
    ],
)
def test_b08_archive_rejects_foreign_or_ambiguous_execution_sources(defect):
    h = Host()
    arc = asyncio.run(h.run()).archive
    payload = arc.model_dump()
    entry = payload["n05"]["entries"][0]
    if defect == "foreign_fact":
        entry["facts"][0]["fact_ref"]["image_execution_id"] = "other"
    elif defect == "wrong_run":
        entry["outcome"]["tool_run_id"] = entry["facts"][0]["tool_run_id"] = "wrong-run"
    elif defect == "duplicate_outcome":
        payload["n05"]["entries"].append(entry)
    elif defect == "foreign_attempt":
        payload["n04"]["attempts"][-1]["deployment_digest"] = digest("foreign")
    else:
        payload["n06"]["outcomes"].pop()
    with pytest.raises(ValidationError):
        ImageExecutionArchive.model_validate_json(json.dumps(payload))
