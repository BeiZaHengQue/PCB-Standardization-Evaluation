from __future__ import annotations

import threading
import time
from io import BytesIO
from uuid import UUID, uuid4

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.config.settings import Settings
from backend.main import create_app
from backend.storage.camera_store import CameraStore
from backend.vision.camera import (
    CameraDeviceInfo,
    CameraUnavailableError,
    OpenCVCameraBackend,
    configure_capture,
    fourcc_code,
    fourcc_text,
)


def make_frame(
    color: tuple[int, int, int] = (30, 50, 30), width: int = 640, height: int = 480
) -> np.ndarray:
    frame = np.full((height, width, 3), color, dtype=np.uint8)
    cv2.putText(
        frame,
        "PCB",
        (40, height // 2),
        cv2.FONT_HERSHEY_SIMPLEX,
        2.0,
        (240, 240, 240),
        4,
        cv2.LINE_AA,
    )
    cv2.rectangle(frame, (120, 100), (360, 300), (40, 40, 190), 3)
    return frame


class FakeCamera:
    def __init__(self, frame: np.ndarray) -> None:
        self._frame = frame
        self._lock = threading.Lock()
        self.reads = 0
        self.releases = 0

    def snapshot(self) -> np.ndarray | None:
        with self._lock:
            if self._frame is None:
                return None
            return self._frame.copy()

    def set_frame(self, frame: np.ndarray) -> None:
        with self._lock:
            self._frame = frame

    def mark_release(self) -> None:
        with self._lock:
            self.releases += 1


class FakeHandle:
    def __init__(self, camera: FakeCamera) -> None:
        self.camera = camera
        self.fps = 30.0
        self.fourcc = "MJPG"
        frame = camera.snapshot()
        assert frame is not None
        self.height, self.width = frame.shape[:2]

    def read(self) -> tuple[bool, np.ndarray | None]:
        time.sleep(0.01)
        frame = self.camera.snapshot()
        if frame is None:
            return False, None
        self.camera.reads += 1
        return True, frame

    def release(self) -> None:
        self.camera.mark_release()


class FakeCameraBackend:
    def __init__(self, frame: np.ndarray) -> None:
        self.camera = FakeCamera(frame)
        self.open_error = False
        self.open_count = 0
        self.open_requests: list[tuple[int, int | None, int | None]] = []

    def list_devices(
        self, active_indices: frozenset[int] | None = None
    ) -> list[CameraDeviceInfo]:
        return [CameraDeviceInfo(0, None, True, "fake")]

    def open(
        self, index: int, width: int | None = None, height: int | None = None
    ) -> FakeHandle:
        self.open_requests.append((index, width, height))
        if self.open_error or index != 0:
            raise CameraUnavailableError("摄像头不可用")
        self.open_count += 1
        return FakeHandle(self.camera)


def wait_for_new_frame(camera: FakeCamera, previous_reads: int) -> None:
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if camera.reads > previous_reads:
            return
        time.sleep(0.01)
    raise AssertionError("等待摄像头读到新帧超时")


@pytest.fixture()
def camera_backend() -> FakeCameraBackend:
    return FakeCameraBackend(make_frame())


@pytest.fixture()
def camera_client(
    settings: Settings, camera_backend: FakeCameraBackend
):
    with TestClient(create_app(settings, camera_backend=camera_backend)) as client:
        yield client


@pytest.fixture()
def capture_import_client(tmp_path, camera_backend: FakeCameraBackend):
    # 640x480 的拍照图超过 conftest 默认 100k 像素限制，单独放宽。
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        max_upload_bytes=5_000_000,
        max_image_pixels=2_000_000,
    )
    with TestClient(create_app(settings, camera_backend=camera_backend)) as client:
        yield client


def open_session(client: TestClient) -> dict:
    response = client.post("/api/v1/camera/sessions", json={"device_index": 0})
    assert response.status_code == 201, response.text
    return response.json()["data"]


class RecordingCapture:
    def __init__(self) -> None:
        self.sets: list[tuple[int, float]] = []

    def set(self, prop: int, value: float) -> bool:
        self.sets.append((prop, value))
        return True


