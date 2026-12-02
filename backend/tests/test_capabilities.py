from __future__ import annotations

import importlib.metadata
import importlib.util
import platform
from dataclasses import replace
from typing import Any
from uuid import UUID

from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.services.capabilities_service import CapabilitiesService
from backend.vision.camera import CameraDeviceInfo


class FakeCameraBackend:
    """能力探测只调用 list_devices，其他方法不应被触发。"""

    def __init__(
        self,
        devices: list[CameraDeviceInfo] | None = None,
        error: Exception | None = None,
    ) -> None:
        self.devices = devices or []
        self.error = error

    def list_devices(
        self, active_indices: frozenset[int] | None = None
    ) -> list[CameraDeviceInfo]:
        if self.error is not None:
            raise self.error
        return list(self.devices)

    def open(self, index: int, width: int | None = None, height: int | None = None):
        raise AssertionError("能力探测不应打开摄像头")


class StubCameraService:
    def __init__(self, devices: list[CameraDeviceInfo] | None = None) -> None:
        self.devices = devices or []

    def list_devices(self) -> list[dict[str, Any]]:
        return [
            {
                "index": device.index,
                "name": device.name,
                "available": device.available,
                "backend": device.backend,
            }
            for device in self.devices
        ]


def test_capabilities_report_real_environment(settings: Settings) -> None:
    backend = FakeCameraBackend([CameraDeviceInfo(0, "Fake Camera", True, "fake")])
    # 这组断言针对旧 yolo 单模型分支；默认引擎已切到 pcb_yolo。
    app = create_app(
        replace(settings, detector_engine="yolo"), camera_backend=backend
    )

    with TestClient(app) as client:
        response = client.get("/api/v1/system/capabilities")

    assert response.status_code == 200
    body = response.json()
    UUID(body["request_id"])
    data = body["data"]

    assert data["offline_mode"] is True
    assert data["camera"]["status"] == "available"
    assert data["camera"]["device_count"] == 1
    assert "stitching" not in data
    assert data["detector"]["status"] == "not_ready"
    assert data["detector"]["reason_code"] == "weights_missing"
    assert set(data["checks"]) == {
        "assembly",
        "orientation",
        "solder",
        "cleanliness",
    }
    assert all(status == "not_ready" for status in data["checks"].values())

    runtime = data["runtime"]
    assert runtime["python_version"] == platform.python_version()
    assert isinstance(runtime["torch_available"], bool)
    assert isinstance(runtime["torch_cuda_available"], bool)

    dependencies = data["dependencies"]
    assert dependencies["requirements_file"] == "backend/requirements.txt"
    assert dependencies["status"] in {"ok", "mismatch", "unavailable"}
    assert dependencies["checked"] >= 0
    assert isinstance(dependencies["issues"], list)


def test_capabilities_without_camera(settings: Settings) -> None:
    app = create_app(settings, camera_backend=FakeCameraBackend())

    with TestClient(app) as client:
        data = client.get("/api/v1/system/capabilities").json()["data"]

    assert data["camera"]["status"] == "not_ready"
    assert data["camera"]["reason_code"] == "camera_not_found"
    assert data["camera"]["device_count"] == 0


def test_camera_probe_failure_does_not_leak_exception(settings: Settings) -> None:
    backend = FakeCameraBackend(error=RuntimeError("C:\\secret\\camera.lock"))
    app = create_app(settings, camera_backend=backend)

    with TestClient(app) as client:
        response = client.get("/api/v1/system/capabilities")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["camera"]["status"] == "failed"
    assert data["camera"]["reason_code"] == "camera_probe_failed"
    assert "secret" not in response.text


def test_detector_weights_with_dependency_are_available(
    settings: Settings,
) -> None:
    models_dir = settings.project_root / "models"
    models_dir.mkdir()
    (models_dir / "detector.onnx").write_bytes(b"not-a-real-model")

    service = CapabilitiesService(
        replace(settings, detector_engine="yolo"), StubCameraService()
    )
    detector = service.get_capabilities()["detector"]

    assert detector["status"] == "available"
    assert detector["reason_code"] is None
    assert detector["weights"] == "detector.onnx"
    assert "detector.onnx" in detector["message"]
    assert detector["imgsz"] == settings.detector_imgsz


