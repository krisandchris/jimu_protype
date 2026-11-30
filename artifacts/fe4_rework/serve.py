"""Seed the controlled FE-4 fixture and start the public workbench host factory."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from artifacts.fe4_review import serve

run = serve.uvicorn.run


def public_factory(_application, **options):
    return run("jimu_host.workbench_app:factory", factory=True, **options)


if __name__ == "__main__":
    serve.uvicorn.run = public_factory
    serve.main()
