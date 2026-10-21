"""PCB 相机采集 + 拼接自测脚本。

需要后端已经启动：

    .\\.venv\\Scripts\\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765

然后另开一个窗口运行：

    .\\.venv\\Scripts\\python.exe tools\\stitching_selftest.py

脚本只通过公开 HTTP 接口操作，使用标准库；会创建一个自测套件，采集帧和拼接图
都保存在 data/ 下。按提示移动 PCB 并拍摄，最后自动提交拼接任务。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = PROJECT_ROOT / "data" / "selftest"
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


class ApiError(RuntimeError):
    def __init__(self, status: int, error: dict[str, Any]) -> None:
        super().__init__(str(error.get("message", "请求失败")))
        self.status = status
        self.error = error


def call(
    base_url: str, method: str, path: str, payload: Any | None = None
) -> Any:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        base_url + path, data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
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
    if not body:
        return None
    parsed = json.loads(body)
    return parsed.get("data")


def download(base_url: str, url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(base_url + url, timeout=60) as response:
        target.write_bytes(response.read())


def format_api_error(exc: ApiError) -> str:
    error = exc.error
    details = error.get("details")
    suffix = f" details={json.dumps(details, ensure_ascii=False)}" if details else ""
    return f"HTTP {exc.status} {error.get('code', '')}: {exc.message}{suffix}"


def pick_device(base_url: str, requested: int | None) -> tuple[int, str]:
    devices = call(base_url, "GET", "/api/v1/camera/devices")
    if not devices:
        raise SystemExit("没有检测到相机，请检查显微镜/USB 连接。")

    print("\n可用相机：")
    for device in devices:
        name = device.get("name") or "未命名设备"
        state = "空闲" if device.get("available") else "被占用"
        print(f"  [{device['index']}] {name}  {state}  backend={device.get('backend')}")

    if requested is not None:
        return requested, f"index {requested}"

    available = [device for device in devices if device.get("available")]
    default = available[0]["index"] if available else devices[0]["index"]
    raw = input(f"选择设备序号 [默认 {default}]: ").strip()
    if not raw:
        return default, f"index {default}"
    try:
        index = int(raw)
    except ValueError as exc:
        raise SystemExit(f"无效的设备序号: {raw}") from exc
    return index, f"index {index}"


def open_preview(
    base_url: str, session_id: str, device_label: str, output_dir: Path
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"preview_{session_id[:8]}.html"
    image_url = (
        f"{base_url}/api/v1/camera/sessions/{session_id}/preview?width=960"
    )
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>PCB 相机预览</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin: 0; background: #101214; color: #d8dee3;
         font-family: system-ui, "Microsoft YaHei", sans-serif;
         display: flex; flex-direction: column; align-items: center; }}
  img {{ max-width: 100vw; max-height: 88vh; object-fit: contain; background: #000; }}
  p {{ margin: 10px 16px; font-size: 14px; opacity: .8; text-align: center; }}
</style>
</head>
<body>
<p>实时预览（约 15 FPS）· {device_label} · 会话 {session_id[:8]}</p>
<img id="preview" alt="相机预览加载中">
<script>
const imageUrl = {json.dumps(image_url)};
const image = document.getElementById('preview');
const intervalMs = 66;
function refresh() {{ image.src = imageUrl + '&t=' + Date.now(); }}
// 等上一张加载完再请求下一张，避免请求堆积。
image.onload = () => setTimeout(refresh, intervalMs);
image.onerror = () => setTimeout(refresh, 1000);
refresh();
</script>
</body>
</html>
"""
    path.write_text(html, encoding="utf-8")
    return path


