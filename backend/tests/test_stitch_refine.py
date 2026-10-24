from __future__ import annotations

from types import SimpleNamespace

import numpy as np

from backend.vision.stitch_refine import bundle_adjust


def _frame(width: int = 500, height: int = 400) -> SimpleNamespace:
    return SimpleNamespace(bgr=np.zeros((height, width, 3), dtype=np.uint8))


def _edge(a: int, b: int, dx: float, dy: float) -> SimpleNamespace:
    homography = np.array(
        [[1.0, 0.0, dx], [0.0, 1.0, dy], [0.0, 0.0, 1.0]], dtype=np.float64
    )
    return SimpleNamespace(
        a=a,
        b=b,
        homography=homography,
        matches=500,
        inliers=50,
        inlier_ratio=1.0,
        overlap_ratio=0.5,
    )


def _translation(dx: float, dy: float) -> np.ndarray:
    return np.array(
        [[1.0, 0.0, dx], [0.0, 1.0, dy], [0.0, 0.0, 1.0]], dtype=np.float64
    )


def test_bundle_adjust_recovers_consistent_translation_chain() -> None:
    # 三条边的测量完全一致；初始变换第 2 帧偏了 30px，平差应把它拉回来。
    # 采样点来自同一网格，纯水平误差会让 ty 不可观测，因此两轴都要有位移。
    edges = [_edge(0, 1, 100.0, 20.0), _edge(1, 2, 100.0, -30.0), _edge(0, 2, 200.0, -10.0)]
    prepared = [_frame() for _ in range(3)]
    init = [
        np.eye(3),
        _translation(100.0, 20.0),
        _translation(230.0, -40.0),
    ]

    transforms, dropped = bundle_adjust(edges, init, prepared, iterations=40)

    assert dropped == []
    truth = np.array([200.0, -10.0])
    before = float(np.linalg.norm(init[2][:2, 2] - truth))
    after = float(np.linalg.norm(transforms[2][:2, 2] - truth))
    # 单应参数的量纲差很大，30px 的初始误差需要 40 次迭代才收敛到 2px 内
    # （实测 20 次约 3.5px）；产品默认 20 次，MST 初值通常只差几像素。
    assert before > 30.0
    assert after < 2.0
    np.testing.assert_allclose(transforms[1][:2, 2], [100.0, 20.0], atol=1.5)
