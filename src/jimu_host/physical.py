"""Content-addressed physical requests and responses, outside inference provenance."""

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from jimu.contracts import AssetVersionRef, PendingCallKey
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.snapshot_values import CanonicalSnapshotModel, Digest


def byte_digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def read_object(raw: bytes | str) -> dict[str, Any]:
    """Decode a physical JSON object and reject duplicates at every level."""

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate provider envelope member")
            result[key] = value
        return result

    def nonfinite(value: str) -> None:
        raise ValueError("nonfinite provider number " + value)

    value = json.loads(raw, object_pairs_hook=unique, parse_constant=nonfinite)
    if not isinstance(value, dict):
        raise ValueError("expected a physical JSON object")
    return value


class PhysicalExchange(CanonicalSnapshotModel):
    """The transport outcome of one sealed dispatch, recorded without credentials."""

    origin: Literal["live", "offline_sample", "replay"]
    key: PendingCallKey
    renderer_digest: Digest
    request_digest: Digest
    attachment_digests: list[Digest]
    request_bytes: int = Field(ge=0)
    outcome: Literal["response", "timeout", "unavailable"]
    http_status: int | None = Field(default=None, ge=100, le=599)
    response_digest: Digest | None = None

    @model_validator(mode="after")
    def check_response(self) -> Self:
        if self.outcome == "response":
            if self.http_status is None or self.response_digest is None:
                raise ValueError("HTTP response needs status and original bytes")
        elif self.http_status is not None or self.response_digest is not None:
            raise ValueError("transport failure has no HTTP response")
        return self


class ObservationEncoding(CanonicalSnapshotModel):
    logical_request_digest: Digest
    renderer_ref: AssetVersionRef
    source_image: Digest
    som_svg: Digest
    marked_png: Digest
    request_digest: Digest
    request_bytes: int = Field(gt=0)
    attachment_bytes: list[int] = Field(min_length=2, max_length=2)


class LocalModelExchange(CanonicalSnapshotModel):
    origin: Literal["live", "offline_sample"]
    key: PendingCallKey
    request_digest: Digest
    response_digest: Digest | None
    interpretation_digest: Digest


class PhysicalArchive:
    """Write-once dispatch rows and blobs published with atomic links."""

    def __init__(self, root: Path) -> None:
        self.root = root
        for name in ("blobs", "dispatches", "encodings", "native"):
            (root / name).mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _write_once(path: Path, data: bytes) -> None:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            temp_path = Path(tmp.name)
            try:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
                try:
                    os.link(temp_path, path)
                except FileExistsError:
                    if path.read_bytes() != data:
                        raise ValueError("physical archive conflict") from None
            finally:
                temp_path.unlink(missing_ok=True)

    def put(self, data: bytes) -> str:
        ref = byte_digest(data)
        self._write_once(self.root / "blobs" / ref[7:], data)
        return ref

    def read(self, ref: str) -> bytes:
        # Only accept content addresses, including when used directly by a caller.
        if (
            len(ref) != 71
            or not ref.startswith("sha256:")
            or any(c not in "0123456789abcdef" for c in ref[7:])
        ):
            raise ValueError("invalid physical blob reference")
        data = (self.root / "blobs" / ref[7:]).read_bytes()
        if byte_digest(data) != ref:
            raise ValueError("physical blob digest mismatch")
        return data

    def _check(self, row: PhysicalExchange) -> None:
        if len(self.read(row.request_digest)) != row.request_bytes:
            raise ValueError("physical request length mismatch")
        for ref in row.attachment_digests:
            self.read(ref)
        if row.response_digest is not None:
            self.read(row.response_digest)

    def save_encoding(self, encoding: ObservationEncoding) -> None:
        name = digest([encoding.logical_request_digest, encoding.renderer_ref])[7:]
        self._write_once(self.root / "encodings" / name, canonical_bytes(encoding))

    def record_local(self, row: LocalModelExchange) -> None:
        self.read(row.request_digest)
        self.read(row.interpretation_digest)
        if row.response_digest:
            self.read(row.response_digest)
        name = digest(row.key)[7:]
        self._write_once(self.root / "native" / name, canonical_bytes(row))

    def encoding(self, logical: str, renderer: AssetVersionRef) -> ObservationEncoding:
        name = digest([logical, renderer])[7:]
        raw = (self.root / "encodings" / name).read_bytes()
        row = ObservationEncoding.model_validate_json(raw)
        if row.logical_request_digest != logical or row.renderer_ref != renderer:
            raise ValueError(
                "physical encoding belongs to a different renderer/request"
            )
        return row

    def record(self, row: PhysicalExchange) -> None:
        self._check(row)
        path = self.root / "dispatches" / digest(row.key)[7:]
        self._write_once(path, canonical_bytes(row))

    def lookup(self, key: PendingCallKey) -> PhysicalExchange:
        row = self.lookup_receipt(key)
        self._check(row)
        return row

    def lookup_receipt(self, key: PendingCallKey) -> PhysicalExchange:
        """Verify dispatch identity even when individual blobs are unavailable."""
        path = self.root / "dispatches" / digest(key)[7:]
        row = PhysicalExchange.model_validate_json(path.read_bytes())
        if row.key != key:
            raise ValueError("recorded physical dispatch identity mismatch")
        return row
