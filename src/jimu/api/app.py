"""ASGI entry point for the workbench; installations are injected by the host."""

from sqlite3 import OperationalError

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from jimu.control_plane import PublicationReadV1, validate_declarative_snapshot
from jimu.runtime.adapters import AdapterRegistry

from .capabilities import router as capability_router
from .evaluations import router as evaluation_router
from .feedback import router as operations_router
from .inspection import router as inspection_router
from .scenes import router as scene_router
from .workbench import installed_registry, router


class SnapshotCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_json: str = Field(description="Original declaration snapshot JSON text.")


compatibility = APIRouter()


@compatibility.post("/api/v1/releases/validate", operation_id="validateRelease")
def validate_release(body: SnapshotCheck) -> PublicationReadV1:
    return validate_declarative_snapshot(body.snapshot_json, read_version=1)


async def invalid_input(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "detail": [
                {
                    "type": getattr(exc, "code", "invalid_workbench_input"),
                    "loc": ["body"],
                    "msg": str(exc),
                }
            ]
        },
    )


async def storage_unavailable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503, content={"detail": "workbench_storage_unavailable"}
    )


def create_app(registry: AdapterRegistry | None = None) -> FastAPI:
    application = FastAPI(title="JIMU Workbench", version="1.1.0")
    application.include_router(compatibility)
    application.include_router(capability_router)
    application.include_router(router)
    application.include_router(evaluation_router)
    application.include_router(scene_router)
    application.include_router(operations_router)
    application.include_router(inspection_router)
    application.add_exception_handler(ValueError, invalid_input)
    application.add_exception_handler(OperationalError, storage_unavailable)
    if registry is not None:
        application.dependency_overrides[installed_registry] = lambda: registry
    return application


app = create_app()
