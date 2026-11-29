"""后台任务线程数：按硬件自适应。

检测任务不用 GPU，单张实测平均约 1.4 个核（16 核机器、1280×900 输入）；
60 个任务并发实验里 4 线程相对单线程 2.38x、内存约 1.6GB，8 线程只到
2.78x 但内存翻到 2.6GB。所以按物理核折半并封顶 4：

- 10 物理核 → 4 线程；
- 4 物理核 → 2 线程；
- 读不到物理核时按逻辑核 // 4 回退。

显式配置 ``PCB_JOB_WORKER_COUNT`` > 0 时以配置为准。
"""

from __future__ import annotations

import os

MAX_WORKERS = 4


def adaptive_worker_count() -> int:
    physical = 0
    try:
        import psutil

        physical = int(psutil.cpu_count(logical=False) or 0)
    except Exception:  # noqa: BLE001 - psutil 缺失时按逻辑核估算
        physical = 0
    if physical > 0:
        return max(1, min(MAX_WORKERS, physical // 2))
    logical = os.cpu_count() or 2
    return max(1, min(MAX_WORKERS, logical // 4))
