from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=1_000_000,
        max_image_pixels=100_000,
        job_worker_count=1,
    )


@pytest.fixture()
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture()
def client_factory(settings: Settings):
    def factory() -> TestClient:
        return TestClient(create_app(settings))

    return factory
