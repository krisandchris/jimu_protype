"""Host composition for an operator-installed registry shared with the CLI."""

import os

from fastapi import FastAPI

from jimu.api.app import create_app

from .deployment_cli import _registry


def factory() -> FastAPI:
    installation = os.getenv("JIMU_REGISTRY_FACTORY")
    return create_app(_registry(installation) if installation else None)
