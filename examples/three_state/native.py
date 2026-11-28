"""Reuse the approved example installation in the public CLI processes."""

import argparse
import json
import os
import sys
from contextlib import ExitStack, contextmanager, redirect_stdout
from pathlib import Path
from types import SimpleNamespace

from examples.m3_2_mask.scene import mask_approval, mask_release
from examples.m3_2_parking.create_release import parking_release_v2, parking_selection
from examples.m3_2_parking.grounding_profile import grounding_profile, parking_grounding
from examples.m3_2_parking.run_trial import install_scene
from jimu.contracts import CompiledBundle
from jimu.contracts.canonical import canonical_bytes
from jimu.contracts.object_matching import MATCH_VERSION
from jimu_host.deployment_registry import BuildConfiguration, DeploymentApproval
from jimu_host.physical import PhysicalArchive
from jimu_host.stage1_trigger import PARKING_APPROVAL

EXAMPLES = Path(__file__).resolve().parents[1]
ENDPOINT = "http://192.168.32.6:8029/v1/chat/completions"


def scene(name):
    if name == "mask":
        release, selection = mask_release()
        folder = EXAMPLES / "m3_2_mask"
        images = json.loads((folder / "reference/images.json").read_bytes())
        return (
            release,
            selection,
            grounding_profile(selection.bindings[0].subject_ref, ["person"], []),
            mask_approval(),
            {row["digest"]: row["image_ref"] for row in images},
            "mask-visual-four-native",
        )
    if name == "parking":
        release = parking_release_v2()
        selection = parking_selection(release)
        folder = EXAMPLES / "m3_2_parking"
        reference = json.loads(
            (folder / "reference/parking_observations.json").read_bytes()
        )
        return (
            release,
            selection,
            parking_grounding(selection.bindings[0].subject_ref),
            PARKING_APPROVAL,
            {
                "sha256:" + reference["image_sha256"]: "test/parking.png",
            },
            "parking-four-native",
        )
    raise ValueError(f"unknown scene {name}")


def parameters():
    return json.loads(Path(os.environ["JIMU_THREE_STATE_INSTALL"]).read_bytes())


def open_install(stack, parameters, physical, bundle=None):
    release, selection, scope, approval, images, registry_id = scene(
        parameters["scene"]
    )
    args = SimpleNamespace(
        **{key: Path(value) for key, value in parameters["paths"].items()},
        endpoint=ENDPOINT,
        n02_mode="subject",
        n06_protocol=MATCH_VERSION,
    )
    with redirect_stdout(sys.stderr):
        installed = install_scene(
            args,
            stack,
            release,
            selection,
            scope,
            approval,
            approved_images=images,
            registry_id=registry_id,
            store=physical,
            bundle=bundle,
        )
    if bundle is not None:
        lock = Path(parameters["output"]) / "engineering.json"
        if installed[1] != BuildConfiguration.model_validate_json(lock.read_bytes()):
            raise ValueError("installed engineering identities differ from the input")
    return installed


def prepare(settings):
    """Capture prospective engineering locks from the attested sample installation."""
    output = Path(settings["output"])
    with ExitStack() as resources:
        release, config, bundle, _ = open_install(
            resources, settings, PhysicalArchive(output / "attestation")
        )
    approval = DeploymentApproval(
        expected_bundle_digest=bundle.bundle_digest, policy_lock=bundle.policy_lock
    )
    for name, value in (
        ("assets", release.assets),
        ("release", release.release),
        ("engineering", config),
        ("approval", approval),
    ):
        (output / (name + ".json")).write_bytes(canonical_bytes(value))


def registry():
    settings = parameters()
    output = Path(settings["output"])
    bundle = CompiledBundle.model_validate_json((output / "bundle.json").read_bytes())
    with ExitStack() as stack:
        # Binding consumes the installed descriptions. Workers can close before bind.
        return open_install(
            stack, settings, PhysicalArchive(output / "binding-attestation"), bundle
        )[3]


@contextmanager
def installer(bundle, physical, image):
    settings = parameters()
    approved = scene(settings["scene"])[4]
    if approved.get(image.image_input_digest) != image.image_ref:
        raise ValueError("execution image is outside the approved scene")
    with ExitStack() as stack:
        yield open_install(stack, settings, physical, bundle)[3]


def main():
    parser = argparse.ArgumentParser(description="Prepare locked live inputs")
    parser.add_argument("--output", required=True, type=Path)
    for name in (
        "stage1",
        "ground-source",
        "ground-base",
        "ground-weights",
        "ground-python",
    ):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--raster-python", type=Path, default=Path("/usr/bin/python3"))
    args = parser.parse_args()
    output = args.output.absolute()
    output.mkdir(mode=0o700)
    paths = {
        key: str(path.absolute()) for key, path in vars(args).items() if key != "output"
    }
    for name in ("mask", "parking"):
        root = output / name
        root.mkdir()
        settings = dict(
            scene=name, output=str(root), paths=paths | {"output": str(root)}
        )
        (root / "install.json").write_bytes(canonical_bytes(settings))
        prepare(settings)
    print(output)


if __name__ == "__main__":
    main()