def test_configure_capture_requests_mjpg_before_resolution_and_fps() -> None:
    capture = RecordingCapture()

    configure_capture(
        capture,  # type: ignore[arg-type]
        width=1280,
        height=720,
        target_fps=30,
        preferred_fourcc="MJPG",
    )

    assert [prop for prop, _ in capture.sets] == [
        cv2.CAP_PROP_FOURCC,
        cv2.CAP_PROP_FRAME_WIDTH,
        cv2.CAP_PROP_FRAME_HEIGHT,
        cv2.CAP_PROP_FPS,
    ]
    assert capture.sets[0][1] == float(fourcc_code("MJPG"))
    assert capture.sets[1][1] == 1280.0
    assert capture.sets[2][1] == 720.0
    assert capture.sets[3][1] == 30.0


def test_configure_capture_skips_invalid_or_unset_values() -> None:
    capture = RecordingCapture()

    configure_capture(
        capture,  # type: ignore[arg-type]
        width=None,
        height=None,
        target_fps=0,
        preferred_fourcc="bad",
    )

    assert capture.sets == []


class PartiallyUnsupportedCapture(RecordingCapture):
    def set(self, prop: int, value: float) -> bool:
        if prop == cv2.CAP_PROP_FOURCC:
            raise RuntimeError("driver does not support FOURCC")
        return super().set(prop, value)


def test_configure_capture_continues_after_one_property_raises() -> None:
    capture = PartiallyUnsupportedCapture()

    configure_capture(
        capture,  # type: ignore[arg-type]
        width=1280,
        height=720,
        target_fps=30,
        preferred_fourcc="MJPG",
    )

    assert [prop for prop, _ in capture.sets] == [
        cv2.CAP_PROP_FRAME_WIDTH,
        cv2.CAP_PROP_FRAME_HEIGHT,
        cv2.CAP_PROP_FPS,
    ]


def test_fourcc_text_converts_opencv_value_and_rejects_empty() -> None:
    assert fourcc_text(fourcc_code("MJPG")) == "MJPG"
    assert fourcc_text(0) is None
    assert fourcc_text(None) is None


class FakeVideoCapture:
    def __init__(self, index: int, preference: int) -> None:
        self.index = index
        self.preference = preference
        self.sets: list[tuple[int, float]] = []
        self.released = False

    def isOpened(self) -> bool:
        return True

    def set(self, prop: int, value: float) -> bool:
        self.sets.append((prop, value))
        return True

    def get(self, prop: int) -> float:
        if prop == cv2.CAP_PROP_FPS:
            return 25.0
        if prop == cv2.CAP_PROP_FOURCC:
            return float(fourcc_code("MJPG") or 0)
        return 0.0

    def read(self) -> tuple[bool, np.ndarray]:
        return True, make_frame()

    def release(self) -> None:
        self.released = True


def test_backend_open_applies_mode_and_reads_it_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captures: list[FakeVideoCapture] = []

    def fake_capture(index: int, preference: int) -> FakeVideoCapture:
        capture = FakeVideoCapture(index, preference)
        captures.append(capture)
        return capture

    monkeypatch.setattr(cv2, "VideoCapture", fake_capture)

    backend = OpenCVCameraBackend(target_fps=25, preferred_fourcc="MJPG")
    handle = backend.open(0, 1280, 720)

    assert captures[0].sets == [
        (cv2.CAP_PROP_FOURCC, float(fourcc_code("MJPG"))),
        (cv2.CAP_PROP_FRAME_WIDTH, 1280.0),
        (cv2.CAP_PROP_FRAME_HEIGHT, 720.0),
        (cv2.CAP_PROP_FPS, 25.0),
        (cv2.CAP_PROP_BUFFERSIZE, 1.0),
    ]
    assert handle.fps == 25.0
    assert handle.fourcc == "MJPG"
    assert (handle.width, handle.height) == (640, 480)
    handle.release()
    assert captures[0].released is True


def test_devices_are_listed_without_fake_names(camera_client: TestClient) -> None:
    response = camera_client.get("/api/v1/camera/devices")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data == [
        {"index": 0, "name": None, "available": True, "backend": "fake"}
    ]


