from __future__ import annotations

import io
import itertools
import json
from datetime import datetime, timedelta

import pytest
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
    role: str | None = "detection",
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
    assert image["intended_role"] == "detection"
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
    assert record["relative_path"].startswith("inbox/detection/images/")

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
    pool = settings.data_dir / "inbox" / "detection"
    assert len(list((pool / "images").iterdir())) == 1
    assert len(list((pool / "thumbnails").iterdir())) == 1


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


def test_trashed_image_can_be_restored_and_dedups(client: TestClient) -> None:
    """删图进回收站；还原后同内容再上传会复用，而不是新增一条。"""

    kit = create_kit(client)
    payload = make_image(image_format="JPEG", color=(21, 21, 21))
    image = upload_detection_image(
        client, kit["id"], data=payload, filename="board.jpg", content_type="image/jpeg"
    )["image"]
    deleted = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")
    assert deleted.status_code == 200, deleted.text
    entry_id = deleted.json()["data"]["entry_id"]

    restored = client.post(
        f"/api/v1/kits/{kit['id']}/images/trash/{entry_id}/restore"
    )
    assert restored.status_code == 200, restored.text

    again = client.post(
        f"/api/v1/kits/{kit['id']}/images",
        files={"file": ("board.jpg", payload, "image/jpeg")},
    )
    assert again.status_code == 200, again.text
    data = again.json()["data"]
    assert data["duplicate"] is True
    assert data["image"]["id"] == image["id"]


def test_startup_purges_expired_inbox_images(
    client: TestClient, settings: Settings
) -> None:
    """启动生命周期就清理过期图，不再只靠列表/上传入口的惰性清理。"""

    image = upload_ok(client)
    index_path = settings.data_dir / "inbox" / "detection" / "index.json"
    index = json.loads(index_path.read_text(encoding="utf-8"))
    index[image["file_id"]]["uploaded_at"] = (
        datetime.now().astimezone() - timedelta(days=8)
    ).isoformat()
    index_path.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")

    with TestClient(create_app(settings)):
        # 只读索引与磁盘，不调用列表接口，避免惰性清理冒充启动清理。
        assert json.loads(index_path.read_text(encoding="utf-8")) == {}
        assert list((settings.data_dir / "inbox" / "detection" / "images").iterdir()) == []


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


def album_image(image_format: str, size: tuple[int, int] = (80, 60)) -> bytes:
    """生成手机相册/聊天软件里常见的格式；MPO 要按多图 JPEG 写。"""

    buffer = io.BytesIO()
    image = Image.new("RGB", size, (10, 120, 200))
    if image_format == "MPO":
        image.save(
            buffer, format="MPO", save_all=True, append_images=[image]
        )
    else:
        image.save(buffer, format=image_format)
    return buffer.getvalue()


@pytest.mark.parametrize(
    "image_format", ["MPO", "WEBP", "AVIF", "GIF", "BMP", "TIFF"]
)
def test_phone_album_formats_are_transcoded_to_jpeg(
    client: TestClient, image_format: str
) -> None:
    image = upload_ok(
        client,
        data=album_image(image_format),
        filename=f"album.{image_format.lower()}",
        content_type=f"image/{image_format.lower()}",
    )

    assert image["source_format"] == image_format
    assert image["content_type"] == "image/jpeg"
    assert (image["width"], image["height"]) == (80, 60)

    downloaded = client.get(image["relative_url"])
    assert downloaded.headers["content-type"] == "image/jpeg"
    assert downloaded.content[:2] == b"\xff\xd8"


