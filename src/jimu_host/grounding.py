"""Locked GAM-to-grounding projection for one published parking subject."""

import base64
import importlib.util
import struct
import sys
from pathlib import Path
from typing import Literal, Self

from pydantic import ConfigDict, Field, model_validator

from jimu.contracts import (
    AssetVersionRef,
    GroundingCandidateRow,
    GroundingCandidates,
    LogicalNodeRequest,
    RenderedRequest,
)
from jimu.contracts.adapter_io import GroundingInput
from jimu.contracts.base import require_unique, revalidate
from jimu.contracts.canonical import canonical_bytes, digest
from jimu.contracts.snapshot_values import CanonicalSnapshotModel, Identifier

from .physical import PhysicalArchive, byte_digest

GroundingPromptVersion = Literal["1", "2"]


class ParkingGroundingProfile(CanonicalSnapshotModel):
    model_config = ConfigDict(protected_namespaces=("model_validate", "model_dump"))
    subject_ref: AssetVersionRef
    target_kind: Literal["OBJECT"]
    terms: list[Identifier] = Field(min_length=1)
    alias_groups: list[list[Identifier]]
    model_ref: AssetVersionRef
    parser_ref: AssetVersionRef
    identity_version: Literal["exact-grid-alias/1"]
    coordinates: Literal["gam-0-999-xyxy/(999)*(size-1)"]
    decoder: Literal["speculative"]
    max_tokens: Literal[4096]
    temperature: Literal[0]

    @model_validator(mode="after")
    def validate_aliases(self) -> Self:
        require_unique(self.terms, "GAM term")
        members = [t for group in self.alias_groups for t in group]
        require_unique(members, "alias membership")
        if not set(members) <= set(self.terms) or any(
            len(g) < 2 for g in self.alias_groups
        ):
            raise ValueError("invalid co-referent label group")
        return self

    def check_request(self, body: GroundingInput) -> None:
        rows = [g for g in body.profiles if g.subject_ref == self.subject_ref]
        subjects = {s for match in body.matched.matches for s in match.subject_refs}
        if (
            subjects != {self.subject_ref}
            or len(rows) != 1
            or ParkingGroundingProfile.model_validate(rows[0].profile) != self
        ):
            raise ValueError("grounding subject/profile revision mismatch")


class GAMBlock(CanonicalSnapshotModel):
    phrase: str
    coordinates: list[list[int]] | None


class GroundingCodec:
    def __init__(
        self,
        profile: ParkingGroundingProfile,
        protocol_file: Path,
        *,
        prompt_version: GroundingPromptVersion = "1",
    ) -> None:
        self.profile = revalidate(ParkingGroundingProfile, profile)
        if prompt_version not in ("1", "2"):
            raise ValueError("unknown GAM prompt version")
        if prompt_version == "2" and any(
            "," in term or not term or term != term.strip()
            for term in self.profile.terms
        ):
            raise ValueError(
                "comma-separated GAM terms require nonblank phrases without commas"
            )
        parser_bytes = protocol_file.read_bytes()
        if byte_digest(parser_bytes) != self.profile.parser_ref.content_hash:
            raise ValueError("GAM parser revision mismatch")
        # Load the verified bytes of the dependency-free grammar.
        name = "jimu_host_gam_" + byte_digest(parser_bytes)[7:]
        spec = importlib.util.spec_from_file_location(name, protocol_file)
        if not spec:
            raise ValueError("invalid GAM parser file")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        exec(compile(parser_bytes, str(protocol_file), "exec"), module.__dict__)
        self.protocol = module
        self._revision = AssetVersionRef(
            asset_id="n03-gam-renderer",
            version=prompt_version,
            content_hash=digest([profile, byte_digest(Path(__file__).read_bytes())]),
        )

    @property
    def revision(self) -> AssetVersionRef:
        return self._revision

    def render(self, request: LogicalNodeRequest) -> RenderedRequest:
        req = revalidate(LogicalNodeRequest, request)
        p = self.profile
        if not isinstance(req.payload, GroundingInput):
            raise ValueError("GAM needs an issued grounding request")
        p.check_request(req.payload)
        if self.revision.version == "2":
            prompt = ", ".join(p.terms)
        else:
            prompt = self.protocol.build_dense_bbox_prompt(p.terms)
        raw = {
            "image_digest": req.image.image_input_digest,
            "image_base64": req.image.content_base64,
            "prompt": prompt,
            "model": p.model_ref,
            "decoder": p.decoder,
            "max_tokens": p.max_tokens,
            "temperature": p.temperature,
            "skip_special_tokens": False,
            "spaces_between_special_tokens": False,
        }
        return RenderedRequest(
            logical_request_digest=digest(req),
            renderer_ref=self.revision,
            text=canonical_bytes(raw).decode(),
        )

    def parse(self, raw: str, finish: str) -> list[GAMBlock]:
        if finish != "stop":
            raise ValueError("incomplete GAM output: " + finish)
        entries = self.protocol.parse_answer(raw, task="bbox", require_canonical=True)
        return [
            GAMBlock(
                phrase=e.phrase,
                coordinates=(
                    [list(row) for row in e.coordinates]
                    if e.coordinates is not None
                    else None
                ),
            )
            for e in entries
        ]


