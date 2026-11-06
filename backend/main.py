from __future__ import annotations

from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.api.errors import install_exception_handlers
from backend.api.middleware import install_middleware
from backend.api.v1.capture import public_router as capture_page_router
from backend.api.v1.router import api_router
from backend.config.settings import Settings, load_settings
from backend.core.logging import configure_logging
from backend.services.container import Container
from backend.utils.network import lan_addresses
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
        container.detection_record_service.purge_expired_trash()
        container.image_trash_service.purge_expired()
        # 未分配池原先只在列表/上传入口惰性清理；启动时补一次，
        # 免得长期不打开未分配池的机器上过期图一直占磁盘。
        container.inbox_service.purge_expired()
        container.capture_service.purge_expired()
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
    # 手机扫码页 `/c/{token}` 挂在根路径下，不占用 `/api/v1`。
    application.include_router(capture_page_router)
    # 简易前端挂根路径：路由先于静态目录匹配，`/api/v1/*` 不受影响。
    # 目录不存在（例如只部署后端）时静默跳过。
    if resolved.frontend_dir is not None and resolved.frontend_dir.is_dir():
        application.mount(
            "/",
            StaticFiles(directory=resolved.frontend_dir, html=True),
            name="frontend",
        )
    return application


_app: FastAPI | None = None


def _get_app() -> FastAPI:
    global _app
    if _app is None:
        _app = create_app()
    return _app


def __getattr__(name: str) -> FastAPI:
    # PEP 562：只在真正读取 app（uvicorn backend.main:app）时创建容器。
    # 测试收集仅导入本模块，不应改写真实 logs/ 与 data/（重启恢复会标记任务/会话）。
    if name == "app":
        return _get_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def run() -> None:
    application = _get_app()
    settings: Settings = application.state.settings
    # 重定向到文件时 stdout 是块缓冲，不 flush 会被 uvicorn 的日志压在后面。
    print(f"本机访问：http://127.0.0.1:{settings.port}", flush=True)
    if settings.host in {"0.0.0.0", "::"}:
        addresses = lan_addresses()
        if addresses:
            print("手机访问（同一 Wi-Fi，逐个试）：", flush=True)
            for address in addresses:
                print(f"  http://{address}:{settings.port}", flush=True)
    uvicorn.run(
        application, host=settings.host, port=settings.port, log_level="info"
    )


if __name__ == "__main__":
    run()