def test_session_open_get_and_device_busy(
    camera_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    data = open_session(camera_client)
    session_id = data["session_id"]
    UUID(session_id)
    assert data["status"] == "open"
    assert data["device_index"] == 0
    assert data["requested_width"] == 1280
    assert data["requested_height"] == 720
    assert camera_backend.open_requests[-1] == (0, 1280, 720)
    assert data["actual_width"] == 640
    assert data["actual_height"] == 480
    assert data["fps"] == 30.0
    assert data["fourcc"] == "MJPG"
    assert data["read_fps"] is None
    assert data["capture_count"] == 0

    response = camera_client.get(f"/api/v1/camera/sessions/{session_id}")
    assert response.status_code == 200
    assert response.json()["data"]["session_id"] == session_id

    time.sleep(0.25)
    measured = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}"
    ).json()["data"]
    assert measured["read_fps"] is not None
    assert measured["read_fps"] > 0

    again = camera_client.post("/api/v1/camera/sessions", json={"device_index": 0})
    assert again.status_code == 503
    assert again.json()["error"]["code"] == "camera_unavailable"

    missing = camera_client.post("/api/v1/camera/sessions", json={"device_index": 1})
    assert missing.status_code == 503
    assert missing.json()["error"]["code"] == "camera_unavailable"

    unavailable = camera_client.get("/api/v1/camera/devices")
    assert unavailable.status_code == 200


def test_explicit_resolution_is_passed_through(
    camera_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    response = camera_client.post(
        "/api/v1/camera/sessions",
        json={"device_index": 0, "width": 1920, "height": 1080},
    )

    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert camera_backend.open_requests[-1] == (0, 1920, 1080)
    assert data["requested_width"] == 1920
    assert data["requested_height"] == 1080


def test_open_camera_failure_returns_503(
    settings: Settings, camera_backend: FakeCameraBackend
) -> None:
    camera_backend.open_error = True
    with TestClient(create_app(settings, camera_backend=camera_backend)) as client:
        response = client.post("/api/v1/camera/sessions", json={"device_index": 0})

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "camera_unavailable"


def test_preview_returns_jpeg_and_can_be_resized(
    camera_client: TestClient,
) -> None:
    session_id = open_session(camera_client)["session_id"]

    response = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}/preview"
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "no-store"
    image = Image.open(BytesIO(response.content))
    assert image.size == (640, 480)

    small = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}/preview", params={"width": 320}
    )
    assert small.status_code == 200
    assert Image.open(BytesIO(small.content)).size == (320, 240)


def test_captures_are_saved_in_sequence_and_served_as_files(
    camera_client: TestClient, camera_backend: FakeCameraBackend
) -> None:
    session_id = open_session(camera_client)["session_id"]

    first = camera_client.post(
        f"/api/v1/camera/sessions/{session_id}/captures",
        json={"label": "top_left"},
    )
    assert first.status_code == 201, first.text
    first_data = first.json()["data"]
    UUID(first_data["capture_id"])
    assert first_data["sequence"] == 1
    assert first_data["label"] == "top_left"
    assert first_data["image"]["kind"] == "camera_capture"
    assert first_data["image"]["width"] == 640
    assert first_data["image"]["height"] == 480

    file_response = camera_client.get(first_data["image"]["relative_url"])
    assert file_response.status_code == 200
    assert file_response.headers["content-type"] == "image/jpeg"
    assert len(file_response.content) > 0

    previous_reads = camera_backend.camera.reads
    camera_backend.camera.set_frame(make_frame(color=(30, 30, 120)))
    wait_for_new_frame(camera_backend.camera, previous_reads)

    second = camera_client.post(
        f"/api/v1/camera/sessions/{session_id}/captures", json={}
    )
    assert second.status_code == 201
    second_data = second.json()["data"]
    assert second_data["sequence"] == 2
    assert second_data["label"] is None
    assert second_data["capture_id"] != first_data["capture_id"]

    listing = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}/captures"
    )
    assert listing.status_code == 200
    captures = listing.json()["data"]
    assert [capture["sequence"] for capture in captures] == [1, 2]
    assert [capture["label"] for capture in captures] == ["top_left", None]

    session = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}"
    ).json()["data"]
    assert session["capture_count"] == 2


def test_session_and_frames_use_readable_directory_layout(
    camera_client: TestClient, settings: Settings
) -> None:
    session_id = open_session(camera_client)["session_id"]
    response = camera_client.post(
        f"/api/v1/camera/sessions/{session_id}/captures", json={}
    )
    assert response.status_code == 201
    capture_id = response.json()["data"]["capture_id"]

    # 目录名带时间前缀，帧文件带序号，人工浏览时无需对照 UUID。
    session_dirs = [path for path in settings.camera_sessions_dir.iterdir() if path.is_dir()]
    assert len(session_dirs) == 1
    session_dir = session_dirs[0]
    assert session_dir.name.endswith(session_id[:8])
    assert (session_dir / "session.json").is_file()
    frames = [path.name for path in (session_dir / "frames").iterdir()]
    assert frames == [f"001_{capture_id[:8]}.jpg"]