def run_capture_loop(
    base_url: str, session_id: str
) -> list[dict[str, Any]]:
    captures: list[dict[str, Any]] = []
    print(
        "\n拍摄顺序要求：相邻两张必须在空间上连续且有重叠。推荐蛇形：\n"
        "  [1] → [2] → [3]\n"
        "                 ↓\n"
        "  [6] ← [5] ← [4]\n"
        "输入说明：[Enter] 拍摄  d 删除上一张  q 结束拍摄并开始拼接\n"
    )
    while True:
        try:
            command = input(f"当前 {len(captures)} 张 > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return captures
        if command == "q":
            if len(captures) < 2:
                print("至少需要 2 张采集帧，请继续拍摄。")
                continue
            return captures
        if command == "d":
            if not captures:
                print("还没有可删除的采集帧。")
                continue
            last = captures.pop()
            try:
                call(
                    base_url,
                    "DELETE",
                    f"/api/v1/camera/sessions/{session_id}"
                    f"/captures/{last['capture_id']}",
                )
                print(f"已删除第 {last['sequence']} 张，剩余 {len(captures)} 张。")
            except ApiError as exc:
                print(f"删除失败：{format_api_error(exc)}")
                captures.append(last)
            continue

        try:
            capture = call(
                base_url,
                "POST",
                f"/api/v1/camera/sessions/{session_id}/captures",
                {},
            )
        except ApiError as exc:
            print(f"拍摄失败：{format_api_error(exc)}")
            continue
        captures.append(capture)
        image = capture.get("image", {})
        print(
            f"已拍摄第 {capture['sequence']} 张 "
            f"{image.get('width')}x{image.get('height')} "
            f"capture_id={capture['capture_id'][:8]}"
        )


def poll_job(
    base_url: str, job_id: str, timeout: float
) -> dict[str, Any]:
    started = time.monotonic()
    last_line = None
    job: dict[str, Any] = {}
    while True:
        job = call(base_url, "GET", f"/api/v1/stitching-jobs/{job_id}")
        line = (
            f"  {job['status']:<9} {job['progress'] * 100:5.1f}%  "
            f"{job['stage']:<9} {job['message']}"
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


def print_quality(pairs: list[dict[str, Any]]) -> None:
    if not pairs:
        return
    print("\n相邻帧配准指标：")
    for pair in pairs:
        state = "OK" if pair.get("ok") else (pair.get("reason_code") or "FAIL")
        print(
            f"  第 {pair['index']} 对  {state:<22} "
            f"matches={pair.get('matches')} inliers={pair.get('inliers')} "
            f"ratio={pair.get('inlier_ratio', 0):.0%} "
            f"overlap={pair.get('overlap_ratio', 0):.0%} "
            f"reproj={pair.get('reprojection_error', 0):.2f}px"
        )
        if not pair.get("ok") and pair.get("reason_message"):
            print(f"      {pair['reason_message']}")


def open_path(path: Path, *, enabled: bool) -> None:
    print(f"  文件：{path}")
    if enabled:
        webbrowser.open(path.as_uri())


def main() -> int:
    parser = argparse.ArgumentParser(description="PCB 拼接自测")
    parser.add_argument(
        "--base-url", default="http://127.0.0.1:8765", help="后端地址"
    )
    parser.add_argument("--device", type=int, default=None, help="相机序号")
    parser.add_argument(
        "--width",
        type=int,
        default=1280,
        help="请求分辨率宽（默认 1280；640x480 在 16:9 相机上可能被纵向拉伸）",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=720,
        help="请求分辨率高（默认 720）",
    )
    parser.add_argument("--wait", type=float, default=600.0, help="拼接超时秒数")
    parser.add_argument(
        "--no-browser", action="store_true", help="不自动打开预览和结果图"
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=OUTPUT_DIR,
        help="预览页和结果图保存目录（默认 data/selftest）",
    )
    parser.add_argument(
        "--keep-session", action="store_true", help="结束后不关闭相机会话"
    )
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")
    if (args.width is None) != (args.height is None):
        parser.error("--width 和 --height 必须同时提供")

    try:
        health = call(base_url, "GET", "/api/v1/health")
    except ApiError as exc:
        raise SystemExit(f"后端健康检查失败：{format_api_error(exc)}") from exc
    print(f"后端正常：{health}")

    device_index, device_label = pick_device(base_url, args.device)
    open_payload: dict[str, Any] = {"device_index": device_index}
    if args.width is not None and args.height is not None:
        open_payload["width"] = args.width
        open_payload["height"] = args.height
    try:
        session = call(
            base_url,
            "POST",
            "/api/v1/camera/sessions",
            open_payload,
        )
    except ApiError as exc:
        raise SystemExit(f"打开相机失败：{format_api_error(exc)}") from exc

    session_id = session["session_id"]
    requested_width = session.get("requested_width")
    requested_height = session.get("requested_height")
    print(
        f"相机已打开：请求 {requested_width}x{requested_height}，"
        f"实际 {session['actual_width']}x{session['actual_height']} "
        f"session_id={session_id}"
    )
    if (
        requested_width
        and requested_height
        and (
            session["actual_width"] != requested_width
            or session["actual_height"] != requested_height
        )
    ):
        print(
            "注意：相机未接受请求分辨率。若实际为 640x480，"
            "16:9 相机可能把画面非等比压缩，导致拼接结果纵向拉长；"
            "请改用 1280x720 或 1920x1080 重拍。"
        )

    preview_path = open_preview(
        base_url, session_id, device_label, args.output_dir
    )
    open_path(preview_path, enabled=not args.no_browser)

    time.sleep(0.5)
    live = call(
        base_url, "GET", f"/api/v1/camera/sessions/{session_id}"
    )
    print(
        f"驱动报告 {live.get('fps') or '未知'} FPS / "
        f"格式 {live.get('fourcc') or '未知'} / "
        f"实测读取 {live.get('read_fps') or '未知'} FPS"
    )

    try:
        captures = run_capture_loop(base_url, session_id)
        if len(captures) < 2:
            print("采集帧不足 2 张，已退出。")
            return 1

        print("\n本次拍摄顺序：")
        for capture in captures:
            print(
                f"  {capture['sequence']:>2}. {capture['capture_id'][:8]} "
                f"{capture['image']['width']}x{capture['image']['height']}"
            )

        kit = call(
            base_url,
            "POST",
            "/api/v1/kits",
            {"name": f"拼接自测 {datetime.now():%Y-%m-%d %H:%M:%S}"},
        )
        print(f"\n已创建自测套件 kit_id={kit['id']}")

        created = call(
            base_url,
            "POST",
            f"/api/v1/kits/{kit['id']}/stitching-jobs",
            {
                "capture_ids": [
                    capture["capture_id"] for capture in captures
                ],
                "set_as_standard": False,
            },
        )
        job_id = created["job_id"]
        print(f"拼接任务已创建 job_id={job_id}，等待结果……")
        job = poll_job(base_url, job_id, args.wait)

        if job["status"] == "succeeded":
            result = job["result"]
            print("\n拼接成功")
            print(f"  尺寸：{result['width']}x{result['height']}")
            print(f"  image_id：{result['image_id']}")
            print(f"  URL：{base_url}{result['relative_url']}")
            warnings = result.get("quality", {}).get("warnings") or []
            if warnings:
                print("  警告：")
                for warning in warnings:
                    print(f"    - {warning.get('code')}: {warning.get('message')}")
            stitched_path = args.output_dir / f"stitched_{job_id[:8]}.jpg"
            download(base_url, result["relative_url"], stitched_path)
            open_path(stitched_path, enabled=not args.no_browser)
            if result.get("diagnostic_image_url"):
                diagnostic_path = (
                    args.output_dir / f"diagnostic_{job_id[:8]}.jpg"
                )
                download(
                    base_url, result["diagnostic_image_url"], diagnostic_path
                )
                open_path(diagnostic_path, enabled=not args.no_browser)
            return 0

        print("\n拼接失败")
        error = job.get("error") or {}
        print(f"  code：{error.get('code')}")
        print(f"  message：{error.get('message')}")
        details = error.get("details") or {}
        if details.get("reason"):
            print(f"  reason：{details['reason']}")
        quality = details.get("quality") or {}
        if quality.get("coverage_ratio") is not None:
            print(f"  coverage：{quality['coverage_ratio']:.1%}")
        print_quality(quality.get("pairs") or [])
        if details.get("diagnostic_image_url"):
            diagnostic_path = args.output_dir / f"diagnostic_{job_id[:8]}.jpg"
            download(
                base_url, details["diagnostic_image_url"], diagnostic_path
            )
            open_path(diagnostic_path, enabled=not args.no_browser)
        return 2
    finally:
        if not args.keep_session:
            try:
                call(
                    base_url,
                    "DELETE",
                    f"/api/v1/camera/sessions/{session_id}",
                )
                print("相机会话已关闭（采集帧仍保留）。")
            except (ApiError, SystemExit):
                print("相机会话关闭失败；可重启后端释放设备。")


if __name__ == "__main__":
    sys.exit(main())
