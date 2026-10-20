from __future__ import annotations

import io

from fastapi.testclient import TestClient
from PIL import Image


def make_image(
    *,
    image_format: str = "PNG",
    size: tuple[int, int] = (64, 48),
    color=(200, 30, 30),
) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=image_format)
    return buffer.getvalue()


def create_kit(client: TestClient, name: str = "八路抢答器") -> dict:
    response = client.post("/api/v1/kits", json={"name": name, "description": ""})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def upload_standard_image(
    client: TestClient,
    kit_id: str,
    *,
    data: bytes | None = None,
    filename: str = "pcb.png",
    content_type: str = "image/png",
    auto_annotate: bool = True,
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/standard-image",
        files={"file": (filename, data if data is not None else make_image(), content_type)},
        data={"auto_annotate": "true" if auto_annotate else "false"},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]
