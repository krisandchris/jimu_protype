"""Engineering locks and image policy for a deployment bundle (D05 §11)."""

from typing import Annotated, Literal, Self, TypeAlias

from pydantic import (
    ConfigDict,
    Field,
    PositiveInt,
    TypeAdapter,
    field_validator,
    model_validator,
)

from ._bundle_values import _BundleModel
from .base import AssetVersionRef, FiniteScore, require_unique_keys
from .canonical import digest
from .snapshot_values import Digest, Identifier

_Resolution: TypeAlias = Annotated[list[PositiveInt], Field(min_length=2, max_length=2)]
_BlurRange: TypeAlias = Annotated[list[int | float], Field(min_length=2, max_length=2)]
_DIGEST = TypeAdapter(Digest)


class ImageQualityPolicy(_BundleModel):
    policy_version: Identifier
    degraded_action: Literal["continue", "reject"]
    minimum_resolution: _Resolution | None
    minimum_usable_area_ratio: FiniteScore | None
    allowed_blur_range: _BlurRange | None
    allowed_occlusion_ratio: FiniteScore | None
    content_hash: Digest

    @model_validator(mode="after")
    def validate_policy(self) -> Self:
        if (
            self.allowed_blur_range
            and self.allowed_blur_range[0] > self.allowed_blur_range[1]
        ):
            raise ValueError("inverted blur range")
        if self.content_hash != digest(self.model_dump(exclude={"content_hash"})):
            raise ValueError("image quality policy content hash mismatch")
        return self


class BundleSceneHook(_BundleModel):
    hook_id: Identifier
    hook_version: Identifier
    scope: Literal["frame", "scene"]
    execution_ref: Identifier
    required: bool


class BundleEngineeringManifest(_BundleModel):
    model_config = ConfigDict(protected_namespaces=("model_validate", "model_dump"))
    model_binding_refs: list[AssetVersionRef] = Field(min_length=1)
    renderer_refs: list[AssetVersionRef] = Field(min_length=1)
    adapter_refs: list[AssetVersionRef] = Field(min_length=1)
    image_quality_policy: ImageQualityPolicy
    scene_hooks: list[BundleSceneHook]

    @field_validator("model_binding_refs", "renderer_refs", "adapter_refs")
    @classmethod
    def order_revisions(cls, refs: list[AssetVersionRef]) -> list[AssetVersionRef]:
        require_unique_keys((r.asset_id for r in refs), "engineering revision")
        for ref in refs:
            _DIGEST.validate_python(ref.content_hash)
        return sorted(refs, key=lambda r: r.asset_id)

    @field_validator("scene_hooks")
    @classmethod
    def order_hooks(cls, hooks: list[BundleSceneHook]) -> list[BundleSceneHook]:
        require_unique_keys((h.hook_id for h in hooks), "scene hook")
        return sorted(hooks, key=lambda h: h.hook_id)