def test_close_releases_and_blocks_capture_and_preview(
    camera_client: TestClient,
) -> None:
    session_id = open_session(camera_client)["session_id"]
    camera_client.post(
        f"/api/v1/camera/sessions/{session_id}/captures", json={}
    )

    response = camera_client.delete(f"/api/v1/camera/sessions/{session_id}")
    assert response.status_code == 200
    data = response.json()["data"]
    assert data["session_id"] == session_id
    assert data["status"] == "closed"
    # 没传 kit_id/role 时，未导入的拍照保留给前端处理。
    assert data["imported"] == 0
    assert data["cleaned"] == 0
    assert data["kept"] == 1
    assert data["warnings"] == []

    capture = camera_client.post(
        f"/api/v1/camera/sessions/{session_id}/captures", json={}
    )
    assert capture.status_code == 409
    assert capture.json()["error"]["code"] == "camera_session_closed"

    preview = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}/preview"
    )
    assert preview.status_code == 409
    assert preview.json()["error"]["code"] == "camera_session_closed"

    session = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}"
    ).json()["data"]
    assert session["status"] == "closed"
    assert session["capture_count"] == 1

    again = camera_client.delete(f"/api/v1/camera/sessions/{session_id}")
    assert again.status_code == 200


def test_closed_session_and_captures_survive_restart(
    settings: Settings, camera_backend: FakeCameraBackend
) -> None:
    with TestClient(create_app(settings, camera_backend=camera_backend)) as client:
        session_id = open_session(client)["session_id"]
        capture = client.post(
            f"/api/v1/camera/sessions/{session_id}/captures",
            json={"label": "only"},
        ).json()["data"]
        client.delete(f"/api/v1/camera/sessions/{session_id}")

    with TestClient(create_app(settings, camera_backend=camera_backend)) as client:
        session = client.get(
            f"/api/v1/camera/sessions/{session_id}"
        ).json()["data"]
        assert session["status"] == "closed"
        assert session["capture_count"] == 1
        captures = client.get(
            f"/api/v1/camera/sessions/{session_id}/captures"
        ).json()["data"]
        assert captures[0]["capture_id"] == capture["capture_id"]
        assert captures[0]["label"] == "only"


def test_open_session_left_by_crash_is_marked_closed_on_startup(
    settings: Settings,
) -> None:
    session_id = str(uuid4())
    CameraStore(settings).create(
        {
            "session_id": session_id,
            "device_index": 0,
            "status": "open",
            "actual_width": 640,
            "actual_height": 480,
            "created_at": "2026-10-20T10:00:00.000000+08:00",
            "closed_at": None,
            "last_error": None,
            "captures": [],
        }
    )

    with TestClient(
        create_app(settings, camera_backend=FakeCameraBackend(make_frame()))
    ) as client:
        session = client.get(
            f"/api/v1/camera/sessions/{session_id}"
        ).json()["data"]

    assert session["status"] == "closed"
    assert session["last_error"] == "server_restarted"


def test_corrupted_session_file_does_not_block_startup(
    settings: Settings,
) -> None:
    """单个 session.json 损坏时相机服务仍能启动，列表跳过坏会话。"""

    broken = settings.camera_sessions_dir / "broken-session"
    broken.mkdir(parents=True)
    (broken / "session.json").write_text("{not json", encoding="utf-8")

    with TestClient(
        create_app(settings, camera_backend=FakeCameraBackend(make_frame()))
    ):
        pass

    # 服务启动过程中会扫描会话目录；坏文件被跳过，不阻止启动。
    assert CameraStore(settings).list_sessions() == []


