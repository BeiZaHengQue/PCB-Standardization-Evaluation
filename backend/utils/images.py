from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

from backend.core.errors import (
    FILE_TYPE_NOT_SUPPORTED,
    IMAGE_DECODE_FAILED,
    AppError,
)

# 契约默认只接受 JPEG/PNG；实际格式由解码结果决定，不信任扩展名。
_SUPPORTED_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": (".jpg", "image/jpeg"),
    "PNG": (".png", "image/png"),
}


@dataclass(frozen=True, slots=True)
class DecodedImage:
    width: int
    height: int
    image_format: str
    extension: str
    content_type: str


def inspect_image(data: bytes, max_pixels: int) -> DecodedImage:
    """校验并读取图片元信息，必要时完整解码以发现截断文件。"""

    if not data:
        raise AppError(422, IMAGE_DECODE_FAILED, "图片文件为空")

    try:
        with Image.open(io.BytesIO(data)) as probe:
            image_format = (probe.format or "").upper()
            width, height = probe.size
            if width <= 0 or height <= 0:
                raise AppError(422, IMAGE_DECODE_FAILED, "图片尺寸不合法")
            if width * height > max_pixels:
                raise AppError(
                    422,
                    IMAGE_DECODE_FAILED,
                    f"图片像素数超出限制（{width}x{height}）",
                    details={
                        "width": width,
                        "height": height,
                        "max_pixels": max_pixels,
                    },
                )
            if image_format not in _SUPPORTED_FORMATS:
                raise AppError(
                    415,
                    FILE_TYPE_NOT_SUPPORTED,
                    "仅支持 JPEG 或 PNG 图片",
                    details={"detected_format": image_format or None},
                )

        # 第二次打开并 load，确保文件不是只有合法头部但数据已截断。
        with Image.open(io.BytesIO(data)) as image:
            image.load()
    except AppError:
        raise
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise AppError(422, IMAGE_DECODE_FAILED, "图片无法解码，可能已损坏") from exc
    except (OSError, SyntaxError, ValueError) as exc:
        raise AppError(422, IMAGE_DECODE_FAILED, "图片无法解码，可能已损坏") from exc

    extension, content_type = _SUPPORTED_FORMATS[image_format]
    return DecodedImage(
        width=width,
        height=height,
        image_format=image_format,
        extension=extension,
        content_type=content_type,
    )


def safe_original_filename(filename: str | None) -> str:
    """只保留用于展示的单段文件名，绝不作为写入路径。"""

    raw = (filename or "").replace("\\", "/")
    name = raw.rsplit("/", 1)[-1].strip()
    name = "".join(ch for ch in name if ch.isprintable())
    return name[:255] or "upload"
