"""Read-only release validation using the same gate as local callers."""

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field

from jimu.control_plane import PublicationReadV1, validate_declarative_snapshot


class SnapshotCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_json: str = Field(description="Original declaration snapshot JSON text.")


app = FastAPI(title="JIMU Workbench", version="1.0.0")


@app.post("/api/v1/releases/validate", operation_id="validateRelease")
def validate_release(body: SnapshotCheck) -> PublicationReadV1:
    # Preserve duplicate keys for the existing declaration reader to diagnose.
    return validate_declarative_snapshot(body.snapshot_json, read_version=1)
