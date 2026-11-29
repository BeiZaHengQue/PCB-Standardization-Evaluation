from __future__ import annotations

import json
from datetime import datetime, timedelta
from uuid import uuid4

from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.storage.kit_store import KitStore
from backend.tests.helpers import (
    add_confirmed_annotation,
    create_kit,
    make_image,
    mark_standard_prepared,
    upload_detection_image,
    upload_standard_image,
)


def test_upload_png_saves_file_and_updates_kit(
    client: TestClient, settings: Settings
) -> None:
    kit = create_kit(client)
    image_bytes = make_image(size=(80, 60))

    response = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("pcb.png", image_bytes, "image/png")},
        data={"auto_annotate": "true"},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["request_id"] == response.headers["x-request-id"]
    data = body["data"]
    image = data["image"]
    assert image["kind"] == "standard_uploaded"
    assert image["original_filename"] == "pcb.png"
    assert image["content_type"] == "image/png"
    assert (image["width"], image["height"]) == (80, 60)
    assert image["relative_url"] == f"/api/v1/files/{image['id']}"
    assert data["annotation_job"] is None
    # 测试环境的 project_root 下没有模型权重，自动标注启动失败只提示。
    assert [warning["code"] for warning in data["warnings"]] == [
        "model_not_ready"
    ]

    downloaded = client.get(image["relative_url"])
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "image/png"
    assert downloaded.content == image_bytes
    assert downloaded.headers["x-content-type-options"] == "nosniff"

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"] == image

    upload_dir = settings.data_dir / "kits" / kit["id"] / "standard" / "uploads"
    stored = next(upload_dir.glob(f"upload_*_{image['id'][:8]}.png"))
    assert stored.is_file()

    listed = client.get(f"/api/v1/kits/{kit['id']}/images").json()
    assert listed["meta"] == {"total": 1, "limit": 50, "offset": 0}
    assert listed["data"] == [image]


def test_upload_with_auto_annotate_false_has_no_warning(client: TestClient) -> None:
    kit = create_kit(client)

    data = upload_standard_image(client, kit["id"], auto_annotate=False)

    assert data["annotation_job"] is None
    assert data["warnings"] == []


def test_upload_jpeg_uses_detected_format(client: TestClient) -> None:
    kit = create_kit(client)

    data = upload_standard_image(
        client,
        kit["id"],
        data=make_image(image_format="JPEG"),
        filename="pcb.jpg",
        content_type="image/jpeg",
    )

    assert data["image"]["content_type"] == "image/jpeg"
    assert data["image"]["relative_url"].endswith(data["image"]["id"])


def test_actual_decode_wins_over_declared_content_type(client: TestClient) -> None:
    kit = create_kit(client)

    data = upload_standard_image(
        client,
        kit["id"],
        data=make_image(),
        filename="pcb.bin",
        content_type="application/octet-stream",
    )

    assert data["image"]["content_type"] == "image/png"


def test_upload_rejects_corrupt_and_empty_files(client: TestClient) -> None:
    kit = create_kit(client)

    corrupt = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("pcb.png", b"not an image", "image/png")},
    )
    assert corrupt.status_code == 422
    assert corrupt.json()["error"]["code"] == "image_decode_failed"

    empty = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("pcb.png", b"", "image/png")},
    )
    assert empty.status_code == 422
    assert empty.json()["error"]["code"] == "image_decode_failed"


def test_upload_rejects_unsupported_image_format(client: TestClient) -> None:
    kit = create_kit(client)

    # PPM 能被 PIL 识别但不在兼容白名单里；GIF/WebP 等手机常见格式已支持转码。
    response = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("pcb.ppm", make_image(image_format="PPM"), "image/x-portable-pixmap")},
    )

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "file_type_not_supported"
    assert response.json()["error"]["details"]["detected_format"] == "PPM"


