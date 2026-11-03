from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

from backend.core.errors import (
    FILE_TYPE_NOT_SUPPORTED,
    IMAGE_DECODE_FAILED,
    AppError,
)

try:
    from pillow_heif import register_heif_opener
except ImportError:  # 未安装时只支持 JPEG/PNG，HEIC 上传返回 415
    register_heif_opener = None  # type: ignore[assignment]
else:
    register_heif_opener()

# 手机样张可达 2 亿像素，PIL 默认在约 1.8 亿时抛 DecompressionBombError。
# 是否限制像素由 Settings 决定；这里不替调用方做拒绝。
Image.MAX_IMAGE_PIXELS = None

# 契约接受 JPEG/PNG 原始存储；实际格式由解码结果决定，不信任扩展名。
_SUPPORTED_FORMATS: dict[str, tuple[str, str]] = {
    "JPEG": (".jpg", "image/jpeg"),
    "PNG": (".png", "image/png"),
}

# 手机相册与聊天软件常见的非 JPEG/PNG 格式：统一转 JPEG 存储，分辨率不变，
# 下游 OpenCV 只认标准 JPEG。MPO 是 Android 相机的多图 JPEG，PIL 把 format
# 报成 MPO 而不是 JPEG，不在这里会被误判成不支持；GIF 取第一帧。
_TRANSCODE_FORMATS: dict[str, tuple[str, str]] = {
    "HEIF": (".jpg", "image/jpeg"),
    "HEIC": (".jpg", "image/jpeg"),
    "MPO": (".jpg", "image/jpeg"),
    "WEBP": (".jpg", "image/jpeg"),
    "AVIF": (".jpg", "image/jpeg"),
    "GIF": (".jpg", "image/jpeg"),
    "BMP": (".jpg", "image/jpeg"),
    "TIFF": (".jpg", "image/jpeg"),
    "JPEG2000": (".jpg", "image/jpeg"),
}

# EXIF Orientation 5~8 表示旋转 90/270 度，宽高需要对调。
_SWAP_ORIENTATIONS = frozenset({5, 6, 7, 8})

JPEG_TRANSCODE_QUALITY = 95
THUMBNAIL_MAX_SIDE = 480
THUMBNAIL_QUALITY = 80


@dataclass(frozen=True, slots=True)
class DecodedImage:
    width: int
    height: int
    image_format: str
    extension: str
    content_type: str
    transcode_to_jpeg: bool = False


def _oriented_size(image: Image.Image) -> tuple[int, int]:
    """按 EXIF 方向返回宽高，与 ``cv2.imdecode`` 的旋转结果保持一致。

    ``cv2.imdecode(IMREAD_COLOR)`` 会应用 EXIF 旋转，而 PIL 的 ``size`` 不会；
    竖拍照片若不对调，``asset.width/height`` 就会与实际处理像素相反。
    """

    width, height = image.size
    try:
        orientation = image.getexif().get(274, 1)
    except Exception:  # 某些格式的 EXIF 读取会抛，按未旋转处理
        return width, height
    return (height, width) if orientation in _SWAP_ORIENTATIONS else (width, height)


def inspect_image(data: bytes, max_pixels: int = 0) -> DecodedImage:
    """校验并读取图片元信息，必要时完整解码以发现截断文件。

    ``max_pixels <= 0`` 表示不限制像素数。
    """

    if not data:
        raise AppError(422, IMAGE_DECODE_FAILED, "图片文件为空")

    try:
        with Image.open(io.BytesIO(data)) as probe:
            image_format = (probe.format or "").upper()
            width, height = _oriented_size(probe)
            if width <= 0 or height <= 0:
                raise AppError(422, IMAGE_DECODE_FAILED, "图片尺寸不合法")
            if max_pixels > 0 and width * height > max_pixels:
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

        if image_format in _SUPPORTED_FORMATS:
            extension, content_type = _SUPPORTED_FORMATS[image_format]
            transcode = False
        elif image_format in _TRANSCODE_FORMATS:
            extension, content_type = _TRANSCODE_FORMATS[image_format]
            transcode = True
        else:
            detected = image_format or "未知"
            raise AppError(
                415,
                FILE_TYPE_NOT_SUPPORTED,
                f"不支持的图片格式（{detected}），请换一张 JPG/PNG 图片",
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

    return DecodedImage(
        width=width,
        height=height,
        image_format=image_format,
        extension=extension,
        content_type=content_type,
        transcode_to_jpeg=transcode,
    )


def to_jpeg_bytes(data: bytes, quality: int = JPEG_TRANSCODE_QUALITY) -> bytes:
    """把手机常见的非 JPEG/PNG 格式转成 JPEG，不缩放。

    方向在转码时烘焙进像素并丢弃 EXIF，避免下游再判一次。带透明通道的
    WebP/GIF 合成到白底——PCB 照片不会透明，但截图类图片不合成会发黑。
    """

    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            oriented = ImageOps.exif_transpose(image)
            if oriented.mode in ("RGBA", "LA") or (
                oriented.mode == "P" and "transparency" in oriented.info
            ):
                rgba = oriented.convert("RGBA")
                canvas = Image.new("RGB", rgba.size, (255, 255, 255))
                canvas.paste(rgba, mask=rgba.getchannel("A"))
                rgb = canvas
            else:
                rgb = oriented if oriented.mode == "RGB" else oriented.convert("RGB")
            buffer = io.BytesIO()
            # subsampling=0 保留色度细节，PCB 丝印与焊点边缘对色度更敏感。
            rgb.save(buffer, format="JPEG", quality=quality, subsampling=0)
            return buffer.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise AppError(422, IMAGE_DECODE_FAILED, "图片无法解码，可能已损坏") from exc
    except (OSError, SyntaxError, ValueError) as exc:
        raise AppError(422, IMAGE_DECODE_FAILED, "图片无法解码，可能已损坏") from exc


def make_thumbnail_bytes(
    data: bytes, max_side: int = THUMBNAIL_MAX_SIDE
) -> bytes:
    """生成列表用缩略图，长边不超过 ``max_side``，方向与主图一致。"""

    try:
        with Image.open(io.BytesIO(data)) as image:
            image.load()
            oriented = ImageOps.exif_transpose(image)
            rgb = oriented if oriented.mode == "RGB" else oriented.convert("RGB")
            rgb.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
            buffer = io.BytesIO()
            rgb.save(buffer, format="JPEG", quality=THUMBNAIL_QUALITY)
            return buffer.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise AppError(422, IMAGE_DECODE_FAILED, "图片无法解码，可能已损坏") from exc
    except (OSError, SyntaxError, ValueError) as exc:
        raise AppError(422, IMAGE_DECODE_FAILED, "图片无法解码，可能已损坏") from exc


def safe_original_filename(filename: str | None) -> str:
    """只保留用于展示的单段文件名，绝不作为写入路径。"""

    raw = (filename or "").replace("\\", "/")
    name = raw.rsplit("/", 1)[-1].strip()
    name = "".join(ch for ch in name if ch.isprintable())
    return name[:255] or "upload"
