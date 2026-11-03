"""扫码直传真机验证：给套件生成上传二维码并保存 PNG。

先启动后端（默认 8765），再运行：

    .\\.venv\\Scripts\\python.exe tools\\capture_qr.py --role standard
    .\\.venv\\Scripts\\python.exe tools\\capture_qr.py --kit-id <套件ID> --role detection

不传 ``--kit-id`` 时会列出套件和 ID。二维码内容指向局域网地址，手机需与
电脑连同一个 Wi-Fi；生成后用手机扫码打开上传页即可验证拍照、相册多选、
HEIC 转换与 HTTP 文件选择是否正常。

本脚本只是最小验证入口，正式电脑端入口由前端同事接
``POST /api/v1/kits/{kit_id}/capture-sessions``。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def request_json(method: str, url: str, payload: dict | None = None) -> dict:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url, data=data, headers=headers, method=method
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def download(url: str, path: Path) -> None:
    with urllib.request.urlopen(url, timeout=10) as response:
        path.write_bytes(response.read())


def list_kits(base: str) -> list[dict]:
    body = request_json("GET", f"{base}/api/v1/kits?limit=100")
    return body["data"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    parser.add_argument("--kit-id", default=None)
    parser.add_argument(
        "--role",
        choices=("standard", "detection"),
        default="detection",
        help="standard=标准图，detection=待测图",
    )
    parser.add_argument(
        "--out-dir",
        default=str(PROJECT_ROOT / "data" / "capture_qr"),
        help="二维码 PNG 保存目录",
    )
    args = parser.parse_args()
    base = args.base.rstrip("/")

    kit_id = args.kit_id
    if not kit_id:
        kits = list_kits(base)
        if not kits:
            print("还没有套件，先在电脑端创建套件。", file=sys.stderr)
            return 1
        print("可用套件：")
        for kit in kits:
            print(f"  {kit['id']}  {kit['name']}  ({kit['status']})")
        print("\n用 --kit-id 指定要生成二维码的套件。")
        return 1

    try:
        body = request_json(
            "POST",
            f"{base}/api/v1/kits/{kit_id}/capture-sessions",
            {"role": args.role},
        )
    except urllib.error.HTTPError as exc:
        print(f"创建会话失败：{exc.code} {exc.read().decode('utf-8', 'replace')}")
        return 1

    session = body["data"]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    png_path = out_dir / f"{args.role}_{stamp}.png"
    download(f"{base}{session['qr_png_url']}", png_path)

    role_name = "标准图" if args.role == "standard" else "待测图"
    limit_text = f"{session['limit']} 张" if session["limit"] else "不限张数"
    print(f"套件：{session['kit_name']}（{kit_id}）")
    print(f"用途：{role_name}，{limit_text}（有效期内）")
    network = session.get("network") or {}
    ssid = network.get("ssid") or "未连接 Wi-Fi"
    print(f"当前网络：{ssid}（{network.get('ip') or '—'}）")
    print(f"手机地址：{session['url']}")
    print(f"二维码：{png_path}")
    print(f"有效期至：{session['expires_at']}")
    print("\n手机扫码前请先连到同一个 Wi-Fi，或直接在手机浏览器打开上面的地址。")
    print(f"打不开时先在手机访问 http://{urlsplit(session['url']).netloc}"
          "/api/v1/health 自检。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
