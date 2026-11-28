"""Reviewed grounding subject, aliases, full native weights and parser revision."""

from jimu.contracts import AssetVersionRef
from jimu_host.grounding import ParkingGroundingProfile


def parking_grounding(subject: AssetVersionRef) -> ParkingGroundingProfile:
    return grounding_profile(
        subject, ["bicycle", "electric bicycle"], [["bicycle", "electric bicycle"]]
    )


def grounding_profile(
    subject: AssetVersionRef, terms: list[str], aliases: list[list[str]]
) -> ParkingGroundingProfile:
    """Lock the same native GAM weights, decoder, coordinates and parser."""
    return ParkingGroundingProfile(
        subject_ref=subject,
        target_kind="OBJECT",
        terms=terms,
        alias_groups=aliases,
        model_ref=AssetVersionRef(
            asset_id="GroundAnything-DLM",
            version="bf16",
            content_hash="sha256:3cf09355cde8cf4877cdc76e0a72301d572c1d6263b2831f8a03368285bb65e2",
        ),
        parser_ref=AssetVersionRef(
            asset_id="grounding_anything.protocol",
            version="7791c0e0cf0236191bd868df9551c856c9b1b8f7",
            content_hash="sha256:5d1aff73c4a0accd7374404223b56f4a4ea8253dc1f4a9bbce79f2f043ba3dd8",
        ),
        identity_version="exact-grid-alias/1",
        coordinates="gam-0-999-xyxy/(999)*(size-1)",
        decoder="speculative",
        max_tokens=4096,
        temperature=0,
    )
