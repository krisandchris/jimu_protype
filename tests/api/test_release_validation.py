"""Exercise the public ASGI route with the same inputs as the release gate."""

import asyncio

import httpx
import pytest

from jimu.api.app import app
from jimu.control_plane import validate_declarative_snapshot
from tests.control_plane.samples import sample_snapshot


def post(body: object) -> httpx.Response:
    async def request() -> httpx.Response:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            return await client.post("/api/v1/releases/validate", json=body)

    return asyncio.run(request())


@pytest.mark.parametrize("source", ["valid", "malformed", "duplicate"])
def test_public_gate_preserves_snapshot_and_issues(source: str) -> None:
    original = sample_snapshot().model_dump_json() if source == "valid" else {
        "malformed": "{",
        "duplicate": '{"assets":[],"assets":[]}',
    }[source]
    expected = validate_declarative_snapshot(original, read_version=1)
    assert bool(expected.issues) == (source != "valid")
    response = post({"snapshot_json": original})
    assert response.status_code == 200
    assert response.json() == expected.model_dump(mode="json")


def test_request_envelope_is_required() -> None:
    assert post({"assets": []}).status_code == 422
