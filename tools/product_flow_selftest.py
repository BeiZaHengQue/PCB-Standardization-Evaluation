"""无相机产品全流程自测：拼接 → 板面处理/冻结模板 → 检测 → 报告校验。

复用本机已经落盘的相机采集会话（``data/camera/sessions``），只走公开 HTTP
接口，因此相机不在身边也能回归。默认覆盖六个真实会话：

    .\\.venv\\Scripts\\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8765

    .\\.venv\\Scripts\\python.exe tools\\product_flow_selftest.py `
        --moving-image .scratch\\final_check\\40d777e3_final_mesh.jpg

``--moving-image`` 是同一块板的第二张图，用于检测阶段；不传时只跑拼接与
板面处理。产物和汇总写到 ``data/test_runs/product_flow_<时间>/``。

``--baseline`` 指定基线 JSON 时，会逐会话比对帧数、画布尺寸、质量结果、
告警、边数、精修接受数、接缝采样数与最大位移；耗时只记录，不参与判定。
``--write-baseline`` 生成基线文件（用于冻结拼接模块）。

脚本会创建临时套件，默认结束后删除；``--keep-kit`` 可保留排查。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SESSIONS = [
    "be2a9a67",
    "ee181124",
    "40d777e3",
    "d5bae9eb",
    "ab71723d",
    "0ced4a7e",
]
TERMINAL = {"succeeded", "failed", "cancelled"}


class ApiError(RuntimeError):
    def __init__(self, status: int, error: dict[str, Any]) -> None:
        super().__init__(
            f"HTTP {status} {error.get('code', '')}: {error.get('message', '')}"
        )
        self.status = status
        self.error = error


def request(
    base_url: str,
    method: str,
    path: str,
    payload: Any | None = None,
    *,
    body: bytes | None = None,
    content_type: str | None = None,
    timeout: float = 60,
    envelope: bool = False,
) -> tuple[Any, Any]:
    headers = {"Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        content_type = "application/json"
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(
        base_url + path, data=body, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw = response.read()
            parsed = json.loads(raw) if raw else None
            if envelope:
                return parsed or {}, response.headers
            return (parsed or {}).get("data"), response.headers
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            error = json.loads(raw).get("error") or {}
        except (ValueError, AttributeError):
            error = {"code": "http_error", "message": raw}
        raise ApiError(exc.code, error) from exc
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"无法连接后端 {base_url}：{exc.reason}\n"
            "请先启动：.\\.venv\\Scripts\\python.exe -m uvicorn "
            "backend.main:app --host 127.0.0.1 --port 8765"
        ) from exc


def poll(base_url: str, path: str, job_id: str, timeout: float) -> dict[str, Any]:
    started = time.monotonic()
    while True:
        job, _ = request(base_url, "GET", f"{path}/{job_id}")
        if job["status"] in TERMINAL:
            return job
        if time.monotonic() - started > timeout:
            raise SystemExit(f"任务超时：{job_id}")
        time.sleep(0.5)


def download(
    base_url: str, url: str, target: Path, *, expect_image: bool
) -> dict[str, Any]:
    with urllib.request.urlopen(base_url + url, timeout=120) as response:
        content_type = response.headers.get("Content-Type", "")
        cache_control = response.headers.get("Cache-Control", "")
        data = response.read()
    if expect_image and not content_type.startswith("image/"):
        raise SystemExit(f"{url} 返回的不是图片：{content_type}")
    if expect_image and not data:
        raise SystemExit(f"{url} 返回空文件")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {
        "content_type": content_type,
        "cache_control": cache_control,
        "bytes": len(data),
    }


def upload_image(base_url: str, kit_id: str, path: Path) -> dict[str, Any]:
    boundary = f"----pcbFlow{uuid.uuid4().hex}"
    body = b"".join(
        [
            f"--{boundary}\r\n".encode("ascii"),
            (
                'Content-Disposition: form-data; name="file"; '
                f'filename="{path.name}"\r\n'
            ).encode("utf-8"),
            b"Content-Type: application/octet-stream\r\n\r\n",
            path.read_bytes(),
            b"\r\n",
            f"--{boundary}--\r\n".encode("ascii"),
        ]
    )
    data, _ = request(
        base_url,
        "POST",
        f"/api/v1/kits/{kit_id}/images",
        body=body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    return data["image"]


def load_session(prefix: str) -> tuple[str, list[str]]:
    for session_file in (PROJECT_ROOT / "data" / "camera" / "sessions").glob(
        "*/session.json"
    ):
        session = json.loads(session_file.read_text(encoding="utf-8"))
        if session["session_id"].startswith(prefix):
            captures = [item["capture_id"] for item in session["captures"]]
            if len(captures) < 2:
                raise SystemExit(f"会话 {prefix} 只有 {len(captures)} 帧")
            return session["session_id"], captures
    raise SystemExit(f"找不到会话 {prefix}，请检查 data/camera/sessions")


def stitching_record(target: str, job: dict[str, Any], seconds: float) -> dict[str, Any]:
    result = job["result"]
    quality = result["quality"]
    report = job["_report"]
    return {
        "frames": job["_frames"],
        "canvas": [result["width"], result["height"]],
        "passed": quality["passed"],
        "review_required": quality["review_required"],
        "warnings": [item["code"] for item in quality["warnings"]],
        "graph_edges": len(report.get("pair_graph", {}).get("edges", [])),
        "refine_edges": (report.get("refinement") or {}).get("edges"),
        "refine_accepted": (report.get("refinement") or {}).get("accepted"),
        "refine_dropped": [
            [item["a"], item["b"]]
            for item in (report.get("refinement") or {}).get("dropped", [])
        ],
        "seam_samples": (report.get("seam_correction") or {}).get("samples"),
        "seam_max_displacement": (report.get("seam_correction") or {}).get(
            "max_displacement_px"
        ),
        "seconds": round(seconds, 2),
        "_target": target,
    }


def compare_baseline(
    baseline: dict[str, Any], records: list[dict[str, Any]]
) -> list[str]:
    problems = []
    expected = baseline.get("sessions", {})
    for record in records:
        target = record["_target"]
        want = expected.get(target)
        if want is None:
            continue
        for key in (
            "frames",
            "canvas",
            "passed",
            "warnings",
            "graph_edges",
            "refine_edges",
            "refine_accepted",
            "refine_dropped",
            "seam_samples",
            "seam_max_displacement",
        ):
            if record.get(key) != want.get(key):
                problems.append(
                    f"{target} {key}: 期望 {want.get(key)!r}，实际 {record.get(key)!r}"
                )
    return problems


def validate_report(report: dict[str, Any], detected: dict[str, Any]) -> list[str]:
    problems = []
    if report.get("report_version") != 1:
        problems.append(f"report_version={report.get('report_version')!r}，期望 1")
    evaluation = report.get("evaluation") or {}
    if evaluation.get("status") != "not_available":
        problems.append(f"evaluation.status={evaluation.get('status')!r}")
    for key in ("kit", "standard_template", "detection", "stages", "artifacts"):
        if key not in report:
            problems.append(f"报告缺少 {key}")
    if detected.get("template_id") is None:
        problems.append("检测结果缺少 template_id")
    if (detected.get("quality") or {}).get("alignment", {}).get("passed") is not True:
        problems.append("对齐未通过")
    return problems


def run_auto_annotation(
    base_url: str,
    kit_id: str,
    run_dir: Path,
    job_timeout: float,
) -> list[str]:
    """冻结模板后跑自动标注，返回问题列表（空表示通过）。"""

    problems: list[str] = []
    try:
        created, _ = request(
            base_url,
            "POST",
            f"/api/v1/kits/{kit_id}/annotations/auto",
            {},
        )
    except ApiError as exc:
        return [f"自动标注无法启动：{exc}"]

    started = time.perf_counter()
    job = poll(base_url, "/api/v1/jobs", created["job_id"], job_timeout)
    seconds = time.perf_counter() - started
    if job["status"] != "succeeded":
        return [f"自动标注失败：{job['error']}"]

    result = job["result"]
    envelope, _ = request(
        base_url,
        "GET",
        f"/api/v1/kits/{kit_id}/annotations"
        f"?image_id={result['image_id']}&limit=500",
        envelope=True,
    )
    listing = envelope.get("data") or []
    (run_dir / "annotations.json").write_text(
        json.dumps(envelope, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    total = (envelope.get("meta") or {}).get("total", len(listing))
    if total != result["created"] + result["kept"]:
        problems.append(
            f"标注数量不一致：列表 {total}，任务 created={result['created']} "
            f"kept={result['kept']}"
        )
    if result["created"] == 0:
        problems.append("自动标注没有产出任何候选框")
    for item in listing:
        bbox = item["bbox_norm"]
        if (
            bbox["x"] + bbox["width"] > 1.000001
            or bbox["y"] + bbox["height"] > 1.000001
            or bbox["width"] <= 0
            or bbox["height"] <= 0
        ):
            problems.append(f"标注框越界：{item['id']} {bbox}")
            break
    print(
        f"自动标注 {seconds:5.2f}s created={result['created']} "
        f"kept={result['kept']} replaced={result['replaced']} "
        f"detector={result['detector']}"
    )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="无相机产品全流程自测")
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument(
        "--sessions",
        default=",".join(DEFAULT_SESSIONS),
        help="逗号分隔的会话 ID 前缀",
    )
    parser.add_argument(
        "--processing-session",
        default="40d777e3",
        help="用于板面处理与检测的会话前缀",
    )
    parser.add_argument(
        "--moving-image",
        type=Path,
        default=None,
        help="检测阶段的待测图（同一块板）；不传则跳过检测",
    )
    parser.add_argument("--baseline", type=Path, default=None)
    parser.add_argument("--write-baseline", type=Path, default=None)
    parser.add_argument("--job-timeout", type=float, default=300)
    parser.add_argument(
        "--skip-annotations",
        action="store_true",
        help="跳过冻结模板后的自动标注环节（默认执行）",
    )
    parser.add_argument("--keep-kit", action="store_true")
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "test_runs",
        help="结果目录；脚本会在下面新建 product_flow_<时间>",
    )
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")
    beijing = timezone(timedelta(hours=8))
    run_dir = args.output_dir / f"product_flow_{datetime.now(beijing):%Y%m%d_%H%M%S}"
    run_dir.mkdir(parents=True, exist_ok=True)
    targets = [item.strip() for item in args.sessions.split(",") if item.strip()]

    health, _ = request(base_url, "GET", "/api/v1/health")
    print(f"后端正常：{health['status']}，输出目录：{run_dir}")

    kit, _ = request(
        base_url,
        "POST",
        "/api/v1/kits",
        {"name": f"产品流程自测 {datetime.now():%H:%M:%S}"},
    )
    kit_id = kit["id"]
    print(f"临时套件：{kit_id}")
    records: list[dict[str, Any]] = []
    problems: list[str] = []
    kept: list[tuple[str, dict[str, Any]]] = []
    try:
        for target in targets:
            session_id, capture_ids = load_session(target)
            started = time.perf_counter()
            created, _ = request(
                base_url,
                "POST",
                f"/api/v1/kits/{kit_id}/stitching-jobs",
                {"capture_ids": capture_ids},
            )
            job = poll(base_url, "/api/v1/stitching-jobs", created["job_id"], args.job_timeout)
            seconds = time.perf_counter() - started
            if job["status"] != "succeeded":
                problems.append(f"{target} 拼接失败：{job['error']}")
                continue
            report_url = job["result"].get("quality_report_url")
            if not report_url:
                problems.append(f"{target} 缺少 quality_report_url")
                continue
            report_path = run_dir / f"{target}_quality.json"
            download(base_url, report_url, report_path, expect_image=False)
            job["_report"] = json.loads(report_path.read_text(encoding="utf-8"))
            job["_frames"] = len(capture_ids)
            record = stitching_record(target, job, seconds)
            records.append(record)
            kept.append((target, job["result"]))
            print(
                f"{target[:8]} 拼接 {seconds:5.2f}s 画布={record['canvas']} "
                f"passed={record['passed']} warnings={record['warnings']} "
                f"edges={record['graph_edges']} refine={record['refine_accepted']}/"
                f"{record['refine_edges']} seam={record['seam_samples']}/"
                f"{record['seam_max_displacement']}px"
            )

        if args.baseline and records:
            baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
            problems.extend(compare_baseline(baseline, records))
        if args.write_baseline and records:
            payload = {
                "version": 1,
                "created_at": datetime.now().astimezone().isoformat(),
                "sessions": {
                    record["_target"]: {
                        key: value
                        for key, value in record.items()
                        if key not in {"_target", "seconds"}
                    }
                    for record in records
                },
            }
            args.write_baseline.parent.mkdir(parents=True, exist_ok=True)
            args.write_baseline.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(f"基线已写入 {args.write_baseline}")

        selected = next(
            (item for item in kept if item[0] == args.processing_session), None
        )
        if selected is None:
            problems.append(f"会话 {args.processing_session} 没有成功拼接结果")
        else:
            target, stitched = selected
            started = time.perf_counter()
            created, _ = request(
                base_url,
                "POST",
                f"/api/v1/kits/{kit_id}/processing-jobs",
                {"image_id": stitched["image_id"]},
            )
            job = poll(base_url, "/api/v1/processing-jobs", created["job_id"], args.job_timeout)
            seconds = time.perf_counter() - started
            if job["status"] != "succeeded":
                problems.append(f"板面处理失败：{job['error']}")
            else:
                prepared = job["result"]
                content = download(
                    base_url,
                    prepared["rectified_image_url"],
                    run_dir / f"{target}_rectified.jpg",
                    expect_image=True,
                )
                board = prepared.get("board") or {}
                if not board.get("quad"):
                    problems.append("板面处理结果缺少 quad")
                if not (prepared.get("board") or {}).get("quality", {}).get("passed"):
                    problems.append("板面质量未通过")
                frozen, _ = request(
                    base_url,
                    "POST",
                    f"/api/v1/kits/{kit_id}/standard-template",
                    {"preparation_id": prepared["preparation_id"]},
                )
                template = frozen["template"]
                print(
                    f"板面处理 {seconds:.2f}s 矫正图={prepared['width']}x"
                    f"{prepared['height']} {content['content_type']} "
                    f"{content['bytes']}B template=v{template['version']}"
                )

                if not args.skip_annotations:
                    problems.extend(
                        run_auto_annotation(
                            base_url, kit_id, run_dir, args.job_timeout
                        )
                    )

                if args.moving_image is not None:
                    moving = upload_image(base_url, kit_id, args.moving_image)
                    started = time.perf_counter()
                    created, _ = request(
                        base_url,
                        "POST",
                        f"/api/v1/kits/{kit_id}/detection-jobs",
                        {"image_id": moving["id"]},
                    )
                    job = poll(
                        base_url, "/api/v1/detection-jobs", created["job_id"],
                        args.job_timeout,
                    )
                    seconds = time.perf_counter() - started
                    if job["status"] != "succeeded":
                        problems.append(f"检测失败：{job['error']}")
                    else:
                        detected = job["result"]
                        report_payload, _ = request(
                            base_url,
                            "GET",
                            f"/api/v1/detection-jobs/{created['job_id']}/report",
                        )
                        report = report_payload.get("report", report_payload)
                        (run_dir / "detection_report.json").write_text(
                            json.dumps(report, ensure_ascii=False, indent=2),
                            encoding="utf-8",
                        )
                        problems.extend(validate_report(report, detected))
                        for key in (
                            "rectified_image_url",
                            "aligned_image_url",
                            "overlay_image_url",
                        ):
                            url = detected.get(key)
                            if not url:
                                problems.append(f"检测结果缺少 {key}")
                                continue
                            download(
                                base_url,
                                url,
                                run_dir / f"detection_{key}.jpg",
                                expect_image=True,
                            )
                        print(
                            f"检测 {seconds:.2f}s 尺寸={detected['width']}x"
                            f"{detected['height']} cache={detected['reference_cache_hit']} "
                            f"evaluation={detected['evaluation']['status']} "
                            f"review={detected['quality']['review_required']}"
                        )
        if records:
            (run_dir / "stitching_summary.json").write_text(
                json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    finally:
        if args.keep_kit:
            print(f"套件保留：{kit_id}")
        else:
            try:
                request(base_url, "DELETE", f"/api/v1/kits/{kit_id}")
                print(f"已删除临时套件 {kit_id}")
            except (ApiError, SystemExit):
                print(f"删除套件失败，请手动清理：{kit_id}")

    if problems:
        print("\n失败项：")
        for item in problems:
            print(f"  - {item}")
        return 2
    print(f"\n全部通过，产物目录：{run_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
