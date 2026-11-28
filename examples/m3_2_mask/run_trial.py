"""Run the registered synthetic person-mask visual scene on the four installed nodes."""

import asyncio
import json
from contextlib import ExitStack
from pathlib import Path

from examples.m3_2_parking.grounding_profile import grounding_profile
from examples.m3_2_parking.run_trial import parse_args, run_scene

from .scene import mask_approval, mask_release


async def run(args, stack):
    release, selection = mask_release()
    scope = grounding_profile(selection.bindings[0].subject_ref, ["person"], [])
    registered = json.loads(
        (Path(__file__).parent / "reference/images.json").read_bytes()
    )
    await run_scene(
        args,
        stack,
        release,
        selection,
        scope,
        mask_approval(),
        approved_images={r["digest"]: r["image_ref"] for r in registered},
        archive_prefix="person-mask-visual/",
        registry_id="mask-visual-four-native",
    )


def main():
    args = parse_args(__doc__)
    with ExitStack() as stack:
        asyncio.run(run(args, stack))


if __name__ == "__main__":
    main()
