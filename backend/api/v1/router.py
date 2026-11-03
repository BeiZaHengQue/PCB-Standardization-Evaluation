from __future__ import annotations

from fastapi import APIRouter

from backend.api.v1 import (
    annotations,
    camera,
    capture,
    detection,
    files,
    health,
    images,
    inbox,
    jobs,
    kits,
    processing,
    stitching,
    system,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(system.router)
api_router.include_router(kits.router)
api_router.include_router(images.router)
api_router.include_router(inbox.router)
api_router.include_router(inbox.kit_router)
api_router.include_router(annotations.router)
api_router.include_router(camera.router)
api_router.include_router(jobs.router)
api_router.include_router(stitching.router)
api_router.include_router(processing.router)
api_router.include_router(detection.router)
api_router.include_router(files.router)
api_router.include_router(capture.kit_router)
api_router.include_router(capture.router)
api_router.include_router(capture.session_router)
