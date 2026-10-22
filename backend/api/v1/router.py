from __future__ import annotations

from fastapi import APIRouter

from backend.api.v1 import (
    camera,
    files,
    health,
    images,
    jobs,
    kits,
    stitching,
    system,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(system.router)
api_router.include_router(kits.router)
api_router.include_router(images.router)
api_router.include_router(camera.router)
api_router.include_router(jobs.router)
api_router.include_router(stitching.router)
api_router.include_router(files.router)
