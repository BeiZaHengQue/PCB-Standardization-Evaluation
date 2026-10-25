"""运行后端测试并留存完整记录，供后续追溯。

每次运行创建一个独立子目录：

    data/test_runs/<YYYYMMDD_HHMMSS>_<label>/

目录内容：

    meta.json    时间、Git 分支/提交、工作区是否脏、Python 版本、命令、耗时、退出码
    stdout.log   pytest 完整输出
    junit.xml    pytest 结构化结果（便于机器读取失败用例）

用法：

    .\\.venv\\Scripts\\python.exe tools\\run_tests.py
    .\\.venv\\Scripts\\python.exe tools\\run_tests.py --label stitch-refine
    .\\.venv\\Scripts\\python.exe tools\\run_tests.py -- -k board -x

``--`` 之后的参数原样传给 pytest。只有全部用例通过时脚本退出码才为 0。
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
RUNS_ROOT = PROJECT_ROOT / "data" / "test_runs"
# 本机系统时区不是业务时区；留存记录一律按北京时间，便于和现场/需求对齐。
BEIJING = timezone(timedelta(hours=8))


def git(*args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def collect_meta(
    label: str, command: list[str], started: datetime, duration: float, exit_code: int
) -> dict[str, object]:
    status = git("status", "--porcelain")
    return {
        "label": label,
        "started_at": started.isoformat(timespec="seconds"),
        "duration_seconds": round(duration, 2),
        "exit_code": exit_code,
        "command": command,
        "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
        "commit": git("rev-parse", "HEAD"),
        "commit_subject": git("log", "-1", "--pretty=%s"),
        "dirty": bool(status),
        "dirty_files": status.splitlines() if status else [],
        "python": sys.version.split()[0],
        "platform": platform.platform(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="运行后端测试并留存记录")
    parser.add_argument("--label", default="pytest", help="留生子目录后缀，默认 pytest")
    parser.add_argument(
        "--runs-root",
        type=Path,
        default=RUNS_ROOT,
        help="留存根目录（默认 data/test_runs）",
    )
    parser.add_argument("pytest_args", nargs=argparse.REMAINDER, help="传给 pytest 的参数")
    args = parser.parse_args()

    pytest_args = args.pytest_args
    if pytest_args[:1] == ["--"]:
        pytest_args = pytest_args[1:]

    safe_label = "".join(
        char if char.isalnum() or char in "-_" else "_" for char in args.label
    )
    started = datetime.now(BEIJING)
    run_dir = args.runs_root / f"{started:%Y%m%d_%H%M%S}_{safe_label}"
    run_dir.mkdir(parents=True, exist_ok=False)

    junit_path = run_dir / "junit.xml"
    command = [
        sys.executable,
        "-m",
        "pytest",
        "backend/tests",
        "-q",
        f"--junitxml={junit_path}",
        *pytest_args,
    ]
    print(f"留存目录：{run_dir}")
    print("执行命令：" + " ".join(command))

    started_at = time.perf_counter()
    with (run_dir / "stdout.log").open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            cwd=PROJECT_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        assert process.stdout is not None
        for line in process.stdout:
            print(line, end="")
            log.write(line)
        exit_code = process.wait()
    duration = time.perf_counter() - started_at

    meta = collect_meta(args.label, command, started, duration, exit_code)
    (run_dir / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n结果：exit_code={exit_code}，耗时 {duration:.2f}s，记录已留存 {run_dir}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
