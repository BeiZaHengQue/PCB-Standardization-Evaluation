from __future__ import annotations

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from backend.api.errors import install_exception_handlers
from backend.api.middleware import install_middleware
from backend.api.v1.router import api_router
from backend.config.settings import Settings, load_settings
from backend.core.logging import configure_logging
from backend.services.container import Container
from backend.vision.camera import CameraBackend


def create_app(
    settings: Settings | None = None,
    camera_backend: CameraBackend | None = None,
) -> FastAPI:
    resolved = settings or load_settings()
    resolved.ensure_directories()
    configure_logging(resolved.logs_dir)

    container = Container.create(resolved, camera_backend=camera_backend)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        container.capabilities_service.log_startup_warnings()
        try:
            yield
        finally:
            container.job_service.shutdown()
            container.camera_service.close_all()

    application = FastAPI(
        title="PCB 教学智能评估系统 API",
        version=resolved.app_version,
        # 离线环境不依赖 CDN，OpenAPI 仍可通过 /openapi.json 获取。
        docs_url=None,
        redoc_url=None,
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )
    application.state.settings = resolved
    application.state.container = container

    install_middleware(application)
    install_exception_handlers(application)
    application.include_router(api_router)
    return application


app = create_app()


def run() -> None:
    settings: Settings = app.state.settings
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    run()
