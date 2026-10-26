"""评估泛化对比自测：同板重拍 / 同型号不同板 / 不同板。

自动标注依赖检测模型，模型对新板型失效时评估层就无从谈起。这个工具用
**网格标注**代替自动标注，把评估层单独拎出来测：在标准图上铺 M×N 个等分
网格框（确认为标注），再对待测板跑正常检测任务，读取 ``evaluation`` 分布。
网格框没有元件语义，因此只能回答“同一块板重拍 vs 换一块板”的可区分性，
不能替代真实元件标注。

用法（每个 ``--pair`` 是 ``标准图,待测图``，可重复）：

    .\\.venv\\Scripts\\python.exe tools\\eval_generalization_selftest.py `
        --pair data\\a.jpg,data\\b.jpg `
        --pair data\\c.jpg,data\\d.jpg

产物写到 ``data/test_runs/generalization_<时间>/``，含每组检测报告、评估总览
图和 ``generalization_summary.json``。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median
from typing import Any

from product_flow_selftest import (
    PROJECT_ROOT,
    ApiError,
    download,
    poll,
    request,
    upload_image,
)

GRID_COMPONENT = "GridPatch"


def parse_pairs(values: list[str]) -> list[tuple[Path, Path]]:
    pairs: list[tuple[Path, Path]] = []
    for value in values:
        parts = [item.strip() for item in value.split(",") if item.strip()]
        if len(parts) != 2:
            raise SystemExit(f"--pair 需要 标准图,待测图 两段：{value}")
        pairs.append((Path(parts[0]), Path(parts[1])))
    if not pairs:
        raise SystemExit("至少需要一个 --pair")
    return pairs


def quantiles(scores: list[float]) -> dict[str, float] | None:
    if not scores:
        return None
    ordered = sorted(scores)
    return {
        "min": round(ordered[0], 4),
        "p10": round(ordered[max(0, int(len(ordered) * 0.1) - 1)], 4),
        "median": round(median(ordered), 4),
        "p90": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))], 4),
        "max": round(ordered[-1], 4),
    }


def create_grid_annotations(
    base_url: str,
    kit_id: str,
    image_id: str,
    *,
    rows: int,
    cols: int,
    margin: float,
) -> int:
    """在矫正图上铺等分网格，返回创建的标注数。"""

    created = 0
    cell_w = 1.0 / cols
    cell_h = 1.0 / rows
    offset = (1.0 - margin) / 2.0
    for row in range(rows):
        for col in range(cols):
            bbox = {
                "x": round(col * cell_w + cell_w * offset, 6),
                "y": round(row * cell_h + cell_h * offset, 6),
                "width": round(cell_w * margin, 6),
                "height": round(cell_h * margin, 6),
            }
            request(
                base_url,
                "POST",
                f"/api/v1/kits/{kit_id}/annotations",
                {
                    "image_id": image_id,
                    "component_name": GRID_COMPONENT,
                    "bbox_norm": bbox,
                    "status": "confirmed",
                },
            )
            created += 1
    return created


def run_pair(
    base_url: str,
    standard: Path,
    moving: Path,
    *,
    rows: int,
    cols: int,
    margin: float,
    job_timeout: float,
    run_dir: Path,
    label: str,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "label": label,
        "standard": str(standard),
        "moving": str(moving),
    }
    kit, _ = request(
        base_url,
        "POST",
        "/api/v1/kits",
        {"name": f"泛化对比 {label} {datetime.now():%H:%M:%S}"},
    )
    kit_id = kit["id"]
    try:
        uploaded = upload_image(base_url, kit_id, standard, standard=True)
        created, _ = request(
            base_url,
            "POST",
            f"/api/v1/kits/{kit_id}/processing-jobs",
            {"image_id": uploaded["id"]},
        )
        job = poll(base_url, "/api/v1/processing-jobs", created["job_id"], job_timeout)
        if job["status"] != "succeeded":
            record["error"] = f"标准图板面处理失败：{job['error']}"
            return record
        prepared = job["result"]
        frozen, _ = request(
            base_url,
            "POST",
            f"/api/v1/kits/{kit_id}/standard-template",
            {"preparation_id": prepared["preparation_id"]},
        )
        template = frozen["template"]
        record["standard_rectified"] = [prepared["width"], prepared["height"]]
        record["grid_annotations"] = create_grid_annotations(
            base_url,
            kit_id,
            template["rectified_image_id"],
            rows=rows,
            cols=cols,
            margin=margin,
        )

        moving_asset = upload_image(base_url, kit_id, moving)
        started = time.perf_counter()
        created, _ = request(
            base_url,
            "POST",
            f"/api/v1/kits/{kit_id}/detection-jobs",
            {"image_id": moving_asset["id"]},
        )
        job = poll(base_url, "/api/v1/detection-jobs", created["job_id"], job_timeout)
        record["seconds"] = round(time.perf_counter() - started, 2)
        if job["status"] != "succeeded":
            record["error"] = job["error"]
            return record

        report_payload, _ = request(
            base_url,
            "GET",
            f"/api/v1/detection-jobs/{created['job_id']}/report",
        )
        report = report_payload.get("report", report_payload)
        (run_dir / f"{label}_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        detected = job["result"]
        stage = (report.get("stages") or {}).get("alignment") or {}
        record["alignment"] = {
            "passed": stage.get("passed"),
            "matches": stage.get("matches"),
            "inliers": stage.get("inliers"),
            "inlier_ratio": stage.get("inlier_ratio"),
            "reprojection_error": stage.get("reprojection_error"),
            "overlap_ratio": stage.get("overlap_ratio"),
        }
        overlay_url = (
            ((report.get("evaluation") or {}).get("overlay_image_url"))
            or detected.get("overlay_image_url")
        )
        if overlay_url:
            download(
                base_url,
                overlay_url,
                run_dir / f"{label}_overlay.jpg",
                expect_image=True,
            )
        evaluation = report.get("evaluation") or detected.get("evaluation") or {}
        items = evaluation.get("items") or []
        record["evaluation_status"] = evaluation.get("status")
        record["evaluation_summary"] = evaluation.get("summary")
        record["score_quantiles"] = quantiles(
            [float(item["score"]) for item in items if item.get("score") is not None]
        )
        record["by_status"] = {}
        for item in items:
            bucket = record["by_status"].setdefault(item["status"], [])
            if item.get("score") is not None:
                bucket.append(float(item["score"]))
        record["by_status"] = {
            key: quantiles(values) for key, values in record["by_status"].items()
        }
        record["reasons"] = sorted(
            {item["reason"] for item in items if item.get("reason")}
        )
        return record
    except ApiError as exc:
        record["error"] = f"HTTP {exc.status}: {exc.error}"
        return record
    finally:
        try:
            request(base_url, "DELETE", f"/api/v1/kits/{kit_id}")
        except (ApiError, SystemExit):
            print(f"  删除套件失败，请手动清理：{kit_id}")


def print_record(record: dict[str, Any]) -> None:
    head = f"[{record['label']}] {Path(record['moving']).name}"
    if record.get("error"):
        print(f"{head} 失败：{record['error']}")
        return
    alignment = record.get("alignment") or {}
    print(
        f"{head} 对齐 inliers={alignment.get('inliers')} "
        f"ratio={alignment.get('inlier_ratio')} "
        f"err={alignment.get('reprojection_error')}px "
        f"overlap={alignment.get('overlap_ratio')}"
    )
    summary = record.get("evaluation_summary") or {}
    quant = record.get("score_quantiles") or {}
    print(
        f"  评估 status={record.get('evaluation_status')} "
        f"total={summary.get('total', 0)} pass={summary.get('pass', 0)} "
        f"shifted={summary.get('shifted', 0)} changed={summary.get('changed', 0)} "
        f"unknown={summary.get('unknown', 0)} "
        f"score_gap={quant.get('min')}~{quant.get('max')} "
        f"median={quant.get('median')}"
    )
    if record.get("reasons"):
        print(f"  非 pass 原因：{record['reasons']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="评估层泛化对比自测（网格标注）")
    parser.add_argument("--base-url", default="http://127.0.0.1:8765")
    parser.add_argument(
        "--pair",
        dest="pairs",
        action="append",
        default=[],
        metavar="标准图,待测图",
        help="一对图片，可重复",
    )
    parser.add_argument("--grid", default="10x8", help="网格列x行，默认 10x8")
    parser.add_argument("--margin", type=float, default=0.8, help="网格框内缩比例")
    parser.add_argument("--job-timeout", type=float, default=600)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "test_runs",
    )
    args = parser.parse_args()

    pairs = parse_pairs(args.pairs)
    try:
        cols, rows = (int(value) for value in args.grid.lower().split("x"))
    except ValueError:
        raise SystemExit(f"--grid 需要 列x行：{args.grid}") from None
    if not (0.0 < args.margin <= 1.0):
        raise SystemExit("--margin 必须在 (0, 1] 之间")

    base_url = args.base_url.rstrip("/")
    beijing = timezone(timedelta(hours=8))
    run_dir = args.output_dir / f"generalization_{datetime.now(beijing):%Y%m%d_%H%M%S}"
    run_dir.mkdir(parents=True, exist_ok=True)
    health, _ = request(base_url, "GET", "/api/v1/health")
    print(f"后端正常：{health['status']}，输出目录：{run_dir}")

    records: list[dict[str, Any]] = []
    for index, (standard, moving) in enumerate(pairs, start=1):
        label = f"pair{index}"
        print(f"\n=== {label}: {standard.name} → {moving.name} ===")
        record = run_pair(
            base_url,
            standard,
            moving,
            rows=rows,
            cols=cols,
            margin=args.margin,
            job_timeout=args.job_timeout,
            run_dir=run_dir,
            label=label,
        )
        records.append(record)
        print_record(record)

    payload = {
        "created_at": datetime.now(beijing).isoformat(),
        "grid": {"cols": cols, "rows": rows, "margin": args.margin},
        "pairs": records,
    }
    (run_dir / "generalization_summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"\n汇总已写入 {run_dir / 'generalization_summary.json'}")
    return 0 if all(not record.get("error") for record in records) else 2


if __name__ == "__main__":
    sys.exit(main())
