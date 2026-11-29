from __future__ import annotations

from backend.utils.workers import MAX_WORKERS, adaptive_worker_count


def test_adaptive_worker_count_is_bounded() -> None:
    """自适应线程数始终落在 1~MAX_WORKERS，避免小机器过载、大机器内存爆。"""

    count = adaptive_worker_count()

    assert 1 <= count <= MAX_WORKERS
