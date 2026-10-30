from __future__ import annotations

import io
import itertools
import json
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from PIL import Image

from backend.config.settings import Settings
from backend.main import create_app
from backend.tests.helpers import (
    add_confirmed_annotation,
    create_kit,
    make_image,
    upload_detection_image,
    upload_standard_image,
)


_unique_color = itertools.count()


def upload_inbox(
    client: TestClient,
    *,
    data: bytes | None = None,
    filename: str = "phone.jpg",
    content_type: str = "image/jpeg",
    role: str | None = None,
):
    if data is None:
        # 默认上传每次都换颜色：内容去重会把两份相同的字节合并成一条记录，
        # 需要“两次不同上传”的用例必须给不同内容。步长取素数，256 次内不重复；
        # 相邻色值太小会被 JPEG 量化抹平，所以不用 +1。
        data = make_image(
            image_format="JPEG", color=(next(_unique_color) * 37 % 256, 30, 30)
        )
    files = {"file": (filename, data, content_type)}
    form = {"intended_role": role} if role else None
    return client.post("/api/v1/inbox/images", files=files, data=form)


def upload_ok(client: TestClient, **kwargs) -> dict:
    response = upload_inbox(client, **kwargs)
    assert response.status_code == 201, response.text
    return response.json()["data"]["image"]


def jpeg_with_orientation(size: tuple[int, int], orientation: int) -> bytes:
    buffer = io.BytesIO()
    image = Image.new("RGB", size, (30, 60, 90))
    exif = image.getexif()
    exif[274] = orientation
    image.save(buffer, format="JPEG", exif=exif)
    return buffer.getvalue()


def heic_image(size: tuple[int, int] = (160, 120)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (10, 120, 200)).save(
        buffer, format="HEIF", quality=90
    )
    return buffer.getvalue()


def test_upload_lands_in_inbox_without_touching_kits(
    client: TestClient, settings: Settings
) -> None:
    image = upload_ok(client)

    assert image["source_format"] == "JPEG"
    assert image["content_type"] == "image/jpeg"
    assert image["intended_role"] is None
    assert image["size_bytes"] > 0
    assert image["relative_url"] == f"/api/v1/files/{image['file_id']}"
    assert image["thumbnail_url"] == (
        f"/api/v1/inbox/images/{image['file_id']}/thumbnail"
    )

    records = json.loads(
        (settings.data_dir / "file_registry.json").read_text(encoding="utf-8")
    )
    record = records[image["file_id"]]
    assert record["kit_id"] is None
    assert record["relative_path"].startswith("inbox/images/")

    original = client.get(image["relative_url"])
    assert original.status_code == 200
    assert original.headers["content-type"] == "image/jpeg"

    thumbnail = client.get(image["thumbnail_url"])
    assert thumbnail.status_code == 200
    assert thumbnail.headers["content-type"] == "image/jpeg"
    assert thumbnail.content[:2] == b"\xff\xd8"


def test_duplicate_upload_reuses_existing_image(
    client: TestClient, settings: Settings
) -> None:
    """同一份内容重复上传只留一条记录，不重复落盘。"""

    payload = make_image(image_format="JPEG", color=(11, 22, 33))
    first = upload_inbox(client, data=payload).json()["data"]
    assert first["duplicate"] is False

    again = upload_inbox(client, data=payload).json()["data"]

    assert again["duplicate"] is True
    assert again["image"]["file_id"] == first["image"]["file_id"]
    assert again["image"]["relative_url"] == first["image"]["relative_url"]
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 1
    assert len(list((settings.data_dir / "inbox" / "images").iterdir())) == 1
    assert len(list((settings.data_dir / "inbox" / "thumbnails").iterdir())) == 1


def test_different_content_is_not_deduplicated(client: TestClient) -> None:
    first = upload_ok(client, data=make_image(image_format="JPEG", color=(1, 2, 3)))
    second = upload_ok(client, data=make_image(image_format="JPEG", color=(4, 5, 6)))

    assert first["file_id"] != second["file_id"]
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 2


def test_duplicate_after_delete_creates_new_record(client: TestClient) -> None:
    payload = make_image(image_format="JPEG", color=(9, 8, 7))
    first = upload_ok(client, data=payload)
    assert client.delete(f"/api/v1/inbox/images/{first['file_id']}").status_code == 204

    again = upload_ok(client, data=payload)

    assert again["file_id"] != first["file_id"]
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 1


def test_duplicate_after_assign_creates_new_record(client: TestClient) -> None:
    """图已分配进套件后池里没有记录，再传同一张应照常新建。"""

    kit = create_kit(client)
    payload = make_image(image_format="JPEG", color=(7, 7, 7))
    first = upload_ok(client, data=payload)
    assigned = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={"image_ids": [first["file_id"]], "role": "detection"},
    )
    assert assigned.status_code == 201, assigned.text

    again = upload_ok(client, data=payload)

    assert again["file_id"] != first["file_id"]
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 1