def test_unknown_session_and_validation_errors(camera_client: TestClient) -> None:
    missing = camera_client.get(
        "/api/v1/camera/sessions/00000000-0000-0000-0000-000000000000"
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "camera_session_not_found"

    invalid = camera_client.get("/api/v1/camera/sessions/not-a-uuid")
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"

    mismatch = camera_client.post(
        "/api/v1/camera/sessions",
        json={"device_index": 0, "width": 1280},
    )
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "validation_error"


def test_capture_label_length_is_validated(
    camera_client: TestClient,
) -> None:
    session_id = open_session(camera_client)["session_id"]

    response = camera_client.post(
        f"/api/v1/camera/sessions/{session_id}/captures",
        json={"label": "x" * 81},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_single_capture_can_be_deleted_and_sequence_stays_contiguous(
    camera_client: TestClient,
) -> None:
    session_id = open_session(camera_client)["session_id"]
    capture_ids = []
    for _ in range(3):
        response = camera_client.post(
            f"/api/v1/camera/sessions/{session_id}/captures", json={}
        )
        assert response.status_code == 201
        capture_ids.append(response.json()["data"]["capture_id"])

    removed = camera_client.delete(
        f"/api/v1/camera/sessions/{session_id}/captures/{capture_ids[1]}"
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["data"] == {
        "deleted": True,
        "capture_id": capture_ids[1],
    }

    listing = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}/captures"
    ).json()["data"]
    assert [capture["capture_id"] for capture in listing] == [
        capture_ids[0],
        capture_ids[2],
    ]
    assert [capture["sequence"] for capture in listing] == [1, 2]

    missing_file = camera_client.get(f"/api/v1/files/{capture_ids[1]}")
    assert missing_file.status_code == 404
    assert missing_file.json()["error"]["code"] == "file_not_found"

    session = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}"
    ).json()["data"]
    assert session["capture_count"] == 2

    replacement = camera_client.post(
        f"/api/v1/camera/sessions/{session_id}/captures", json={}
    ).json()["data"]
    assert replacement["sequence"] == 3

    repeated = camera_client.delete(
        f"/api/v1/camera/sessions/{session_id}/captures/{capture_ids[1]}"
    )
    assert repeated.status_code == 404
    assert repeated.json()["error"]["code"] == "file_not_found"


def test_capture_can_be_deleted_after_session_closed(
    camera_client: TestClient,
) -> None:
    session_id = open_session(camera_client)["session_id"]
    capture_id = camera_client.post(
        f"/api/v1/camera/sessions/{session_id}/captures", json={"label": "keep"}
    ).json()["data"]["capture_id"]
    camera_client.delete(f"/api/v1/camera/sessions/{session_id}")

    removed = camera_client.delete(
        f"/api/v1/camera/sessions/{session_id}/captures/{capture_id}"
    )
    assert removed.status_code == 200, removed.text
    listing = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}/captures"
    ).json()["data"]
    assert listing == []
    assert camera_client.get(f"/api/v1/files/{capture_id}").status_code == 404


def test_capture_delete_rejects_unknown_resources(
    camera_client: TestClient,
) -> None:
    session_id = open_session(camera_client)["session_id"]

    unknown_session = camera_client.delete(
        f"/api/v1/camera/sessions/{uuid4()}/captures/{uuid4()}"
    )
    assert unknown_session.status_code == 404
    assert unknown_session.json()["error"]["code"] == "camera_session_not_found"

    unknown_capture = camera_client.delete(
        f"/api/v1/camera/sessions/{session_id}/captures/{uuid4()}"
    )
    assert unknown_capture.status_code == 404
    assert unknown_capture.json()["error"]["code"] == "file_not_found"

    malformed = camera_client.delete(
        f"/api/v1/camera/sessions/{session_id}/captures/not-a-uuid"
    )
    assert malformed.status_code == 422
    assert malformed.json()["error"]["code"] == "validation_error"


def test_read_failure_marks_session_closed(
    settings: Settings,
) -> None:
    backend = FakeCameraBackend(make_frame())
    with TestClient(create_app(settings, camera_backend=backend)) as client:
        session_id = open_session(client)["session_id"]
        backend.camera.set_frame(None)  # type: ignore[arg-type]

        deadline = time.monotonic() + 3.0
        status = "open"
        while time.monotonic() < deadline:
            status = client.get(
                f"/api/v1/camera/sessions/{session_id}"
            ).json()["data"]["status"]
            if status == "closed":
                break
            time.sleep(0.05)

        assert status == "closed"
        capture = client.post(
            f"/api/v1/camera/sessions/{session_id}/captures", json={}
        )
        assert capture.status_code == 409
        assert capture.json()["error"]["code"] == "camera_session_closed"


