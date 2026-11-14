"""PCB 检测任务自测脚本（不需要相机）。

需要后端已经启动：

    .\\.venv\\Scripts\\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765

然后另开一个窗口运行（必须指定同一块板的标准图和待测图）：

    .\\.venv\\Scripts\\python.exe tools\\detection_selftest.py `
        --standard data\\selftest\\stitched_a.jpg `
        --moving data\\selftest\\stitched_b.jpg

脚本只通过公开 HTTP 接口操作，使用标准库；会创建临时套件，上传两张图，
先对标准图做板面处理并冻结标准模板，再提交检测任务、轮询结果，并把矫正图、
对齐图和叠加图下载到 data/selftest/。默认结束后删除临时套件，加 --keep-kit 可保留。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "data" / "test_runs"
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


class ApiError(RuntimeError):
    def __init__(self, status: int, error: dict[str, Any]) -> None:
        super().__init__(str(error.get("message", "请求失败")))
        self.status = status
        self.error = error


def call(
    base_url: str,
    method: str,
    path: str,
    payload: Any | None = None,
    *,
    body: bytes | None = None,
    content_type: str | None = None,
    timeout: float = 30,
) -> Any:
    headers = {"Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        content_type = "application/json"
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(
        base_url + path, data=body, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            error = json.loads(raw).get("error") or {}
        except (ValueError, AttributeError):
            error = {"code": "http_error", "message": raw or str(exc)}
        raise ApiError(exc.code, error) from exc
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"无法连接后端 {base_url}\n"
            "请先在另一个 PowerShell 窗口启动：\n"
            "  .\\.venv\\Scripts\\python.exe -m uvicorn backend.main:app "
            "--host 127.0.0.1 --port 8765\n"
            f"原因：{exc.reason}"
        ) from exc
    if not raw:
        return None
    return json.loads(raw).get("data")


def format_api_error(exc: ApiError) -> str:
    error = exc.error
    details = error.get("details")
    suffix = f" details={json.dumps(details, ensure_ascii=False)}" if details else ""
    return f"HTTP {exc.status} {error.get('code', '')}: {error.get('message', '')}{suffix}"


def upload_image(
    base_url: str, kit_id: str, image_path: Path, *, standard: bool
) -> dict[str, Any]:
    """按用途选择上传接口：标准图会更新套件标准图，待测图不会。

    标准图上传额外传 ``auto_annotate=false``，避免依赖尚未接入的标注流程。
    """
    boundary = f"----pcbDetection{uuid.uuid4().hex}"
    filename = f"upload{image_path.suffix.lower() or '.jpg'}"
    parts = []
    if standard:
        parts.append(
            f"--{boundary}\r\n".encode("ascii")
            + b'Content-Disposition: form-data; name="auto_annotate"\r\n\r\n'
            + b"false\r\n"
        )
    parts.extend(
        [
            f"--{boundary}\r\n".encode("ascii"),
            (
                'Content-Disposition: form-data; name="file"; '
                f'filename="{filename}"\r\n'
            ).encode("ascii"),
            b"Content-Type: application/octet-stream\r\n\r\n",
            image_path.read_bytes(),
            b"\r\n",
            f"--{boundary}--\r\n".encode("ascii"),
        ]
    )
    endpoint = (
        f"/api/v1/kits/{kit_id}/standard-image"
        if standard
        else f"/api/v1/kits/{kit_id}/images"
    )
    uploaded = call(
        base_url,
        "POST",
        endpoint,
        body=b"".join(parts),
        content_type=f"multipart/form-data; boundary={boundary}",
        timeout=60,
    )
    if not uploaded or not uploaded.get("image"):
        raise SystemExit("上传响应缺少 image 字段。")
    return uploaded["image"]


def download(base_url: str, url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(base_url + url, timeout=60) as response:
        target.write_bytes(response.read())


def open_path(path: Path, *, enabled: bool) -> None:
    print(f"  文件：{path}")
    if enabled:
        webbrowser.open(path.as_uri())


def poll_job(
    base_url: str,
    job_path: str,
    job_id: str,
    timeout: float,
) -> dict[str, Any]:
    started = time.monotonic()
    last_line = None
    job: dict[str, Any] = {}
    while True:
        job = call(base_url, "GET", f"{job_path}/{job_id}")
        line = (
            f"  {job['status']:<9} {job['progress'] * 100:5.1f}%  "
            f"{job['stage']:<10} {job['message']}"
        )
        if line != last_line:
            print(line)
            last_line = line
        if job["status"] in TERMINAL_STATUSES:
            return job
        if time.monotonic() - started > timeout:
            raise SystemExit(
                f"等待任务超过 {timeout:.0f} 秒仍未结束，job_id={job_id}"
            )
        time.sleep(0.5)


def _percent(value: Any) -> str:
    return f"{value:.1%}" if isinstance(value, (int, float)) else "—"


def print_alignment(alignment: dict[str, Any] | None) -> None:
    if not alignment:
        print("  对齐指标：无")
        return
    reprojection = alignment.get("reprojection_error")
    reprojection_text = (
        f"{reprojection:.2f}px"
        if isinstance(reprojection, (int, float))
        else "—"
    )
    print(
        "  对齐指标："
        f"matches={alignment.get('matches')} "
        f"inliers={alignment.get('inliers')} "
        f"ratio={_percent(alignment.get('inlier_ratio'))} "
        f"overlap={_percent(alignment.get('overlap_ratio'))} "
        f"reproj={reprojection_text}"
    )


def print_warnings(warnings: list[dict[str, Any]]) -> None:
    if not warnings:
        return
    print("  警告：")
    for warning in warnings:
        stage = warning.get("stage")
        prefix = f"[{stage}] " if stage else ""
        print(f"    - {prefix}{warning.get('code')}: {warning.get('message')}")


def main() -> int:
    parser = argparse.ArgumentParser(description="PCB 检测任务自测（无需相机）")
    parser.add_argument(
        "--base-url", default="http://127.0.0.1:8765", help="后端地址"
    )
    parser.add_argument(
        "--standard", type=Path, required=True, help="标准图路径（需带背景）"
    )
    parser.add_argument(
        "--moving", type=Path, required=True, help="待测图路径"
    )
    parser.add_argument("--wait", type=float, default=300.0, help="检测超时秒数")
    parser.add_argument(
        "--no-browser", action="store_true", help="不自动打开结果图"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=OUTPUT_DIR,
        help="结果图根目录（默认 data/test_runs，每次自动创建 detection_<时间> 子目录）",
    )
    parser.add_argument(
        "--keep-kit", action="store_true", help="结束后保留临时套件"
    )
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")
    beijing = timezone(timedelta(hours=8))
    args.output_dir = args.output_dir / f"detection_{datetime.now(beijing):%Y%m%d_%H%M%S}"
    args.output_dir.mkdir(parents=True, exist_ok=True)

    for label, path in (("标准图", args.standard), ("待测图", args.moving)):
        if not path.is_file():
            raise SystemExit(f"{label}不存在：{path}")
    if args.standard.resolve() == args.moving.resolve():
        raise SystemExit("标准图和待测图不能是同一张图。")

    print(f"标准图：{args.standard}")
    print(f"待测图：{args.moving}")

    try:
        health = call(base_url, "GET", "/api/v1/health")
    except ApiError as exc:
        raise SystemExit(f"后端健康检查失败：{format_api_error(exc)}") from exc
    print(f"后端正常：{health}")

    kit = call(
        base_url,
        "POST",
        "/api/v1/kits",
        {"name": f"检测自测 {datetime.now():%Y-%m-%d %H:%M:%S}"},
    )
    kit_id = kit["id"]
    print(f"\n已创建临时套件 kit_id={kit_id}")

    try:
        moving_asset = upload_image(
            base_url, kit_id, args.moving, standard=False
        )
        print(f"已上传待测图 image_id={moving_asset['id']}")
        standard_asset = upload_image(
            base_url, kit_id, args.standard, standard=True
        )
        print(f"已上传标准图 image_id={standard_asset['id']}")

        created = call(
            base_url,
            "POST",
            f"/api/v1/kits/{kit_id}/processing-jobs",
            {"image_id": standard_asset["id"]},
        )
        processing_id = created["job_id"]
        print(f"\n标准板处理任务已创建 job_id={processing_id}，等待结果……")
        processing = poll_job(
            base_url, "/api/v1/processing-jobs", processing_id, args.wait
        )
        if processing["status"] != "succeeded":
            print("\n标准板处理失败，无法冻结标准模板")
            error = processing.get("error") or {}
            print(f"  code：{error.get('code')}")
            print(f"  message：{error.get('message')}")
            details = error.get("details") or {}
            if details.get("cause_code"):
                print(f"  cause_code：{details['cause_code']}")
            print_warnings((details.get("quality") or {}).get("warnings") or [])
            return 2

        prepared = processing["result"]
        frozen = call(
            base_url,
            "POST",
            f"/api/v1/kits/{kit_id}/standard-template",
            {"preparation_id": prepared["preparation_id"]},
        )
        template = frozen["template"]
        print(
            "\n标准模板已冻结："
            f"template_id={template['id']} version={template['version']}"
        )
        rectified_path = (
            args.output_dir / f"detection_rectified_{processing_id[:8]}.jpg"
        )
        download(base_url, prepared["rectified_image_url"], rectified_path)
        open_path(rectified_path, enabled=not args.no_browser)

        created = call(
            base_url,
            "POST",
            f"/api/v1/kits/{kit_id}/detection-jobs",
            {"image_id": moving_asset["id"]},
        )
        job_id = created["job_id"]
        print(f"\n检测任务已创建 job_id={job_id}，等待结果……")
        job = poll_job(
            base_url, "/api/v1/detection-jobs", job_id, args.wait
        )
        if job["status"] != "succeeded":
            print("\n检测失败")
            error = job.get("error") or {}
            print(f"  code：{error.get('code')}")
            print(f"  message：{error.get('message')}")
            details = error.get("details") or {}
            if details.get("reason"):
                print(f"  reason：{details['reason']}")
            if details.get("cause_code"):
                print(f"  cause_code：{details['cause_code']}")
            quality = details.get("quality") or {}
            print_alignment(quality.get("alignment"))
            print_warnings(quality.get("warnings") or [])
            return 2

        result = job["result"]
        print("\n检测成功（当前只做板面处理/配准，尚未执行元件检查）")
        print(f"  尺寸：{result['width']}x{result['height']}")
        print(f"  image_id：{result['image_id']}")
        print(f"  standard_image_id：{result['standard_image_id']}")
        print(
            "  标准图缓存："
            f"{'命中' if result.get('reference_cache_hit') else '未命中'}"
        )
        quality = result.get("quality") or {}
        print_alignment(quality.get("alignment"))
        print_warnings(quality.get("warnings") or [])

        aligned_path = args.output_dir / f"detection_aligned_{job_id[:8]}.jpg"
        download(base_url, result["aligned_image_url"], aligned_path)
        if result.get("report_url"):
            report_path = args.output_dir / f"detection_report_{job_id[:8]}.json"
            download(base_url, result["report_url"], report_path)
            print(f"  报告：{report_path}")
        print("\n输入图：")
        open_path(args.standard, enabled=False)
        open_path(args.moving, enabled=False)
        print("结果图：")
        open_path(aligned_path, enabled=not args.no_browser)
        if result.get("overlay_image_url"):
            overlay_path = args.output_dir / f"detection_overlay_{job_id[:8]}.jpg"
            download(base_url, result["overlay_image_url"], overlay_path)
            open_path(overlay_path, enabled=not args.no_browser)

        print(
            "\n请检查对齐图是否与标准图同尺寸、板边是否贴合；"
            "叠加图两色板边应尽量重合。"
        )
        return 0
    except ApiError as exc:
        print(f"\n请求失败：{format_api_error(exc)}")
        return 2
    finally:
        if not args.keep_kit:
            try:
                call(base_url, "DELETE", f"/api/v1/kits/{kit_id}")
                print(f"已删除临时套件 {kit_id}。")
            except (ApiError, SystemExit):
                print(f"临时套件删除失败，可手动删除：{kit_id}")
        else:
            print(f"临时套件已保留：{kit_id}")


if __name__ == "__main__":
    sys.exit(main())