def test_returned_image_participates_in_dedup(client: TestClient) -> None:
    """退回池子的图带上内容哈希，同内容再上传会复用而不是新增。"""

    kit = create_kit(client)
    payload = make_image(image_format="JPEG", color=(21, 21, 21))
    image = upload_detection_image(
        client, kit["id"], data=payload, filename="board.jpg", content_type="image/jpeg"
    )["image"]
    assert client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}").status_code == 200

    again = upload_inbox(client, data=payload).json()["data"]

    assert again["duplicate"] is True
    assert again["image"]["file_id"] == image["id"]


def test_startup_purges_expired_inbox_images(
    client: TestClient, settings: Settings
) -> None:
    """启动生命周期就清理过期图，不再只靠列表/上传入口的惰性清理。"""

    image = upload_ok(client)
    index_path = settings.data_dir / "inbox" / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index[image["file_id"]]["uploaded_at"] = (
        datetime.now().astimezone() - timedelta(days=8)
    ).isoformat()
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

    with TestClient(create_app(settings)):
        # 只读索引与磁盘，不调用列表接口，避免惰性清理冒充启动清理。
        assert json.loads(index_path.read_text(encoding="utf-8")) == {}
        assert list((settings.data_dir / "inbox" / "images").iterdir()) == []


def test_exif_orientation_reports_rotated_size(client: TestClient) -> None:
    # Orientation=6 表示需要顺时针旋转 90 度，实际像素是竖图。
    image = upload_ok(
        client, data=jpeg_with_orientation((120, 90), 6), filename="rot.jpg"
    )

    assert (image["width"], image["height"]) == (90, 120)


def test_heic_is_transcoded_to_jpeg(client: TestClient) -> None:
    image = upload_ok(
        client,
        data=heic_image((160, 120)),
        filename="IMG_0001.HEIC",
        content_type="image/heic",
    )

    assert image["source_format"] == "HEIF"
    assert image["content_type"] == "image/jpeg"
    assert (image["width"], image["height"]) == (160, 120)
    assert image["original_filename"] == "IMG_0001.HEIC"

    downloaded = client.get(image["relative_url"])
    assert downloaded.headers["content-type"] == "image/jpeg"
    assert downloaded.content[:2] == b"\xff\xd8"


def test_unlimited_settings_accept_large_image(tmp_path) -> None:
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
    )
    assert settings.max_upload_bytes == 0
    assert settings.max_image_pixels == 0

    with TestClient(create_app(settings)) as local:
        # 300 万像素，超过 conftest 里 10 万的限制，默认配置下应直接通过。
        image = upload_ok(local, data=make_image(size=(2000, 1500)))

    assert (image["width"], image["height"]) == (2000, 1500)


def test_list_filters_by_role_and_sorts_newest_first(client: TestClient) -> None:
    standard = upload_ok(client, role="standard")
    later = upload_ok(client)

    everything = client.get("/api/v1/inbox/images").json()
    assert everything["meta"] == {"total": 2, "limit": 50, "offset": 0}
    assert [item["file_id"] for item in everything["data"]] == [
        later["file_id"],
        standard["file_id"],
    ]

    filtered = client.get("/api/v1/inbox/images", params={"role": "standard"}).json()
    assert [item["file_id"] for item in filtered["data"]] == [standard["file_id"]]

    paginated = client.get(
        "/api/v1/inbox/images", params={"limit": 1, "offset": 1}
    ).json()
    assert paginated["meta"]["total"] == 2
    assert [item["file_id"] for item in paginated["data"]] == [standard["file_id"]]


def test_delete_removes_file_and_index(
    client: TestClient, settings: Settings
) -> None:
    image = upload_ok(client)

    assert client.delete(f"/api/v1/inbox/images/{image['file_id']}").status_code == 204
    assert client.delete(f"/api/v1/inbox/images/{image['file_id']}").status_code == 404
    assert client.get(image["relative_url"]).status_code == 404
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 0

    thumbnails = settings.data_dir / "inbox" / "thumbnails"
    assert list(thumbnails.iterdir()) == []


def test_assign_detection_moves_images_into_kit(
    client: TestClient, settings: Settings
) -> None:
    kit = create_kit(client)
    first = upload_ok(client)
    second = upload_ok(client)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={
            "image_ids": [first["file_id"], second["file_id"]],
            "role": "detection",
        },
    )

    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["role"] == "detection"
    assert [image["kind"] for image in data["images"]] == [
        "detection_uploaded",
        "detection_uploaded",
    ]

    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 0
    listed = client.get(f"/api/v1/kits/{kit['id']}/images").json()
    assert listed["meta"]["total"] == 2

    upload_dir = settings.data_dir / "kits" / kit["id"] / "detection" / "uploads"
    assert len(list(upload_dir.iterdir())) == 2
    assert list((settings.data_dir / "inbox" / "images").iterdir()) == []


