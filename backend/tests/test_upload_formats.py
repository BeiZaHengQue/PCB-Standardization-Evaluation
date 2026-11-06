"""图片解码与转码：手机相册常见格式、EXIF 朝向、透明图与上传限制。

这些能力原先在未分配池上传入口上验证；池退场后仍由套件内直传使用，
这里改走 ``POST /kits/{id}/images``（待测图直传），断言保持不变。
"""

from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.config.settings import Settings
from backend.main import create_app
from backend.tests.helpers import create_kit, make_image


def upload_ok(
    client: TestClient,
    kit_id: str,
    *,
    data: bytes,
    filename: str = "phone.jpg",
    content_type: str = "image/jpeg",
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/images",
        files={"file": (filename, data, content_type)},
    )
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


def test_exif_orientation_reports_rotated_size(client: TestClient) -> None:
    # Orientation=6 表示需要顺时针旋转 90 度，实际像素是竖图。
    kit = create_kit(client)
    image = upload_ok(
        client,
        kit["id"],
        data=jpeg_with_orientation((120, 90), 6),
        filename="rot.jpg",
    )

    assert (image["width"], image["height"]) == (90, 120)


def test_heic_is_transcoded_to_jpeg(client: TestClient) -> None:
    kit = create_kit(client)
    image = upload_ok(
        client,
        kit["id"],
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
    kit = create_kit(client)
    image = upload_ok(
        client,
        kit["id"],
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
    kit = create_kit(client)
    buffer = io.BytesIO()
    Image.new("RGBA", (40, 30), (200, 30, 30, 0)).save(
        buffer, format="WEBP"
    )
    image = upload_ok(
        client,
        kit["id"],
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
        kit = create_kit(local)
        # 300 万像素，超过 conftest 里 10 万的限制，默认配置下应直接通过。
        image = upload_ok(
            local, kit["id"], data=make_image(size=(2000, 1500))
        )

    assert (image["width"], image["height"]) == (2000, 1500)
