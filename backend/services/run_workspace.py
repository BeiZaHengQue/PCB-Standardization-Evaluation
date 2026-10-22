from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from backend.utils.time import timestamp_slug

RunKind = Literal["standard", "detection"]


@dataclass(frozen=True, slots=True)
class RunWorkspace:
    """一次任务产物的相对目录（相对 ``data/kits/{kit_id}/``）。

    目录形如 ``standard/runs/2026-10-22_081502_d5bae9eb``：时间前缀保证按时间排序，
    短 ID 保证唯一，人工浏览时不需要再对照 UUID。标准侧（拼接、板面处理）写
    ``standard/``，检测流程写 ``detection/``。
    """

    relative_dir: str

    @classmethod
    def create(
        cls, *, kind: RunKind, run_id: str, created_at: str
    ) -> RunWorkspace:
        return cls(f"{kind}/runs/{timestamp_slug(created_at)}_{run_id[:8]}")

    def category(self, name: str) -> str:
        return f"{self.relative_dir}/{name}"