def test_assign_standard_switches_kit_standard_image(
    client: TestClient, settings: Settings
) -> None:
    kit = create_kit(client)
    image = upload_ok(client, role="standard")

    response = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={"image_ids": [image["file_id"]], "role": "standard"},
    )

    assert response.status_code == 201, response.text
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == image["file_id"]
    assert detail["standard_template"] is None

    records = json.loads(
        (settings.data_dir / "file_registry.json").read_text(encoding="utf-8")
    )
    assert records[image["file_id"]]["kit_id"] == kit["id"]
    assert records[image["file_id"]]["relative_path"].startswith(
        f"kits/{kit['id']}/standard/uploads/"
    )


def test_assign_standard_requires_exactly_one_image(client: TestClient) -> None:
    kit = create_kit(client)
    first = upload_ok(client)
    second = upload_ok(client)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={"image_ids": [first["file_id"], second["file_id"]], "role": "standard"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 2


def test_assign_unknown_image_returns_404(client: TestClient) -> None:
    kit = create_kit(client)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={
            "image_ids": ["11111111-1111-1111-1111-111111111111"],
            "role": "detection",
        },
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "inbox_image_not_found"


def test_assign_to_unknown_kit_returns_404(client: TestClient) -> None:
    image = upload_ok(client)

    response = client.post(
        "/api/v1/kits/11111111-1111-1111-1111-111111111111/inbox-images",
        json={"image_ids": [image["file_id"]], "role": "detection"},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "kit_not_found"
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 1


def test_expired_images_are_purged_on_list(
    client: TestClient, settings: Settings
) -> None:
    image = upload_ok(client)
    index_path = settings.data_dir / "inbox" / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index[image["file_id"]]["uploaded_at"] = (
        datetime.now().astimezone() - timedelta(days=8)
    ).isoformat()
    index_path.write_text(
        json.dumps(index, ensure_ascii=False), encoding="utf-8"
    )

    listed = client.get("/api/v1/inbox/images").json()

    assert listed["meta"]["total"] == 0
    assert client.get(image["relative_url"]).status_code == 404
    assert list((settings.data_dir / "inbox" / "thumbnails").iterdir()) == []


def test_returned_image_can_be_reassigned(client: TestClient) -> None:
    """删图退回未分配池后能原样分配给套件，file_id 与 URL 不变。"""

    kit = create_kit(client)
    image = upload_detection_image(client, kit["id"])["image"]

    deleted = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")
    assert deleted.status_code == 200, deleted.text

    assigned = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={"image_ids": [image["id"]], "role": "detection"},
    )

    assert assigned.status_code == 201, assigned.text
    assert assigned.json()["data"]["images"][0]["id"] == image["id"]
    listed = client.get(f"/api/v1/kits/{kit['id']}/images").json()
    assert [item["id"] for item in listed["data"]] == [image["id"]]
    assert client.get(image["relative_url"]).status_code == 200
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 0


def test_returned_image_restarts_inbox_retention(
    client: TestClient, settings: Settings
) -> None:
    """退回池子的图从退回时刻重新计 7 天，不按原上传时间过期。"""

    kit = create_kit(client)
    image = upload_detection_image(client, kit["id"])["image"]
    # 模拟这张图很早就进了套件：登记时间改成 30 天前。
    registry_path = settings.file_registry_path
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    registry[image["id"]]["created_at"] = (
        datetime.now().astimezone() - timedelta(days=30)
    ).isoformat()
    registry_path.write_text(
        json.dumps(registry, ensure_ascii=False), encoding="utf-8"
    )

    assert (
        client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}").status_code
        == 200
    )

    # 列表入口会顺带清理过期图；退回时刻是刚刚，所以必须还在。
    listed = client.get("/api/v1/inbox/images").json()
    assert [item["file_id"] for item in listed["data"]] == [image["id"]]
    uploaded_at = datetime.fromisoformat(listed["data"][0]["uploaded_at"])
    assert datetime.now().astimezone() - uploaded_at < timedelta(minutes=1)


def test_assign_standard_rejected_for_published_kit(client: TestClient) -> None:
    kit = create_kit(client)
    standard = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    add_confirmed_annotation(client, kit["id"], standard["id"])
    assert client.post(f"/api/v1/kits/{kit['id']}/publish").status_code == 200

    inbox_image = upload_ok(client, role="standard")
    response = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={"image_ids": [inbox_image["file_id"]], "role": "standard"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"
    # 分配被拒时未分配池里的图保持原样。
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 1


def test_assign_detection_rejected_for_published_kit(client: TestClient) -> None:
    kit = create_kit(client)
    standard = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]
    add_confirmed_annotation(client, kit["id"], standard["id"])
    assert client.post(f"/api/v1/kits/{kit['id']}/publish").status_code == 200

    inbox_image = upload_ok(client, role="detection")
    response = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={"image_ids": [inbox_image["file_id"]], "role": "detection"},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 1
