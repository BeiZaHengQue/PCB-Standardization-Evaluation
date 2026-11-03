from __future__ import annotations

from uuid import uuid4

from fastapi.testclient import TestClient

from backend.config.settings import Settings
from backend.main import create_app
from backend.storage.kit_store import KitStore
from backend.tests.helpers import (
    add_confirmed_annotation,
    create_kit,
    make_image,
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


def test_reupload_retires_old_standard_image_to_pool(
    client: TestClient,
) -> None:
    """换标准图：套件里只留新图，旧图退回标准池等下次分配。"""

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

    # 旧图没被删，只是搬回标准池；文件登记跟着更新，取图仍然 200。
    pooled = client.get(
        "/api/v1/inbox/images", params={"role": "standard"}
    ).json()["data"]
    assert first["id"] in {image["file_id"] for image in pooled}
    assert client.get(first["relative_url"]).status_code == 200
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


def test_delete_detection_image_returns_to_inbox(
    client: TestClient, settings: Settings
) -> None:
    """删除套件图片 = 退回未分配池：文件移走、登记改指向 inbox、URL 仍可访问。"""

    kit = create_kit(client)
    image = upload_detection_image(client, kit["id"])["image"]
    upload_dir = settings.data_dir / "kits" / kit["id"] / "detection" / "uploads"
    stored = next(upload_dir.glob(f"upload_*_{image['id'][:8]}.png"))

    response = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["deleted"] is True
    assert data["returned_to_inbox"] is True
    assert data["kit_id"] == kit["id"]
    assert data["image_id"] == image["id"]
    assert data["was_standard"] is False
    assert data["removed_annotations"] == 0
    assert data["removed_preparations"] == 0
    assert data["inbox_image"]["file_id"] == image["id"]
    assert data["inbox_image"]["intended_role"] == "detection"
    # 原文件已离开套件目录，搬进未分配池，但 file_id 不变，原 URL 仍可用。
    assert not stored.exists()
    assert client.get(image["relative_url"]).status_code == 200
    listed = client.get(f"/api/v1/kits/{kit['id']}/images").json()
    assert listed["meta"]["total"] == 0
    inbox = client.get("/api/v1/inbox/images").json()
    assert [item["file_id"] for item in inbox["data"]] == [image["id"]]
    assert (
        client.get(f"/api/v1/inbox/images/{image['id']}/thumbnail").status_code
        == 200
    )


def test_delete_standard_image_clears_template_and_annotations(
    client: TestClient,
) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    annotation = add_confirmed_annotation(client, kit["id"], image["id"])

    container = client.app.state.container
    raw_kit = container.kit_service.get(kit["id"])
    raw_kit["standard_template"] = {"id": "template-1", "version": 1}
    container.kit_store.save(raw_kit)

    response = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["was_standard"] is True
    assert data["removed_annotations"] == 1
    detail = client.get(f"/api/v1/kits/{kit['id']}").json()["data"]
    assert detail["standard_image"] is None
    assert detail["standard_template"] is None
    assert detail["status"] == "draft"
    assert detail["annotation_summary"]["total"] == 0
    assert (
        client.get(
            f"/api/v1/kits/{kit['id']}/annotations"
        ).json()["meta"]["total"]
        == 0
    )
    assert annotation["image_id"] == image["id"]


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


def test_delete_image_rejects_published_kit(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    add_confirmed_annotation(client, kit["id"], image["id"])
    published = client.post(f"/api/v1/kits/{kit['id']}/publish")
    assert published.status_code == 200, published.text

    response = client.delete(f"/api/v1/kits/{kit['id']}/images/{image['id']}")

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"


def test_published_kit_rejects_detection_image_upload(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_standard_image(client, kit["id"], auto_annotate=False)["image"]
    add_confirmed_annotation(client, kit["id"], image["id"])
    assert client.post(f"/api/v1/kits/{kit['id']}/publish").status_code == 200

    response = client.post(
        f"/api/v1/kits/{kit['id']}/images",
        files={"file": ("board.png", make_image(), "image/png")},
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "kit_published_locked"
    assert client.get(f"/api/v1/kits/{kit['id']}/images").json()["meta"]["total"] == 1
