"""电解电容极性判断：用外壳白条纹的极角判断装反。

2026-11-17 实测（C2 故意装反的电解电容）：

- 整框翻转 180° 的镜像匹配分差只有 0.013（圆顶 + 十字防爆纹中心对称，
  翻转后大半画面仍对得上），flip 判据对它无效；
- 白条纹（银色圆顶上亮白 ≥228 的像素）极角：标准板 15°、待测板 205°，
  **差 170°**，装反可以直接量出来。

所以这里只对「圆柱/圆顶」元件算白条纹极角，别的类别不进这个分支：

1. 圆顶判定用 HoughCircles，圆必须靠近 patch 中心；贴片电阻、开关、
   蜂鸣器这类矩形/异形件不会命中（2026-11-18 实测圆度在全类别上会误命中，
   限定在电容类别 + 中心圆才用）；
2. 亮白像素占比必须在 1%~35% 之间，且角度直方图够集中，否则返回 ``None``
   ——判不了就不判，交给原有 flip 判据与人工复核。

阈值都放在 :class:`PolarityOptions`，换实测样本后可以只调配置。
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

# 只对 14 类模型输出里的「电容」类别计算；电解电容与陶瓷电容同属该类，
# 陶瓷电容没有白条纹，角度算不出来时自然返回 None。
DEFAULT_POLARITY_CATEGORIES = frozenset({"电容"})


@dataclass(frozen=True, slots=True)
class PolarityOptions:
    """白条纹极角判定的阈值与适用范围。"""

    enabled: bool = True
    categories: frozenset[str] = DEFAULT_POLARITY_CATEGORIES
    # 亮白条纹：BGR 三通道都不低于该值（银顶反光，远高于白纸/丝印）。
    bright_level: int = 228
    min_bright_ratio: float = 0.01
    max_bright_ratio: float = 0.35
    # 极角直方图 10° 一格，峰值占比低于该值视为条纹不清晰。
    min_peak_ratio: float = 0.25
    # 标准与待测的极角差达到该值判装反。
    min_angle_diff_deg: float = 90.0
    min_patch_px: int = 16


def polarity_mismatch(
    reference_patch: np.ndarray | None,
    moving_patch: np.ndarray | None,
    component_name: str,
    options: PolarityOptions,
) -> bool | None:
    """返回 ``True`` 判装反、``False`` 判方向一致、``None`` 判不了。

    ``reference_patch`` / ``moving_patch`` 是同一元件位置的标准图与待测图
    彩色 patch（BGR）。只有电容类别、两张都判成圆柱电容、且都能算出
    白条纹极角时才给出结论。
    """

    if not options.enabled or component_name not in options.categories:
        return None
    if reference_patch is None or moving_patch is None:
        return None
    if min(reference_patch.shape[:2]) < options.min_patch_px:
        return None
    if min(moving_patch.shape[:2]) < options.min_patch_px:
        return None
    if not is_cylindrical_cap(reference_patch):
        return None

    reference_angle = stripe_angle(reference_patch, options)
    moving_angle = stripe_angle(moving_patch, options)
    if reference_angle is None or moving_angle is None:
        return None

    diff = abs(reference_angle - moving_angle) % 360.0
    diff = min(diff, 360.0 - diff)
    return diff >= options.min_angle_diff_deg


def is_cylindrical_cap(patch: np.ndarray) -> bool:
    """圆顶/圆柱判定：灰度图上能找到靠近 patch 中心的大圆。"""

    if patch.size == 0:
        return False
    gray = _to_gray(patch)
    height, width = gray.shape[:2]
    short = min(height, width)
    if short < 16:
        return False
    blurred = cv2.medianBlur(gray, 5)
    circles = cv2.HoughCircles(
        blurred,
        cv2.HOUGH_GRADIENT,
        dp=1.2,
        minDist=float(short),
        param1=80,
        param2=20,
        minRadius=max(6, int(short * 0.25)),
        maxRadius=max(8, int(short * 0.6)),
    )
    if circles is None:
        return False
    center_x = width / 2.0
    center_y = height / 2.0
    for x, y, _radius in circles[0][:3]:
        if abs(float(x) - center_x) <= short * 0.25 and abs(
            float(y) - center_y
        ) <= short * 0.25:
            return True
    return False


def stripe_angle(
    patch: np.ndarray, options: PolarityOptions
) -> float | None:
    """亮白条纹的极角（0~360°，图像坐标，x 向右、y 向上）。

    以 patch 中心为原点，统计亮白像素相对中心的角度直方图，取峰值
    所在 10° 格的中心；亮白占比或峰值集中度不够时返回 ``None``。
    """

    if patch.size == 0:
        return None
    if patch.ndim == 2:
        bright = patch >= options.bright_level
    else:
        bright = np.min(patch, axis=2) >= options.bright_level
    ratio = float(bright.mean())
    if ratio < options.min_bright_ratio or ratio > options.max_bright_ratio:
        return None

    ys, xs = np.nonzero(bright)
    if ys.size < 16:
        return None
    height, width = bright.shape[:2]
    # 图像 y 向下；取负换成 y 向上，只要求两张图同一约定。
    angles = np.degrees(
        np.arctan2(height / 2.0 - ys, xs - width / 2.0)
    ) % 360.0
    hist, _ = np.histogram(angles, bins=36, range=(0.0, 360.0))
    peak = int(np.argmax(hist))
    if hist[peak] / float(ys.size) < options.min_peak_ratio:
        return None
    return peak * 10.0 + 5.0


def _to_gray(patch: np.ndarray) -> np.ndarray:
    if patch.ndim == 2:
        return patch
    if patch.shape[2] == 3:
        return cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    return cv2.cvtColor(patch, cv2.COLOR_BGRA2GRAY)
