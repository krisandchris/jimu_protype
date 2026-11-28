"""Emit a complete offline replay for comparison across interpreters and hash seeds."""

import asyncio
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from examples.m3_2_parking.create_release import parking_release_v2, parking_selection
from jimu.contracts.canonical import canonical_bytes
from jimu_host.vllm_observation import OfflineChatSample
from tests.host.test_grounding_projection import capture, projected
from tests.host.test_parking_observation import SAMPLE, parking_host


def main():
    with TemporaryDirectory() as temp:
        root = Path(temp)
        release = parking_release_v2()
        rows, traces = projected(root / "native", capture())
        h, renderer = parking_host(
            root / "graph", OfflineChatSample(200, SAMPLE.read_bytes())
        )
        result = asyncio.run(h.run())
        (entry,) = (renderer.archive.root / "dispatches").iterdir()
        sys.stdout.buffer.write(
            canonical_bytes(
                {
                    "origin": "offline_sample",
                    "graph": result,
                    "scene": release,
                    "selection": parking_selection(release),
                    "catalog": rows,
                    "traces": traces,
                    "physical": json.loads(entry.read_bytes()),
                }
            )
        )


if __name__ == "__main__":
    main()
