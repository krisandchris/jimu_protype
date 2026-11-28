"""Controlled installation for binding tests, with a marker for any dispatch."""

import os
from dataclasses import dataclass
from pathlib import Path

from jimu.contracts import AssetVersionRef
from jimu.runtime.adapters import AdapterRegistry, InstalledSlot
from jimu.runtime.conditions import ConditionEvaluator
from jimu_host.deployment_registry import BuildConfiguration

INPUTS = Path(__file__).parent / "deployment_inputs"


@dataclass(frozen=True)
class Spy:
    revision: AssetVersionRef | None = None

    def _mark(self, _request):
        with Path(os.environ["JIMU_TEST_DISPATCH_LOG"]).open("a") as log:
            log.write("unexpected dispatch\n")
        raise AssertionError("binding must not dispatch inference")

    def render(self, request):
        self._mark(request)

    async def assess(self, request):
        self._mark(request)

    select = ground = observe = invoke = assess


def _install(*, bad_renderer=False):
    # The registry is pinned to this fixed fixture, independently of the ledger
    # or the desired configuration passed to the build process.
    config = BuildConfiguration.model_validate_json(
        (INPUTS / "mask.engineering.json").read_bytes()
    )
    slots = []
    for descriptor in config.graph_settings.bindings:
        renderer = Spy(descriptor.renderer_ref) if descriptor.renderer_ref else None
        if bad_renderer and descriptor.stage == "n04":
            renderer = Spy(descriptor.adapter_ref)
        adapter = ConditionEvaluator() if descriptor.stage == "condition" else Spy()
        slots.append(InstalledSlot(descriptor, adapter, renderer))
    return AdapterRegistry("controlled-bind-fixture", "1", reversed(slots))


def installed():
    return _install()


def wrong_renderer():
    return _install(bad_renderer=True)