def test_upload_rejects_too_many_bytes(client: TestClient) -> None:
    kit = create_kit(client)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("big.png", b"x" * 1_000_001, "image/png")},
    )

    assert response.status_code == 413
    error = response.json()["error"]
    assert error["code"] == "file_too_large"
    assert error["details"]["max_bytes"] == 1_000_000


def test_upload_rejects_too_many_pixels(client: TestClient) -> None:
    kit = create_kit(client)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("huge.png", make_image(size=(400, 300)), "image/png")},
    )

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "image_decode_failed"
    assert error["details"]["max_pixels"] == 100_000


def test_upload_requires_existing_kit(client: TestClient) -> None:
    response = client.post(
        f"/api/v1/kits/{uuid4()}/standard-image",
        files={"file": ("pcb.png", make_image(), "image/png")},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "kit_not_found"


def test_original_filename_is_sanitized(client: TestClient, settings: Settings) -> None:
    kit = create_kit(client)

    data = upload_standard_image(
        client,
        kit["id"],
        filename="C:\\evil\\..\\pcb.png",
    )

    assert data["image"]["original_filename"] == "pcb.png"
    upload_dir = settings.data_dir / "kits" / kit["id"] / "standard" / "uploads"
    names = [path.name for path in upload_dir.iterdir()]
    assert len(names) == 1
    assert names[0].startswith("upload_")
    assert names[0].endswith(f"_{data['image']['id'][:8]}.png")


def test_reupload_moves_old_standard_image_to_trash(
    client: TestClient,
) -> None:
    """换标准图：套件里只留新图，旧图进图片回收站（标准类）。"""

    kit = create_kit(client)

    first = upload_standard_image(
        client, kit["id"], data=make_image(color=(255, 0, 0))
    )["image"]
    second = upload_standard_image(
        client, kit["id"], data=make_image(color=(0, 0, 255))
    )["image"]

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == second["id"]
    assert detail["status"] == "annotating"

    listed = client.get(f"/api/v1/kits/{kit['id']}/images").json()
    assert listed["meta"]["total"] == 1
    assert {image["id"] for image in listed["data"]} == {second["id"]}

    # 旧图不进任何池，而是进图片回收站；原 URL 随之失效。
    assert client.get(first["relative_url"]).status_code == 404

    trash = client.get(
        f"/api/v1/kits/{kit['id']}/images/trash",
        params={"kind": "standard"},
    ).json()
    assert trash["meta"]["total"] == 1
    entry = trash["data"][0]
    assert entry["kind"] == "standard"
    assert entry["source"] == "replace_standard"
    assert entry["image_id"] == first["id"]
    assert client.get(entry["thumbnail_url"]).status_code == 200
    assert client.get(second["relative_url"]).content == make_image(color=(0, 0, 255))


def test_delete_kit_removes_images_and_registry(client: TestClient, settings: Settings) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"])["image"]
    upload_dir = settings.data_dir / "kits" / kit["id"] / "standard" / "uploads"
    stored = next(upload_dir.glob(f"upload_*_{image['id'][:8]}.png"))
    assert stored.is_file()

    assert client.delete(f"/api/v1/kits/{kit['id']}").status_code == 200

    assert not stored.exists()
    assert client.get(image["relative_url"]).status_code == 404


def test_file_endpoint_not_found_and_invalid_id(client: TestClient) -> None:
    missing = client.get(f"/api/v1/files/{uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "file_not_found"

    invalid = client.get("/api/v1/files/not-a-uuid")
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "validation_error"


def test_list_images_paginates(client: TestClient) -> None:
    kit = create_kit(client)
    # 套件只装一张标准图；待测图另走待测图入口，否则每传一张就会把上一张退池。
    upload_standard_image(client, kit["id"], data=make_image(color=(255, 0, 0)))
    for color in ((0, 255, 0), (0, 0, 255), (255, 255, 0)):
        upload_detection_image(client, kit["id"], data=make_image(color=color))

    page = client.get(
        f"/api/v1/kits/{kit['id']}/images", params={"limit": 2, "offset": 1}
    ).json()

    assert page["meta"] == {"total": 4, "limit": 2, "offset": 1}
    assert len(page["data"]) == 2


def test_upload_detection_image_keeps_standard_references(
    client: TestClient, settings: Settings
) -> None:
    kit = create_kit(client)
    standard = upload_standard_image(client, kit["id"])["image"]
    board_bytes = make_image(size=(90, 70), color=(0, 180, 0))
    detection = upload_detection_image(
        client, kit["id"], data=board_bytes, filename="board.png"
    )["image"]

    assert detection["kind"] == "detection_uploaded"
    assert detection["original_filename"] == "board.png"
    assert detection["content_type"] == "image/png"
    assert (detection["width"], detection["height"]) == (90, 70)
    assert client.get(detection["relative_url"]).content == board_bytes

    # 待测图单独落在 detection/uploads，不动标准图目录与套件引用。
    upload_dir = settings.data_dir / "kits" / kit["id"] / "detection" / "uploads"
    stored = next(upload_dir.glob(f"upload_*_{detection['id'][:8]}.png"))
    assert stored.is_file()

    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == standard["id"]
    assert detail.get("standard_template") is None

    listed = client.get(f"/api/v1/kits/{kit['id']}/images").json()
    assert listed["meta"]["total"] == 2
    assert {image["id"] for image in listed["data"]} == {
        standard["id"],
        detection["id"],
    }


def test_upload_detection_image_validates_input(client: TestClient) -> None:
    kit = create_kit(client)

    corrupt = client.post(
        f"/api/v1/kits/{kit['id']}/images",
        files={"file": ("board.png", b"not an image", "image/png")},
    )
    assert corrupt.status_code == 422
    assert corrupt.json()["error"]["code"] == "image_decode_failed"

    missing_kit = client.post(
        f"/api/v1/kits/{uuid4()}/images",
        files={"file": ("board.png", make_image(), "image/png")},
    )
    assert missing_kit.status_code == 404
    assert missing_kit.json()["error"]["code"] == "kit_not_found"

    assert client.get(f"/api/v1/kits/{kit['id']}/images").json()["data"] == []


def test_detection_upload_rolls_back_when_registration_fails(
    settings: Settings, monkeypatch
) -> None:
    def fail_add_image(*args, **kwargs) -> None:
        raise OSError("磁盘写入失败")

    with TestClient(
        create_app(settings), raise_server_exceptions=False
    ) as failing_client:
        kit = create_kit(failing_client)
        monkeypatch.setattr(KitStore, "add_image", fail_add_image)

        response = failing_client.post(
            f"/api/v1/kits/{kit['id']}/images",
            files={"file": ("board.png", make_image(), "image/png")},
        )

        assert response.status_code == 500
        assert response.json()["error"]["code"] == "internal_error"
        upload_dir = (
            settings.data_dir / "kits" / kit["id"] / "detection" / "uploads"
        )
        assert not upload_dir.exists() or not any(upload_dir.iterdir())
        assert (
            failing_client.get(
                f"/api/v1/kits/{kit['id']}/images"
            ).json()["data"]
            == []
        )


def test_declared_png_with_truncated_data_is_rejected(client: TestClient) -> None:
    kit = create_kit(client)
    full = make_image()
    truncated = full[: len(full) // 2]

    response = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("truncated.png", truncated, "image/png")},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "image_decode_failed"


def test_import_standard_image_from_registered_file(
    client: TestClient, settings: Settings
) -> None:
    """电脑摄像头拍照后，用已登记文件导入标准图。"""

    source_kit = create_kit(client, name="拍照来源套件")
    image_bytes = make_image(size=(90, 70))
    uploaded = upload_standard_image(
        client, source_kit["id"], data=image_bytes, auto_annotate=False
    )
    target_kit = create_kit(client, name="导入目标套件")

    response = client.post(
        f"/api/v1/kits/{target_kit['id']}/standard-image/from-file",
        json={"file_id": uploaded["image"]["id"], "auto_annotate": False},
    )

    assert response.status_code == 201, response.text
    data = response.json()["data"]
    image = data["image"]
    assert image["id"] != uploaded["image"]["id"]
    assert image["kind"] == "standard_uploaded"
    assert image["original_filename"] == "pcb.png"
    assert data["annotation_job"] is None
    detail = client.get(f"/api/v1/kits/{target_kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == image["id"]


def test_import_detection_image_from_registered_file(
    client: TestClient,
) -> None:
    source_kit = create_kit(client, name="拍照来源套件")
    uploaded = upload_standard_image(
        client, source_kit["id"], auto_annotate=False
    )
    target_kit = create_kit(client, name="导入目标套件")

    response = client.post(
        f"/api/v1/kits/{target_kit['id']}/images/from-file",
        json={"file_id": uploaded["image"]["id"]},
    )

    assert response.status_code == 201, response.text
    image = response.json()["data"]["image"]
    assert image["kind"] == "detection_uploaded"
    assert image["id"] != uploaded["image"]["id"]


def test_import_from_file_rejects_unknown_file(client: TestClient) -> None:
    kit = create_kit(client)

    response = client.post(
        f"/api/v1/kits/{kit['id']}/images/from-file",
        json={"file_id": str(uuid4())},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "file_not_found"


def test_delete_detection_image_moves_to_trash(
    client: TestClient, settings: Settings
) -> None:
    """删除待测图 = 进图片回收站：文件移走、URL 失效、保留期内可还原。"""

    kit = create_kit(client)
    image = upload_detection_image(client, kit["id"])["image"]
    upload_dir = settings.data_dir / "kits" / kit["id"] / "detection" / "uploads"
    stored = next(upload_dir.glob(f"upload_*_{image['id'][:8]}.png"))

    response = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["deleted"] is True
    assert data["trashed"] is True
    assert data["kit_id"] == kit["id"]
    assert data["image_id"] == image["id"]
    assert data["kind"] == "detection"
    assert data["entry_id"]
    assert data["removed_annotations"] == 0
    assert data["removed_preparations"] == 0
    # 原文件已离开套件目录，登记注销，原 URL 不再可用。
    assert not stored.exists()
    assert client.get(image["relative_url"]).status_code == 404
    listed = client.get(f"/api/v1/kits/{kit['id']}/images").json()
    assert listed["meta"]["total"] == 0

    trash = client.get(f"/api/v1/kits/{kit['id']}/images/trash").json()
    assert trash["meta"]["total"] == 1
    entry = trash["data"][0]
    assert entry["entry_id"] == data["entry_id"]
    assert entry["image_id"] == image["id"]
    assert entry["source"] == "delete"
    assert entry["deleted_at"]
    assert entry["expires_at"]
    assert client.get(entry["thumbnail_url"]).status_code == 200


def test_restore_detection_image_from_trash(
    client: TestClient, settings: Settings
) -> None:
    """还原待测图：image_id 与文件路径不变，重新出现在套件列表。"""

    kit = create_kit(client)
    image = upload_detection_image(client, kit["id"])["image"]
    deleted = client.delete(
        f"/api/v1/kits/{kit['id']}/images/{image['id']}"
    ).json()["data"]

    response = client.post(
        f"/api/v1/kits/{kit['id']}/images/trash/{deleted['entry_id']}/restore"
    )

    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "restored": True,
        "entry_id": deleted["entry_id"],
        "image_id": image["id"],
        "kind": "detection",
    }
    listed = client.get(f"/api/v1/kits/{kit['id']}/images").json()["data"]
    assert [item["id"] for item in listed] == [image["id"]]
    assert client.get(image["relative_url"]).status_code == 200
    assert (
        client.get(f"/api/v1/kits/{kit['id']}/images/trash").json()["meta"][
            "total"
        ]
        == 0
    )


def test_restore_standard_image_swaps_out_current(
    client: TestClient,
) -> None:
    """还原旧标准图：当前标准图进回收站，旧图重新成为标准图。"""

    kit = create_kit(client)
    first = upload_standard_image(
        client, kit["id"], data=make_image(color=(255, 0, 0)), auto_annotate=False
    )["image"]
    upload_standard_image(
        client, kit["id"], data=make_image(color=(0, 0, 255)), auto_annotate=False
    )
    trash = client.get(
        f"/api/v1/kits/{kit['id']}/images/trash",
        params={"kind": "standard"},
    ).json()["data"]
    assert len(trash) == 1
    old_entry = trash[0]

    response = client.post(
        f"/api/v1/kits/{kit['id']}/images/trash/{old_entry['entry_id']}/restore"
    )

    assert response.status_code == 200, response.text
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == first["id"]
    assert detail["standard_template"] is None
    # 当前标准图被换下，回收站里仍有 1 条（标准类）。
    remaining = client.get(
        f"/api/v1/kits/{kit['id']}/images/trash",
        params={"kind": "standard"},
    ).json()["data"]
    assert len(remaining) == 1
    assert remaining[0]["image_id"] != first["id"]
    assert client.get(first["relative_url"]).status_code == 200


def test_purge_image_trash_entry(client: TestClient) -> None:
    """彻底删除回收站条目后不可再还原。"""

    kit = create_kit(client)
    image = upload_detection_image(client, kit["id"])["image"]
    deleted = client.delete(
        f"/api/v1/kits/{kit['id']}/images/{image['id']}"
    ).json()["data"]

    response = client.delete(
        f"/api/v1/kits/{kit['id']}/images/trash/{deleted['entry_id']}"
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"] == {
        "deleted": True,
        "entry_id": deleted["entry_id"],
    }
    assert (
        client.get(f"/api/v1/kits/{kit['id']}/images/trash").json()["meta"][
            "total"
        ]
        == 0
    )
    missing = client.post(
        f"/api/v1/kits/{kit['id']}/images/trash/{deleted['entry_id']}/restore"
    )
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "image_trash_entry_not_found"


def test_duplicate_detection_upload_reuses_existing_image(
    client: TestClient,
) -> None:
    """同套件同内容重复上传：200 + duplicate，不产生第二条记录。"""

    kit = create_kit(client)
    board = make_image(color=(0, 180, 0))

    first = upload_detection_image(client, kit["id"], data=board)
    again = client.post(
        f"/api/v1/kits/{kit['id']}/images",
        files={"file": ("board.png", board, "image/png")},
    )

    assert first["duplicate"] is False
    assert again.status_code == 200, again.text
    data = again.json()["data"]
    assert data["duplicate"] is True
    assert data["image"]["id"] == first["image"]["id"]
    assert client.get(f"/api/v1/kits/{kit['id']}/images").json()["meta"][
        "total"
    ] == 1


def test_duplicate_standard_upload_reuses_existing_image(
    client: TestClient,
) -> None:
    """标准图重复上传：复用当前标准图，不重新替换模板。"""

    kit = create_kit(client)
    standard = make_image(color=(120, 30, 30))
    first = upload_standard_image(
        client, kit["id"], data=standard, auto_annotate=False
    )["image"]

    again = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("pcb.png", standard, "image/png")},
        data={"auto_annotate": "false"},
    )

    assert again.status_code == 200, again.text
    data = again.json()["data"]
    assert data["duplicate"] is True
    assert data["image"]["id"] == first["id"]
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == first["id"]


def test_delete_standard_image_is_rejected(client: TestClient) -> None:
    """标准图只能更换不能删除：直接删返回 409，套件保持不变。"""

    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    add_confirmed_annotation(client, kit["id"], image["id"])

    response = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "standard_image_not_deletable"
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == image["id"]
    assert client.get(image["relative_url"]).status_code == 200


def test_delete_image_removes_related_preparations(
    client: TestClient, settings: Settings
) -> None:
    kit = create_kit(client)
    image = upload_detection_image(client, kit["id"])["image"]

    container = client.app.state.container
    rectified_id = str(uuid4())
    relative_path = f"kits/{kit['id']}/derived/rectified.png"
    rectified = settings.data_dir / relative_path
    rectified.parent.mkdir(parents=True, exist_ok=True)
    rectified.write_bytes(make_image())
    container.registry.register(
        {
            "file_id": rectified_id,
            "kit_id": kit["id"],
            "relative_path": relative_path,
            "content_type": "image/png",
            "original_filename": "rectified.png",
            "created_at": "2026-10-27T00:00:00+08:00",
        }
    )
    container.kit_store.add_preparation(
        kit["id"],
        {
            "id": str(uuid4()),
            "kit_id": kit["id"],
            "source_image_id": image["id"],
            "source_kind": "detection_uploaded",
            "rectified_image_id": rectified_id,
            "rectified_image_url": f"/api/v1/files/{rectified_id}",
        },
    )

    response = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")

    assert response.status_code == 200, response.text
    assert response.json()["data"]["removed_preparations"] == 1
    assert not rectified.exists()
    assert client.get(f"/api/v1/files/{rectified_id}").status_code == 404
    assert container.kit_store.list_preparations(kit["id"]) == []


def test_published_kit_allows_detection_image_changes(
    client: TestClient,
) -> None:
    """已发布套件：待测图可增删，标准图仍锁定。"""

    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    mark_standard_prepared(client, kit["id"])
    add_confirmed_annotation(client, kit["id"], image["id"])
    published = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert published.status_code == 200, published.text

    upload = client.post(
        f"/api/v1/kits/{kit['id']}/images",
        files={"file": ("board.png", make_image(), "image/png")},
    )
    assert upload.status_code == 201, upload.text
    detection_id = upload.json()["data"]["image"]["id"]

    removed = client.delete(
        f"/api/v1/kits/{kit['id']}/images/{detection_id}"
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["data"]["kind"] == "detection"

    # 标准图仍然不能删，也不能换。
    blocked = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "standard_image_not_deletable"
    replace = client.post(
        f"/api/v1/kits/{kit['id']}/standard-image",
        files={"file": ("pcb.png", make_image(), "image/png")},
    )
    assert replace.status_code == 409
    assert replace.json()["error"]["code"] == "kit_published_locked"
    assert client.get(f"/api/v1/kits/{kit['id']}/images").json()["meta"]["total"] == 1

    # 已发布套件的待测图可以退回回收站，也可以从回收站还原。
    trashed = removed.json()["data"]
    restored = client.post(
        f"/api/v1/kits/{kit['id']}/images/trash/{trashed['entry_id']}/restore"
    )
    assert restored.status_code == 200, restored.text
    assert restored.json()["data"]["image_id"] == detection_id


def test_published_kit_rejects_restoring_standard_image(
    client: TestClient,
) -> None:
    """已发布套件的标准侧冻结：回收站里的旧标准图不能还原。"""

    kit = create_kit(client)
    upload_standard_image(
        client, kit["id"], data=make_image(color=(10, 10, 10)), auto_annotate=False
    )
    current = upload_standard_image(
        client, kit["id"], data=make_image(color=(90, 90, 90)), auto_annotate=False
    )["image"]
    mark_standard_prepared(client, kit["id"])
    add_confirmed_annotation(client, kit["id"], current["id"])
    assert client.post(f"/api/v1/kits/{kit['id']}/publish").status_code == 200

    entry = client.get(
        f"/api/v1/kits/{kit['id']}/images/trash",
        params={"kind": "standard"},
    ).json()["data"][0]
    response = client.post(
        f"/api/v1/kits/{kit['id']}/images/trash/{entry['entry_id']}/restore"
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"]["id"] == current["id"]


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
