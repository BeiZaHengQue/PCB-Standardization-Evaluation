from __future__ import annotations

import io
from uuid import uuid4

import cv2
import numpy as np
from fastapi.testclient import TestClient
from PIL import Image

from backend.utils.time import now_iso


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


def make_repetitive_pcb_canvas(
    width: int = 900,
    height: int = 700,
    seed: int = 3,
    spacing: int = 52,
    labels: int = 12,
) -> np.ndarray:
    """重复焊盘阵列的低纹理板，用于验证低内点比例下的拼接稳定性。"""

    rng = np.random.default_rng(seed)
    image = np.full((height, width, 3), (30, 55, 38), dtype=np.uint8)
    for y in range(30, height - 30, spacing):
        for x in range(30, width - 30, spacing):
            cv2.rectangle(image, (x - 7, y - 4), (x + 7, y + 4), (90, 90, 95), -1)
            cv2.rectangle(image, (x - 5, y - 2), (x + 5, y + 2), (30, 25, 170), -1)
    for index in range(labels):
        x = int(rng.integers(20, width - 90))
        y = int(rng.integers(30, height - 20))
        cv2.putText(
            image,
            f"R{index + 1}",
            (x, y),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (230, 230, 230),
            1,
            cv2.LINE_AA,
        )
    texture = rng.normal(0, 3.0, image.shape).astype(np.float32)
    return np.clip(image.astype(np.float32) + texture, 0, 255).astype(np.uint8)


