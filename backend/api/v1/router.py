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
    jobs,
    kits,
    processing,
    system,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(system.router)
api_router.include_router(kits.router)
api_router.include_router(images.router)
api_router.include_router(annotations.router)
api_router.include_router(camera.router)
api_router.include_router(jobs.router)
# 拼接路由自 2026-11-14 起不注册；实现保留在 backend/api/v1/stitching.py。
api_router.include_router(processing.router)
api_router.include_router(detection.router)
api_router.include_router(files.router)
api_router.include_router(capture.kit_router)
api_router.include_router(capture.router)
api_router.include_router(capture.session_router)