def test_transparent_webp_is_composited_on_white(client: TestClient) -> None:
    buffer = io.BytesIO()
    Image.new("RGBA", (40, 30), (200, 30, 30, 0)).save(
        buffer, format="WEBP"
    )
    image = upload_ok(
        client,
        data=buffer.getvalue(),
        filename="transparent.webp",
        content_type="image/webp",
    )

    downloaded = client.get(image["relative_url"])
    with Image.open(io.BytesIO(downloaded.content)) as composited:
        red, green, blue = composited.convert("RGB").getpixel((20, 15))
    # 全透明区域应合成到白底，而不是转码成黑色。
    assert min(red, green, blue) >= 250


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

    thumbnails = settings.data_dir / "inbox" / "detection" / "thumbnails"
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
    assert list((settings.data_dir / "inbox" / "detection" / "images").iterdir()) == []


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
    first = upload_ok(client, role="standard")
    second = upload_ok(client, role="standard")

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
    index_path = settings.data_dir / "inbox" / "detection" / "index.json"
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
    assert list((settings.data_dir / "inbox" / "detection" / "thumbnails").iterdir()) == []


def test_trashed_image_keeps_id_after_restore(client: TestClient) -> None:
    """删图进回收站，从回收站还原回来时 file_id 与 URL 不变。"""

    kit = create_kit(client)
    image = upload_detection_image(client, kit["id"])["image"]

    deleted = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")
    assert deleted.status_code == 200, deleted.text
    entry_id = deleted.json()["data"]["entry_id"]

    listed = client.get(f"/api/v1/kits/{kit['id']}/images/trash").json()["data"]
    assert [entry["entry_id"] for entry in listed] == [entry_id]

    restored = client.post(
        f"/api/v1/kits/{kit['id']}/images/trash/{entry_id}/restore"
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["data"]["image_id"] == image["id"]

    images = client.get(f"/api/v1/kits/{kit['id']}/images").json()
    assert [item["id"] for item in images["data"]] == [image["id"]]
    assert client.get(image["relative_url"]).status_code == 200
    assert client.get(f"/api/v1/kits/{kit['id']}/images/trash").json()["data"] == []


def test_trash_retention_starts_at_delete_time(
    client: TestClient, settings: Settings
) -> None:
    """回收站保留期从删除时刻起算，不按图片原上传时间过期。"""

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

    entries = client.get(f"/api/v1/kits/{kit['id']}/images/trash").json()["data"]
    assert [entry["image_id"] for entry in entries] == [image["id"]]
    deleted_at = datetime.fromisoformat(entries[0]["deleted_at"])
    expires_at = datetime.fromisoformat(entries[0]["expires_at"])
    assert datetime.now().astimezone() - deleted_at < timedelta(minutes=1)
    assert expires_at - deleted_at == timedelta(
        days=settings.trash_retention_days
    )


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


def test_upload_requires_role(client: TestClient) -> None:
    """手机端必须先选标准图还是待测图，图才能落进对应物理池。"""

    response = upload_inbox(client, role=None)

    assert response.status_code == 422


def test_pools_deduplicate_independently(client: TestClient) -> None:
    """去重范围是本池：同一内容进两个池会各存一条，互不合并。"""

    payload = make_image(image_format="JPEG", color=(33, 44, 55))
    standard = upload_inbox(client, data=payload, role="standard").json()["data"]
    detection = upload_inbox(client, data=payload, role="detection").json()["data"]

    assert standard["duplicate"] is False
    assert detection["duplicate"] is False
    assert standard["image"]["file_id"] != detection["image"]["file_id"]
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 2
    assert (
        client.get(
            "/api/v1/inbox/images", params={"role": "standard"}
        ).json()["meta"]["total"]
        == 1
    )
    assert (
        client.get(
            "/api/v1/inbox/images", params={"role": "detection"}
        ).json()["meta"]["total"]
        == 1
    )


def test_standard_pool_image_cannot_be_assigned_as_detection(
    client: TestClient,
) -> None:
    """池之间不搬动：标准池的图不能按待测图分配，反之亦然。"""

    kit = create_kit(client)
    image = upload_ok(client, role="standard")

    response = client.post(
        f"/api/v1/kits/{kit['id']}/inbox-images",
        json={"image_ids": [image["file_id"]], "role": "detection"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "inbox_role_mismatch"
    assert client.get("/api/v1/inbox/images").json()["meta"]["total"] == 1


def test_replacing_standard_image_does_not_return_to_pool(
    client: TestClient,
) -> None:
    """标准图不能直接删；换标准图后旧图进回收站，不进未分配池。"""

    kit = create_kit(client)
    standard = upload_standard_image(
        client, kit["id"], auto_annotate=False
    )["image"]

    deleted = client.delete(f"/api/v1/kits/{kit['id']}/images/{standard['id']}")
    assert deleted.status_code == 409, deleted.text
    assert deleted.json()["error"]["code"] == "standard_image_not_deletable"

    replacement = upload_standard_image(
        client,
        kit["id"],
        data=make_image(color=(5, 90, 200)),
        auto_annotate=False,
    )["image"]
    assert replacement["id"] != standard["id"]

    trash = client.get(
        f"/api/v1/kits/{kit['id']}/images/trash", params={"kind": "standard"}
    ).json()["data"]
    assert [entry["image_id"] for entry in trash] == [standard["id"]]

    assert (
        client.get(
            "/api/v1/inbox/images", params={"role": "standard"}
        ).json()["meta"]["total"]
        == 0
    )
    assert (
        client.get(
            "/api/v1/inbox/images", params={"role": "detection"}
        ).json()["meta"]["total"]
        == 0
    )


def test_legacy_single_pool_is_migrated(tmp_path) -> None:
    """旧版单池索引按角色迁到双池，迁移后旧索引归档、图仍可访问。"""

    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
    )
    settings.ensure_directories()
    legacy_dir = settings.inbox_dir
    (legacy_dir / "images").mkdir(parents=True, exist_ok=True)
    (legacy_dir / "thumbnails").mkdir(parents=True, exist_ok=True)

    payload = make_image(image_format="JPEG", color=(50, 60, 70))
    file_id = "22222222-2222-2222-2222-222222222222"
    stored_name = f"inbox_20261001_{file_id[:8]}.jpg"
    # 保留期内，避免进入列表时被 7 天清理带走。
    uploaded_at = (
        datetime.now().astimezone() - timedelta(days=1)
    ).isoformat()
    (legacy_dir / "images" / stored_name).write_bytes(payload)
    (legacy_dir / "thumbnails" / f"{file_id}.jpg").write_bytes(payload)
    (legacy_dir / "index.json").write_text(
        json.dumps(
            {
                file_id: {
                    "file_id": file_id,
                    "stored_name": stored_name,
                    "original_filename": "old.jpg",
                    "source_format": "JPEG",
                    "content_type": "image/jpeg",
                    "width": 120,
                    "height": 90,
                    "size_bytes": len(payload),
                    "intended_role": "standard",
                    "content_sha256": "",
                    "uploaded_at": uploaded_at,
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    settings.file_registry_path.write_text(
        json.dumps(
            {
                file_id: {
                    "file_id": file_id,
                    "kit_id": None,
                    "relative_path": f"inbox/images/{stored_name}",
                    "content_type": "image/jpeg",
                    "original_filename": "old.jpg",
                    "created_at": uploaded_at,
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    with TestClient(create_app(settings)) as local:
        listed = local.get("/api/v1/inbox/images").json()
        assert [item["file_id"] for item in listed["data"]] == [file_id]
        assert listed["data"][0]["intended_role"] == "standard"
        assert (
            local.get(f"/api/v1/inbox/images/{file_id}/thumbnail").status_code
            == 200
        )

    assert (settings.inbox_pool_dir("standard") / "images" / stored_name).is_file()
    assert (legacy_dir / "index.legacy.json").is_file()
    registry = json.loads(
        settings.file_registry_path.read_text(encoding="utf-8")
    )
    assert registry[file_id]["relative_path"] == (
        f"inbox/standard/images/{stored_name}"
    )
