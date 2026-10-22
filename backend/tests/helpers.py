from __future__ import annotations

import io

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image


def make_pcb_canvas(width: int = 900, height: int = 700, seed: int = 7) -> np.ndarray:
    """合成带焊盘、走线、器件和丝印的 PCB 图像，供视觉模块测试使用。"""

    rng = np.random.default_rng(seed)
    image = np.full((height, width, 3), (28, 52, 34), dtype=np.uint8)

    # 焊盘、走线、器件和丝印，外加全图纹理，保证裁切后仍有足够特征点。
    for _ in range(160):
        x1, y1 = int(rng.integers(0, width)), int(rng.integers(0, height))
        x2, y2 = int(rng.integers(0, width)), int(rng.integers(0, height))
        cv2.line(image, (x1, y1), (x2, y2), (60, 170, 90), 1, cv2.LINE_AA)
    for _ in range(70):
        x, y = int(rng.integers(0, width - 40)), int(rng.integers(0, height - 30))
        w, h = int(rng.integers(8, 40)), int(rng.integers(8, 30))
        cv2.rectangle(image, (x, y), (x + w, y + h), (25, 25, 190), -1)
        cv2.rectangle(image, (x + 2, y + 2), (x + w - 2, y + h - 2), (110, 110, 110), -1)
    for _ in range(90):
        x, y = int(rng.integers(0, width)), int(rng.integers(0, height))
        cv2.circle(image, (x, y), int(rng.integers(2, 7)), (210, 190, 40), -1)
    for index in range(50):
        x, y = int(rng.integers(0, width - 60)), int(rng.integers(20, height - 10))
        cv2.putText(
            image,
            f"R{index + 1}",
            (x, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.45,
            (230, 230, 230),
            1,
            cv2.LINE_AA,
        )
    texture = rng.normal(0, 5, image.shape).astype(np.float32)
    return np.clip(image.astype(np.float32) + texture, 0, 255).astype(np.uint8)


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
