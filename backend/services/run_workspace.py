from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from backend.utils.time import timestamp_slug

RunKind = Literal["standard", "detection"]


@dataclass(frozen=True, slots=True)
class RunWorkspace:
    """一次任务产物的相对目录（相对 ``data/``）。

    标准侧（拼接、板面处理）写 ``kits/{kit_id}/standard/runs/{时间}_{短ID}``；
    检测一次一个记录目录 ``detection_records/{kit_id}/{record_id}``，记录删除时
    整个目录进回收站，与套件目录彼此独立。
    """

    relative_dir: str

    @classmethod
    def create(
        cls, *, kind: RunKind, kit_id: str, run_id: str, created_at: str
    ) -> RunWorkspace:
        return cls(
            f"kits/{kit_id}/{kind}/runs/{timestamp_slug(created_at)}_{run_id[:8]}"
        )

    @classmethod
    def for_detection_record(
        cls, *, kit_id: str, record_id: str
    ) -> RunWorkspace:
        """检测记录目录：目录名就是记录 id，一次检测一个文件夹。"""

        return cls(f"detection_records/{kit_id}/{record_id}")

    def category(self, name: str) -> str:
        return f"{self.relative_dir}/{name}"
