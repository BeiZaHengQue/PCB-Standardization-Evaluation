"""一次性清理孤儿任务：所属套件已被删除、任务 JSON 仍留在 ``data/jobs/``。

默认只做 dry-run，统计并按创建时间列出孤儿任务；确认无误后加 ``--apply``
才真正删除。没有 ``kit_id`` 的任务不受影响，单独计数提示。

    .\\.venv\\Scripts\\python.exe tools\\cleanup_orphan_jobs.py
    .\\.venv\\Scripts\\python.exe tools\\cleanup_orphan_jobs.py --apply

脚本不启动后端、不碰 run 目录：run 目录随套件目录一起删，残留任务 JSON
才是需要清理的部分。
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.config.settings import load_settings  # noqa: E402
from backend.storage.job_store import JobStore  # noqa: E402
from backend.storage.kit_store import KitStore  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(
        description="清理所属套件已删除的孤儿任务 JSON。"
    )
    parser.add_argument(
        "--apply", action="store_true", help="真正删除；默认只看不删"
    )
    parser.add_argument(
        "--limit", type=int, default=20, help="预览条数，默认 20"
    )
    args = parser.parse_args()

    settings = load_settings()
    kit_store = KitStore(settings)
    job_store = JobStore(settings)

    kit_ids = {str(kit["id"]) for kit in kit_store.list_all()}
    jobs = job_store.list_jobs()
    orphans = [
        job
        for job in jobs
        if isinstance(job.get("kit_id"), str)
        and job["kit_id"] not in kit_ids
    ]
    no_kit = [
        job for job in jobs if not isinstance(job.get("kit_id"), str)
    ]
    alive = len(jobs) - len(orphans) - len(no_kit)

    print(
        f"任务文件 {len(jobs)} 个：套件仍存在 {alive}，"
        f"孤儿 {len(orphans)}，无 kit_id {len(no_kit)}"
    )
    if no_kit:
        print("无 kit_id 的任务不处理，请人工确认：")
        for job in no_kit[: args.limit]:
            print(f"  {job.get('id')}  type={job.get('type')}")
    if not orphans:
        print("没有需要清理的孤儿任务。")
        return 0

    by_type = Counter(str(job.get("type")) for job in orphans)
    print("孤儿任务类型：" + "，".join(
        f"{name}={count}" for name, count in by_type.most_common()
    ))
    orphans.sort(key=lambda job: str(job.get("created_at") or ""))
    for job in orphans[: args.limit]:
        print(
            f"  {job['id']}  type={job.get('type')}  "
            f"kit_id={job['kit_id']}  status={job.get('status')}  "
            f"created_at={job.get('created_at')}"
        )
    if len(orphans) > args.limit:
        print(f"  ... 其余 {len(orphans) - args.limit} 条省略")

    if not args.apply:
        print("dry-run：未删除任何文件；确认后加 --apply 重跑。")
        return 0

    removed = 0
    for kit_id in sorted({str(job["kit_id"]) for job in orphans}):
        removed += job_store.delete_by_kit(kit_id)
    print(f"已删除 {removed} 个孤儿任务文件。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
