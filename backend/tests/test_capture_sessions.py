from __future__ import annotations

import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.tests.helpers import (
    add_confirmed_annotation,
    create_kit,
    make_image,
    upload_standard_image,
)


def create_session(
    client: TestClient, kit_id: str, role: str = "detection"
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/capture-sessions", json={"role": role}
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def upload_capture(
    client: TestClient,
    token: str,
    *,
    data: bytes | None = None,
    filename: str = "phone.jpg",
    content_type: str = "image/jpeg",
):
    if data is None:
        data = make_image(image_format="JPEG")
    return client.post(
        f"/api/v1/capture/{token}/images",
        files={"file": (filename, data, content_type)},
    )


def test_create_session_returns_scan_urls(client: TestClient) -> None:
    kit = create_kit(client, name="扫码测试套件")

    session = create_session(client, kit["id"])

    assert session["role"] == "detection"
    assert session["status"] == "active"
    assert session["kit_id"] == kit["id"]
    assert session["kit_name"] == "扫码测试套件"
    assert session["upload_count"] == 0
    assert session["limit"] == 10
    assert session["token"]
    assert session["url"].endswith(f"/c/{session['token']}")
    assert session["qr_png_url"] == (
        f"/api/v1/capture/{session['token']}/qr.png"
    )

    detail = client.get(f"/api/v1/capture/{session['token']}")
    assert detail.status_code == 200
    assert detail.json()["data"]["status"] == "active"


def test_new_session_revokes_previous_same_role(client: TestClient) -> None:
    kit = create_kit(client)
    first = create_session(client, kit["id"], role="standard")
    second = create_session(client, kit["id"], role="standard")

    old = client.get(f"/api/v1/capture/{first['token']}").json()["data"]
    assert old["status"] == "revoked"
    assert upload_capture(client, first["token"]).status_code == 409
    assert client.get(f"/api/v1/capture/{second['token']}").json()["data"][
        "status"
    ] == "active"

    # 不同用途的码互不影响。
    other = create_session(client, kit["id"], role="detection")
    assert client.get(f"/api/v1/capture/{second['token']}").json()["data"][
        "status"
    ] == "active"
    assert other["status"] == "active"


def test_standard_upload_replaces_image_and_consumes_session(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    session = create_session(client, kit["id"], role="standard")

    response = upload_capture(client, session["token"])
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["session"]["status"] == "consumed"
    assert data["session"]["upload_count"] == 1
    assert data["image"]["kind"] == "standard_uploaded"

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == data["image"]["id"]

    # 上传与处理解耦：标准图落盘后不应自动创建任何任务。
    jobs = client.get(
        "/api/v1/jobs", params={"kit_id": kit["id"]}
    ).json()["data"]
    assert jobs == []

    # 标准图码用一次即失效。
    again = upload_capture(client, session["token"])
    assert again.status_code == 409
    assert again.json()["error"]["code"] == "capture_session_closed"


def test_detection_uploads_count_and_stop_at_batch_limit(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    session = create_session(client, kit["id"], role="detection")

    for index in range(10):
        response = upload_capture(
            client,
            session["token"],
            data=make_image(
                image_format="JPEG", color=(20 + index * 20 % 200, 40, 60)
            ),
        )
        assert response.status_code == 201, response.text

    assert response.json()["data"]["session"]["upload_count"] == 10
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["images_count"] == 10
    # 待测图不碰标准图。
    assert detail["standard_image"] is None

    overflow = upload_capture(client, session["token"])
    assert overflow.status_code == 409
    assert overflow.json()["error"]["code"] == "capture_limit_exceeded"


def test_expired_session_cannot_upload(
    client: TestClient, settings: Settings
) -> None:
    kit = create_kit(client)
    session = create_session(client, kit["id"])

    path = settings.capture_sessions_path
    records = json.loads(path.read_text(encoding="utf-8"))
    record = records[session["token"]]
    record["expires_at"] = (
        datetime.now().astimezone() - timedelta(minutes=1)
    ).isoformat(timespec="microseconds")
    path.write_text(json.dumps(records), encoding="utf-8")

    detail = client.get(f"/api/v1/capture/{session['token']}")
    assert detail.status_code == 200
    assert detail.json()["data"]["status"] == "expired"

    response = upload_capture(client, session["token"])
    assert response.status_code == 410
    assert response.json()["error"]["code"] == "capture_session_expired"


def test_revoke_session(client: TestClient) -> None:
    kit = create_kit(client)
    session = create_session(client, kit["id"])

    response = client.delete(
        f"/api/v1/capture-sessions/{session['token']}"
    )
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "revoked"
    assert upload_capture(client, session["token"]).status_code == 409


def test_unknown_token_returns_not_found(client: TestClient) -> None:
    response = client.get("/api/v1/capture/not-a-real-token")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "capture_session_not_found"

    upload = client.post(
        "/api/v1/capture/not-a-real-token/images",
        files={"file": ("phone.jpg", make_image(image_format="JPEG"), "image/jpeg")},
    )
    assert upload.status_code == 404


def test_published_kit_rejects_capture(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    add_confirmed_annotation(client, kit["id"], image["id"])

    # 上传码先于发布生成；发布后既不能再生成新码，旧码上传也要被挡住。
    session = create_session(client, kit["id"], role="detection")
    published = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert published.status_code == 200, published.text

    response = upload_capture(client, session["token"])
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"

    blocked = client.post(
        f"/api/v1/kits/{kit['id']}/capture-sessions",
        json={"role": "standard"},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "kit_published_locked"


def test_qr_png_and_mobile_page(client: TestClient) -> None:
    kit = create_kit(client)
    session = create_session(client, kit["id"])

    qr = client.get(session["qr_png_url"])
    assert qr.status_code == 200
    assert qr.headers["content-type"] == "image/png"
    assert qr.content.startswith(b"\x89PNG\r\n\x1a\n")

    page = client.get(f"/c/{session['token']}")
    assert page.status_code == 200
    assert page.headers["content-type"].startswith("text/html")
    assert "PCB 拍照上传" in page.text