def project_candidates(
    profile: ParkingGroundingProfile,
    blocks: list[GAMBlock],
    *,
    image_id: str,
    size: tuple[int, int],
    call_ref: str,
    response_ref: str,
    archive: PhysicalArchive,
) -> GroundingCandidates:
    profile = revalidate(ParkingGroundingProfile, profile)
    blocks = [revalidate(GAMBlock, row) for row in blocks]
    require_unique((b.phrase for b in blocks), "returned GAM term")
    if set(b.phrase for b in blocks) != set(profile.terms) or min(size) <= 1:
        raise ValueError("GAM block coverage or original dimensions mismatch")
    buckets = {term: tuple(group) for group in profile.alias_groups for term in group}
    boxes: dict[tuple[tuple[str, ...], tuple[int, ...]], list[dict[str, object]]] = {}
    for block_index, b in enumerate(blocks):
        seen = set()
        for box_index, coords in enumerate(b.coordinates or []):
            grid = tuple(coords)
            if (
                len(grid) != 4
                or any(type(v) is not int for v in grid)
                or not (0 <= grid[0] < grid[2] <= 999 and 0 <= grid[1] < grid[3] <= 999)
            ):
                raise ValueError("invalid GAM integer box")
            if grid in seen:
                raise ValueError("ambiguous duplicate box within one term")
            seen.add(grid)
            key = (buckets.get(b.phrase, (b.phrase,)), grid)
            boxes.setdefault(key, []).append(
                {
                    "term": b.phrase,
                    "block_index": block_index,
                    "box_index": box_index,
                    "grid": list(grid),
                }
            )
    rows = []
    for (group, grid), sources in sorted(boxes.items()):
        xyxy = [v / 999 * (size[i % 2] - 1) for i, v in enumerate(grid)]
        identity = digest(
            [
                profile.identity_version,
                image_id,
                call_ref,
                profile.subject_ref,
                list(group),
                list(grid),
            ]
        )
        trace = {
            "image": image_id,
            "subject_ref": profile.subject_ref,
            "call_ref": call_ref,
            "response_ref": response_ref,
            "profile": digest(profile),
            "inputs": sources,
            "original_size": list(size),
            "xyxy": xyxy,
        }
        rows.append(
            GroundingCandidateRow(
                target_instance_id="GAM:" + identity,
                target_kind="OBJECT",
                subject_ref=profile.subject_ref,
                bbox=xyxy,
                member_target_ids=[],
                visual_anchor="region:" + identity,
                source_ref=archive.put(canonical_bytes(trace)),
            )
        )
    return GroundingCandidates(image_execution_id=image_id, rows=rows)


def original_size(content_base64: str) -> tuple[int, int]:
    data = base64.b64decode(content_base64, validate=True)
    if data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" or len(data) < 24:
        raise ValueError("expected the original PNG")
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)