def rotate_with_alpha(
    image: np.ndarray, angle: float, alpha: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """旋转图像并返回有效区域掩码，用于把 PCB 放到背景上。

    ``alpha`` 可选，用来保留异形板自身的轮廓；默认旋转整幅图。
    """

    height, width = image.shape[:2]
    center = (width / 2.0 - 0.5, height / 2.0 - 0.5)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    cos, sin = abs(matrix[0, 0]), abs(matrix[0, 1])
    new_width = int(round(height * sin + width * cos))
    new_height = int(round(height * cos + width * sin))
    matrix[0, 2] += new_width / 2.0 - center[0]
    matrix[1, 2] += new_height / 2.0 - center[1]

    rotated = cv2.warpAffine(
        image, matrix, (new_width, new_height), flags=cv2.INTER_LINEAR, borderValue=(0, 0, 0)
    )
    source_alpha = (
        np.full((height, width), 255, dtype=np.uint8) if alpha is None else alpha
    )
    mask = cv2.warpAffine(
        source_alpha,
        matrix,
        (new_width, new_height),
        flags=cv2.INTER_NEAREST,
        borderValue=0,
    )
    return rotated, mask


def make_board_scene(
    *,
    board_width: int = 720,
    board_height: int = 520,
    canvas_width: int = 1100,
    canvas_height: int = 900,
    background: tuple[int, int, int] = (15, 15, 15),
    angle: float = 0.0,
    offset: tuple[int, int] = (0, 0),
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """把合成 PCB 放到背景上，返回 (场景图, 板面真值掩码)。"""

    board = make_pcb_canvas(board_width, board_height, seed=seed)
    if angle:
        board, board_mask = rotate_with_alpha(board, angle)
    else:
        board_mask = np.full(board.shape[:2], 255, dtype=np.uint8)

    return _place_on_canvas(
        board,
        board_mask,
        canvas_width,
        canvas_height,
        background,
        offset=offset,
    )


def make_dark_component_board_scene(
    *,
    board_width: int = 720,
    board_height: int = 520,
    canvas_width: int = 1100,
    canvas_height: int = 900,
    background: tuple[int, int, int] = (141, 141, 141),
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """板角压着深色元件的场景，返回 (场景图, 板面真值掩码)。

    元件是低饱和的深灰，模拟蜂鸣器、黑色接插件：饱和度分割会把它判成背景，
    外轮廓因此在元件处内凹，矫正时若直接按该轮廓压黑，元件就会丢失。
    真值掩码仍是整块板，元件属于板面。
    """

    # 板面灰度刻意和灰色背景接近（都约 141），只有饱和度能把两者分开，
    # 这样分割必然走 saturation 通道，元件的低饱和问题才会暴露出来。
    rng = np.random.default_rng(seed)
    board = np.full((board_height, board_width, 3), (100, 170, 100), dtype=np.uint8)
    for _ in range(120):
        x = int(rng.integers(0, board_width))
        y = int(rng.integers(0, board_height))
        cv2.circle(board, (x, y), int(rng.integers(3, 9)), (88, 196, 108), -1)
    radius = max(24, min(board_width, board_height) // 5)
    # 圆心略微越过板边，让元件压住板角：只有贴着板边才会撑开外轮廓。
    center = (board_width - radius + 12, board_height - radius + 12)
    cv2.circle(board, center, radius, (45, 45, 45), -1)

    board_mask = np.full(board.shape[:2], 255, dtype=np.uint8)
    return _place_on_canvas(
        board, board_mask, canvas_width, canvas_height, background
    )


def make_isolator_board_scene(
    *,
    board_width: int = 720,
    board_height: int = 520,
    canvas_width: int = 1100,
    canvas_height: int = 900,
    background: tuple[int, int, int] = (141, 141, 141),
    radius: int = 30,
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """四角压着尼龙隔离柱的板，返回 (场景图, 板面真值掩码)。

    隔离柱与背景同色，分割时被判成背景，外轮廓在四个角各内凹一段圆弧。
    它们和背景颜色完全一致，按背景色比对补不回来，只能靠缺口面积判据补回。
    真值掩码仍是整块矩形板：隔离柱压在板上，属于板面。
    """

    board = make_pcb_canvas(board_width, board_height, seed=seed)
    for corner in (
        (0, 0),
        (board_width - 1, 0),
        (0, board_height - 1),
        (board_width - 1, board_height - 1),
    ):
        cv2.circle(board, corner, radius, background, -1)

    board_mask = np.full(board.shape[:2], 255, dtype=np.uint8)
    return _place_on_canvas(
        board, board_mask, canvas_width, canvas_height, background
    )


def make_irregular_board_scene(
    *,
    board_width: int = 720,
    board_height: int = 520,
    canvas_width: int = 1100,
    canvas_height: int = 900,
    background: tuple[int, int, int] = (15, 15, 15),
    angle: float = 0.0,
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """把带缺口的 L 形 PCB 放到背景上，返回 (场景图, 板面真值掩码)。"""

    board = make_pcb_canvas(board_width, board_height, seed=seed)
    cut_width = max(1, board_width // 3)
    cut_height = max(1, board_height // 3)
    polygon = np.array(
        [
            [0, 0],
            [board_width - 1, 0],
            [board_width - 1, board_height - cut_height],
            [board_width - cut_width, board_height - cut_height],
            [board_width - cut_width, board_height - 1],
            [0, board_height - 1],
        ],
        dtype=np.int32,
    )
    board_mask = np.zeros(board.shape[:2], dtype=np.uint8)
    cv2.fillPoly(board_mask, [polygon], 255)
    board = cv2.bitwise_and(board, board, mask=board_mask)
    if angle:
        board, board_mask = rotate_with_alpha(board, angle, board_mask)

    return _place_on_canvas(
        board, board_mask, canvas_width, canvas_height, background
    )


def _place_on_canvas(
    board: np.ndarray,
    board_mask: np.ndarray,
    canvas_width: int,
    canvas_height: int,
    background: tuple[int, int, int],
    *,
    offset: tuple[int, int] = (0, 0),
) -> tuple[np.ndarray, np.ndarray]:
    """把板图和板面掩码贴到背景中央，返回 (场景图, 真值掩码)。"""

    canvas = np.full((canvas_height, canvas_width, 3), background, dtype=np.uint8)
    truth = np.zeros((canvas_height, canvas_width), dtype=np.uint8)
    x = (canvas_width - board.shape[1]) // 2 + offset[0]
    y = (canvas_height - board.shape[0]) // 2 + offset[1]

    x0, y0 = max(0, x), max(0, y)
    x1 = min(canvas_width, x + board.shape[1])
    y1 = min(canvas_height, y + board.shape[0])
    if x1 > x0 and y1 > y0:
        sx0, sy0 = x0 - x, y0 - y
        sx1, sy1 = sx0 + (x1 - x0), sy0 + (y1 - y0)
        region = canvas[y0:y1, x0:x1]
        source = board[sy0:sy1, sx0:sx1]
        mask = board_mask[sy0:sy1, sx0:sx1] > 0
        region[mask] = source[mask]
        truth[y0:y1, x0:x1] = mask.astype(np.uint8) * 255
    return canvas, truth


def make_round_board_scene(
    *,
    diameter: int = 560,
    canvas_width: int = 900,
    canvas_height: int = 900,
    background: tuple[int, int, int] = (15, 15, 15),
    angle: float = 0.0,
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """把圆形 PCB 放到背景上，返回 (场景图, 板面真值掩码)。

    圆边没有任何直线段，用于验证轮廓简化不会把圆弧切成折线：折线内切圆弧
    后，弦外侧的板面会被 mask 压黑，实测偏差可达十几像素。
    """

    board = make_pcb_canvas(diameter, diameter, seed=seed)
    # 合成板底色偏暗（V≈52），真实板在同样光照下 V≈90；提亮后亮度分布
    # 才和真实样本接近，否则 Otsu 会把整片阻焊判成背景、只留下高亮器件。
    board = cv2.convertScaleAbs(board, alpha=1.0, beta=30)
    board_mask = np.zeros(board.shape[:2], dtype=np.uint8)
    radius = diameter // 2 - 4
    cv2.circle(
        board_mask,
        (diameter // 2, diameter // 2),
        radius,
        255,
        -1,
        lineType=cv2.LINE_AA,
    )
    board = cv2.bitwise_and(board, board, mask=board_mask)
    if angle:
        board, board_mask = rotate_with_alpha(board, angle, board_mask)

    return _place_on_canvas(
        board, board_mask, canvas_width, canvas_height, background
    )


def make_background_band_scene(
    *,
    board_width: int = 720,
    board_height: int = 400,
    canvas_width: int = 900,
    canvas_height: int = 620,
    band_height: int = 56,
    background: tuple[int, int, int] = (15, 15, 15),
    band_color: tuple[int, int, int] = (30, 50, 55),
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """板贴着画布顶边、上方留一条与板面饱和度相近的背景带。

    背景带模拟拼接画布外的桌面：饱和度与板面接近，饱和度通道无法区分，
    亮度略低。用于验证不会把板外背景并进板面轮廓。
    """

    canvas = np.full((canvas_height, canvas_width, 3), background, dtype=np.uint8)
    canvas[:band_height] = band_color
    board = make_pcb_canvas(board_width, board_height, seed=seed)
    board = cv2.convertScaleAbs(board, alpha=1.0, beta=30)
    board_mask = np.full(board.shape[:2], 255, dtype=np.uint8)

    x = (canvas_width - board_width) // 2
    y = band_height
    canvas[y : y + board_height, x : x + board_width] = board
    truth = np.zeros((canvas_height, canvas_width), dtype=np.uint8)
    truth[y : y + board_height, x : x + board_width] = 255
    return canvas, truth


def make_perspective_board_scene(
    *,
    board_width: int = 720,
    board_height: int = 520,
    canvas_width: int = 1100,
    canvas_height: int = 900,
    background: tuple[int, int, int] = (15, 15, 15),
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """把合成 PCB 透视变形后放到背景上，返回 (场景图, 板面真值掩码)。"""

    board = make_pcb_canvas(board_width, board_height, seed=seed)
    canvas = np.full((canvas_height, canvas_width, 3), background, dtype=np.uint8)
    margin_x = (canvas_width - board_width) // 2
    margin_y = (canvas_height - board_height) // 2
    source = np.float32(
        [[0, 0], [board_width - 1, 0], [board_width - 1, board_height - 1], [0, board_height - 1]]
    )
    target = np.float32(
        [
            [margin_x + 40, margin_y + 20],
            [margin_x + board_width - 10, margin_y + 60],
            [margin_x + board_width - 30, margin_y + board_height - 10],
            [margin_x + 10, margin_y + board_height - 50],
        ]
    )
    homography = cv2.getPerspectiveTransform(source, target)
    warped = cv2.warpPerspective(board, homography, (canvas_width, canvas_height))
    mask = cv2.warpPerspective(
        np.full((board_height, board_width), 255, dtype=np.uint8),
        homography,
        (canvas_width, canvas_height),
    )
    canvas[mask > 0] = warped[mask > 0]
    return canvas, mask


def make_glare_board_scene(
    *,
    board_width: int = 720,
    board_height: int = 520,
    canvas_width: int = 1100,
    canvas_height: int = 900,
    background: tuple[int, int, int] = (15, 15, 15),
    angle: float = 0.0,
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """板面叠加强反光后放到背景上，返回 (场景图, 板面真值掩码)。

    反光属于板面本身，真值掩码不扣除；它会把局部饱和度冲低，用于验证
    ``saturation | value`` 联合分割不会把高光区域判成背景。
    """

    board = make_pcb_canvas(board_width, board_height, seed=seed)
    glare = np.zeros_like(board)
    center = (int(board_width * 0.62), int(board_height * 0.38))
    axes = (max(8, board_width // 5), max(6, board_height // 7))
    cv2.ellipse(glare, center, axes, 20, 0, 360, (250, 250, 250), -1)
    glare = cv2.GaussianBlur(
        glare, (0, 0), sigmaX=max(1.0, board_width * 0.03)
    )
    board = cv2.addWeighted(board, 1.0, glare, 0.85, 0)
    board_mask = np.full(board.shape[:2], 255, dtype=np.uint8)
    if angle:
        board, board_mask = rotate_with_alpha(board, angle, board_mask)

    return _place_on_canvas(
        board, board_mask, canvas_width, canvas_height, background
    )


def make_occluded_board_scene(
    *,
    board_width: int = 720,
    board_height: int = 520,
    canvas_width: int = 1100,
    canvas_height: int = 900,
    background: tuple[int, int, int] = (15, 15, 15),
    seed: int = 7,
) -> tuple[np.ndarray, np.ndarray]:
    """用圆形遮挡物从板角侵入后放到背景上，返回 (场景图, 可见板面真值掩码)。

    遮挡物涂成背景色，真值掩码扣除被遮挡区域，因此 IoU 衡量的是“可见板面”
    的提取精度；轮廓在遮挡处内凹、实心度下降属于预期行为。
    """

    board = make_pcb_canvas(board_width, board_height, seed=seed)
    board_mask = np.full(board.shape[:2], 255, dtype=np.uint8)
    occluder = np.zeros(board.shape[:2], dtype=np.uint8)
    center = (int(board_width * 0.88), int(board_height * 0.85))
    radius = max(12, min(board_width, board_height) // 3)
    cv2.circle(occluder, center, radius, 255, -1)
    hidden = occluder > 0
    board[hidden] = background
    board_mask[hidden] = 0

    return _place_on_canvas(
        board, board_mask, canvas_width, canvas_height, background
    )


def make_image(
    *,
    image_format: str = "PNG",
    size: tuple[int, int] = (64, 48),
    color=(200, 30, 30),
) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=image_format)
    return buffer.getvalue()


def encode_image(image: np.ndarray, extension: str = ".png") -> bytes:
    """把 numpy 图像编码成可直接上传的字节串。"""

    ok, buffer = cv2.imencode(extension, image)
    assert ok, "图像编码失败"
    return buffer.tobytes()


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


def add_confirmed_annotation(
    client: TestClient,
    kit_id: str,
    image_id: str,
    *,
    component_name: str = "电阻",
    bbox_norm: dict[str, float] | None = None,
    reference_designator: str | None = None,
) -> dict:
    """给标准图加一条已确认标注，供发布检查与删除清理测试使用。"""

    response = client.post(
        f"/api/v1/kits/{kit_id}/annotations",
        json={
            "image_id": image_id,
            "component_name": component_name,
            "reference_designator": reference_designator,
            "bbox_norm": bbox_norm
            or {"x": 0.1, "y": 0.1, "width": 0.2, "height": 0.2},
            "status": "confirmed",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def upload_detection_image(
    client: TestClient,
    kit_id: str,
    *,
    data: bytes | None = None,
    filename: str = "board.png",
    content_type: str = "image/png",
) -> dict:
    response = client.post(
        f"/api/v1/kits/{kit_id}/images",
        files={"file": (filename, data if data is not None else make_image(), content_type)},
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def mark_standard_prepared(client: TestClient, kit_id: str) -> dict:
    """登记一条标准图板面处理结果，供发布流程用例免跑真实视觉处理。

    ``rectified_image_id`` 复用标准图自身：标注坐标系只比较图片 id，
    标注仍可建在标准图上。真实处理链路由 ``test_processing_jobs`` 覆盖。
    """

    container = client.app.state.container
    kit = container.kit_service.get(kit_id)
    standard = kit["standard_image"]
    record = {
        "id": str(uuid4()),
        "kit_id": kit["id"],
        "source_image_id": standard["id"],
        "source_kind": standard.get("kind", "standard_uploaded"),
        "rectified_image_id": standard["id"],
        "rectified_image_url": standard["relative_url"],
        "width": standard.get("width"),
        "height": standard.get("height"),
        "board": {},
        "options": {},
        "created_at": now_iso(),
    }
    container.kit_store.add_preparation(kit["id"], record)
    container.kit_service.set_standard_preparation(
        kit,
        {
            "preparation_id": record["id"],
            "source_image_id": record["source_image_id"],
            "rectified_image_id": record["rectified_image_id"],
            "rectified_image_url": record["rectified_image_url"],
            "width": record["width"],
            "height": record["height"],
            "created_at": record["created_at"],
        },
    )
    return record


def set_kit_status(client: TestClient, kit_id: str, status: str) -> dict:
    """直接改写套件状态，供用例构造前置状态（不经发布检查）。"""

    container = client.app.state.container
    kit = container.kit_store.require(kit_id)
    kit["status"] = status
    kit["updated_at"] = now_iso()
    container.kit_store.save(kit)
    return kit


def mark_kit_published(client: TestClient, kit_id: str) -> dict:
    """把套件直接置为已发布态（``ready``），供检测用例构造前置状态。

    2026-11-15 起只有已发布套件能检测；而发布后禁止再改标注，若让每个检测
    用例都走真实发布，就得各造一条会污染评估结果的确认标注。发布检查本身
    由 ``test_kits`` 的发布用例覆盖，这里只构造状态。
    """

    return set_kit_status(client, kit_id, "ready")