def test_detector_ignores_git_lfs_pointer(settings: Settings) -> None:
    models_dir = settings.project_root / "models"
    models_dir.mkdir()
    (models_dir / "detector.pt").write_bytes(
        b"version https://git-lfs.github.com/spec/v1\n"
        b"oid sha256:ed31d287a1428ec644a9b7c0a558fcd44c61d85c76d7de1b96fec0a7f0a86ed5\n"
        b"size 40820590\n"
    )

    detector = CapabilitiesService(
        replace(settings, detector_engine="yolo"), StubCameraService()
    ).get_capabilities()["detector"]

    assert detector["status"] == "not_ready"
    assert detector["reason_code"] == "weights_missing"


def test_detector_finds_weights_in_checkpoint_subdirectory(settings: Settings) -> None:
    checkpoint = settings.project_root / "models" / "checkpoint"
    checkpoint.mkdir(parents=True)
    (checkpoint / "detector.pt").write_bytes(b"not-a-real-model")

    detector = CapabilitiesService(
        replace(settings, detector_engine="yolo"), StubCameraService()
    ).get_capabilities()["detector"]

    assert detector["status"] == "available"
    assert detector["weights"] == "detector.pt"


def test_detector_reports_missing_dependency(
    settings: Settings, monkeypatch
) -> None:
    models_dir = settings.project_root / "models"
    models_dir.mkdir()
    (models_dir / "detector.onnx").write_bytes(b"not-a-real-model")

    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name: str, *args, **kwargs):
        if name == "ultralytics":
            return None
        return real_find_spec(name, *args, **kwargs)

    monkeypatch.setattr(
        "backend.services.capabilities_service.importlib.util.find_spec",
        fake_find_spec,
    )
    service = CapabilitiesService(
        replace(settings, detector_engine="yolo"), StubCameraService()
    )
    detector = service.get_capabilities()["detector"]

    assert detector["status"] == "not_ready"
    assert detector["reason_code"] == "detector_dependency_missing"
    assert "detector.onnx" in detector["message"]


def test_dependency_check_reports_missing_and_mismatch(
    settings: Settings, tmp_path
) -> None:
    requirements = tmp_path / "requirements.txt"
    requirements.write_text(
        "fastapi==0.0.1\npcb-std-eval-missing-dependency==1.2.3\n",
        encoding="utf-8",
    )
    service = CapabilitiesService(
        settings,
        StubCameraService(),
        requirements_path=requirements,
        requirements_label="test-requirements.txt",
    )

    dependencies = service.get_capabilities()["dependencies"]

    assert dependencies["status"] == "mismatch"
    assert dependencies["checked"] == 2
    assert dependencies["message"] == "2 个依赖与清单不一致"
    issues = {issue["package"]: issue for issue in dependencies["issues"]}
    assert issues["fastapi"]["code"] == "version_mismatch"
    assert issues["fastapi"]["installed"] == importlib.metadata.version("fastapi")
    assert issues["pcb-std-eval-missing-dependency"] == {
        "code": "missing",
        "package": "pcb-std-eval-missing-dependency",
        "required": "1.2.3",
        "installed": None,
    }


def test_dependency_check_handles_unreadable_requirements(
    settings: Settings, tmp_path
) -> None:
    service = CapabilitiesService(
        settings,
        StubCameraService(),
        requirements_path=tmp_path / "does-not-exist.txt",
        requirements_label="missing.txt",
    )

    dependencies = service.get_capabilities()["dependencies"]

    assert dependencies["status"] == "unavailable"
    assert dependencies["checked"] == 0
    assert dependencies["message"] == "无法读取依赖清单"


def test_startup_logs_dependency_mismatch(
    settings: Settings, tmp_path, caplog
) -> None:
    requirements = tmp_path / "requirements.txt"
    requirements.write_text("fastapi==0.0.1\n", encoding="utf-8")
    service = CapabilitiesService(
        settings,
        StubCameraService(),
        requirements_path=requirements,
        requirements_label="test-requirements.txt",
    )

    with caplog.at_level("WARNING"):
        service.log_startup_warnings()

    assert "依赖自检未通过" in caplog.text
    assert "fastapi" in caplog.text