def _capture_once(client: TestClient) -> tuple[str, str]:
    session = open_session(client)
    response = client.post(
        f"/api/v1/camera/sessions/{session['session_id']}/captures", json={}
    )
    assert response.status_code == 201, response.text
    return session["session_id"], response.json()["data"]["image"]["id"]


def test_close_without_kit_keeps_unimported_captures(
    capture_import_client: TestClient,
) -> None:
    session_id, _ = _capture_once(capture_import_client)

    response = capture_import_client.delete(
        f"/api/v1/camera/sessions/{session_id}"
    )

    data = response.json()["data"]
    assert data["kept"] == 1
    assert data["cleaned"] == 0


def test_close_auto_imports_detection_capture(
    capture_import_client: TestClient,
) -> None:
    kit = capture_import_client.post(
        "/api/v1/kits", json={"name": "摄像导入"}
    ).json()["data"]
    session_id, _ = _capture_once(capture_import_client)

    response = capture_import_client.delete(
        f"/api/v1/camera/sessions/{session_id}",
        params={"kit_id": kit["id"], "role": "detection"},
    )

    data = response.json()["data"]
    assert data["imported"] == 1
    assert data["cleaned"] == 1
    assert data["kept"] == 0
    images = capture_import_client.get(
        f"/api/v1/kits/{kit['id']}/images"
    ).json()["data"]
    assert [image["kind"] for image in images] == ["detection_uploaded"]
    # 关会话自动导入的图也必须标成摄像头来源，自动标注才会走 A 组。
    stored = capture_import_client.app.state.container.kit_store.list_images(
        kit["id"]
    )
    assert [image["origin"] for image in stored] == ["camera"]


def test_close_cleans_captures_already_imported(
    capture_import_client: TestClient,
) -> None:
    kit = capture_import_client.post(
        "/api/v1/kits", json={"name": "拍摄后导入"}
    ).json()["data"]
    session_id, file_id = _capture_once(capture_import_client)
    imported = capture_import_client.post(
        f"/api/v1/kits/{kit['id']}/images/from-file",
        json={"file_id": file_id},
    )
    assert imported.status_code == 201, imported.text

    response = capture_import_client.delete(
        f"/api/v1/camera/sessions/{session_id}"
    )

    data = response.json()["data"]
    assert data["imported"] == 0
    assert data["cleaned"] == 1
    assert data["kept"] == 0
    remaining = capture_import_client.get(
        f"/api/v1/camera/sessions/{session_id}/captures"
    ).json()["data"]
    assert remaining == []


def test_close_auto_imports_standard_capture(
    capture_import_client: TestClient,
) -> None:
    kit = capture_import_client.post(
        "/api/v1/kits", json={"name": "摄像标准图"}
    ).json()["data"]
    session_id, _ = _capture_once(capture_import_client)

    response = capture_import_client.delete(
        f"/api/v1/camera/sessions/{session_id}",
        params={"kit_id": kit["id"], "role": "standard"},
    )

    data = response.json()["data"]
    assert data["imported"] == 1
    detail = capture_import_client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"] is not None
    stored = capture_import_client.app.state.container.kit_store.list_images(
        kit["id"]
    )
    assert [image["origin"] for image in stored] == ["camera"]


def test_idle_session_is_reaped_before_reopen(camera_client: TestClient) -> None:
    """页面崩溃未关闭时，空闲超时的会话在下次打开前被回收。"""

    first = open_session(camera_client)
    session_id = first["session_id"]
    service = camera_client.app.state.container.camera_service
    service._sessions[session_id].last_active -= (
        service.settings.camera_session_idle_timeout + 1
    )

    reopened = open_session(camera_client)
    assert reopened["session_id"] != session_id
    closed = camera_client.get(
        f"/api/v1/camera/sessions/{session_id}"
    ).json()["data"]
    assert closed["status"] == "closed"


def test_fresh_session_is_not_reaped(camera_client: TestClient) -> None:
    """未超时的会话在列设备/重新打开时保持占用。"""

    first = open_session(camera_client)
    service = camera_client.app.state.container.camera_service
    assert first["session_id"] in service._sessions

    assert camera_client.get("/api/v1/camera/devices").status_code == 200
    again = camera_client.post(
        "/api/v1/camera/sessions", json={"device_index": 0}
    )
    assert again.status_code == 503
    assert again.json()["error"]["code"] == "camera_unavailable"
