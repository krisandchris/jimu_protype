"""Resolve the advertised service and the local N04 installation before binding."""

from pathlib import Path

from pydantic import ConfigDict, PositiveInt

from jimu.contracts import AssetVersionRef, NodeAdapterBinding
from jimu.contracts.canonical import digest
from jimu.contracts.snapshot_values import CanonicalSnapshotModel, Identifier
from jimu.runtime.adapters import InstalledSlot

from .observation_renderer import ObservationRenderer
from .physical import byte_digest, read_object
from .vllm_observation import ChatEndpoint, VllmObservationAdapter


def approved_observation_endpoint(url: str) -> ChatEndpoint:
    """Resolve the explicitly approved M3.2 live destination, before discovery."""
    if url != "http://192.168.32.6:8029/v1/chat/completions":
        raise ValueError("N04 endpoint outside the approved deployment")
    return ChatEndpoint(url, 90)


class AdvertisedModel(CanonicalSnapshotModel):
    model_config = ConfigDict(protected_namespaces=("model_validate", "model_dump"))
    service_version: Identifier
    model_id: Identifier
    model_root: Identifier
    context_tokens: PositiveInt

    @property
    def ref(self) -> AssetVersionRef:
        return AssetVersionRef(
            asset_id=self.model_id,
            version=self.service_version,
            content_hash=digest(self),
        )

    @classmethod
    def from_discovery(
        cls, version: bytes, listing: bytes, model: str
    ) -> "AdvertisedModel":
        service = read_object(version)
        served = read_object(listing)
        matches = [
            e for e in served["data"] if e["id"] == model and e["object"] == "model"
        ]
        if len(matches) != 1:
            raise ValueError("expected one advertised model matching the renderer")
        return cls.model_validate(
            {
                "service_version": service["version"],
                "model_id": matches[0]["id"],
                "model_root": matches[0]["root"],
                "context_tokens": matches[0]["max_model_len"],
            }
        )


def install_live_observation(
    renderer: ObservationRenderer,
    endpoint: ChatEndpoint,
    *,
    expected_model: AssetVersionRef,
) -> InstalledSlot:
    """Discover and attest the live service identity advertised by its metadata API."""
    version, models = endpoint.discovery()
    renderer.archive.put(version)
    renderer.archive.put(models)
    served = AdvertisedModel.from_discovery(version, models, renderer.settings.model)
    if served.ref != expected_model:
        raise ValueError("vLLM advertised model differs from expected deployment lock")
    root = Path(__file__).parent
    adapter_ref = AssetVersionRef(
        asset_id="n04-vllm-host",
        version="1",
        content_hash=digest(
            [
                byte_digest((root / name).read_bytes())
                for name in ("physical.py", "vllm_observation.py", "installation.py")
            ]
        ),
    )
    implementation = AssetVersionRef(
        asset_id="n04-live-double-png",
        version="1",
        content_hash=digest(
            [
                "live",
                endpoint.url,
                endpoint.timeout_seconds,
                adapter_ref,
                renderer.revision,
                served.ref,
            ]
        ),
    )
    descriptor = NodeAdapterBinding(
        stage="n04",
        slot_id="n04",
        io_version="M3.1/1",
        adapter_ref=adapter_ref,
        implementation_ref=implementation,
        renderer_ref=renderer.revision,
        model_binding_ref=served.ref,
    )
    return InstalledSlot(
        descriptor, VllmObservationAdapter(renderer, endpoint), renderer
    )
