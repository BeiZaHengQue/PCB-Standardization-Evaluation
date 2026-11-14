from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.tests.helpers import (
    add_confirmed_annotation,
    create_kit,
    make_image,
    mark_standard_prepared,
    upload_standard_image,
)


@pytest.fixture(autouse=True)
def _stub_wifi_ssid(monkeypatch: pytest.MonkeyPatch) -> None:
    """不让测试真的去调 netsh，同时固定「当前网络」的返回值。"""

    monkeypatch.setattr("backend.api.v1.capture.wifi_ssid", lambda: "TestWiFi")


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
    # 待测图不限张数；标准图仍是 1 张一码。
    assert session["limit"] is None
    standard = create_session(client, kit["id"], role="standard")
    assert standard["limit"] == 1
    assert session["token"]
    assert session["url"].endswith(f"/c/{session['token']}")
    assert session["qr_png_url"] == (
        f"/api/v1/capture/{session['token']}/qr.png"
    )
    # 电脑端二维码下面要显示「当前网络：TestWiFi（ip）」。
    assert session["network"]["ssid"] == "TestWiFi"
    assert session["network"]["ip"]

    detail = client.get(f"/api/v1/capture/{session['token']}")
    assert detail.status_code == 200
    assert detail.json()["data"]["status"] == "active"


def test_capture_url_keeps_host_that_belongs_to_this_machine(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "backend.api.v1.capture.lan_addresses", lambda: ["192.168.238.68"]
    )
    kit = create_kit(client)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/capture-sessions",
        json={"role": "detection"},
        headers={"host": "192.168.238.68:8765"},
    )

    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["url"] == f"http://192.168.238.68:8765/c/{data['token']}"
    assert data["network"]["ip"] == "192.168.238.68"


def test_capture_url_falls_back_when_host_is_not_local(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """换网络后浏览器仍带着旧网段 IP，二维码不能照抄，否则手机必然超时。"""

    monkeypatch.setattr(
        "backend.api.v1.capture.lan_addresses", lambda: ["192.168.238.68"]
    )
    kit = create_kit(client)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/capture-sessions",
        json={"role": "detection"},
        headers={"host": "192.168.3.130:8765"},
    )

    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["url"] == f"http://192.168.238.68:8765/c/{data['token']}"
    assert data["network"]["ip"] == "192.168.238.68"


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


def test_detection_uploads_are_not_capped(client: TestClient) -> None:
    """待测图不设单会话张数上限：传满 10 张后仍能继续上传。"""

    kit = create_kit(client)
    session = create_session(client, kit["id"], role="detection")

    for index in range(12):
        response = upload_capture(
            client,
            session["token"],
            data=make_image(
                image_format="JPEG", color=(index * 20 % 256, 40, 60)
            ),
        )
        assert response.status_code == 201, response.text

    assert response.json()["data"]["session"]["upload_count"] == 12
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["images_count"] == 12
    # 待测图不碰标准图。
    assert detail["standard_image"] is None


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


def test_published_kit_capture_allows_detection_only(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    mark_standard_prepared(client, kit["id"])
    add_confirmed_annotation(client, kit["id"], image["id"])

    # 待测图码在发布前生成，发布后仍能继续上传（检测页补图）。
    session = create_session(client, kit["id"], role="detection")
    published = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert published.status_code == 200, published.text

    response = upload_capture(client, session["token"])
    assert response.status_code == 201, response.text

    # 已发布套件仍可新建待测图码，标准图码必须拒绝。
    detection = client.post(
        f"/api/v1/kits/{kit['id']}/capture-sessions",
        json={"role": "detection"},
    )
    assert detection.status_code == 201, detection.text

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

    page = client.get(f"/c/{session['token']}", follow_redirects=False)
    assert page.status_code == 302
    assert page.headers["location"].endswith(
        f"/#/c/{session['token']}"
    )


def test_mobile_page_redirects_when_frontend_url_configured(
    settings: Settings,
) -> None:
    configured = replace(
        settings,
        mobile_page_url="http://192.168.1.5:5173/#/c/{token}",
    )
    with TestClient(create_app(configured)) as test_client:
        response = test_client.get("/c/example-token", follow_redirects=False)

    assert response.status_code == 302
    assert (
        response.headers["location"]
        == "http://192.168.1.5:5173/#/c/example-token"
    )
    assert response.headers["cache-control"] == "no-store"


def test_mobile_page_auto_redirects_for_lan_host(settings: Settings) -> None:
    configured = replace(settings, mobile_page_url=None)
    with TestClient(
        create_app(configured), base_url="http://192.168.1.5:8765"
    ) as test_client:
        response = test_client.get("/c/example-token", follow_redirects=False)

    assert response.status_code == 302
    assert (
        response.headers["location"]
        == "http://192.168.1.5:5173/#/c/example-token"
    )


def test_mobile_page_redirects_for_non_ip_host(settings: Settings) -> None:
    """主机名访问同样 302 到前端，不再返回后端兜底页。"""

    configured = replace(settings, mobile_page_url=None)
    with TestClient(
        create_app(configured), base_url="http://testserver"
    ) as test_client:
        response = test_client.get("/c/example-token", follow_redirects=False)

    assert response.status_code == 302
    assert (
        response.headers["location"]
        == "http://testserver:5173/#/c/example-token"
    )
