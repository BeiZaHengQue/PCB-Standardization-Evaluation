"""``tools/rectify_images.py`` 的批量提取矫正行为。"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import cv2
import pytest

from backend.tests.helpers import make_board_scene

TOOL_PATH = Path(__file__).resolve().parents[2] / "tools" / "rectify_images.py"


def load_tool():
    spec = importlib.util.spec_from_file_location("rectify_images", TOOL_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_image(path: Path, image) -> None:
    """测试自己写图也要绕开 OpenCV 的中文路径限制。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    ok, buffer = cv2.imencode(path.suffix, image)
    assert ok
    buffer.tofile(str(path))


def run_tool(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["rectify_images.py", *args])
    return load_tool().main()


def test_rectifies_images_and_writes_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 目录名带中文，顺带验证绕开 OpenCV 中文路径限制。
    source = tmp_path / "原始图" / "套件A"
    source.mkdir(parents=True)
    scene, _ = make_board_scene()
    write_image(source / "board.jpg", scene)

    output = tmp_path / "矫正图"
    code = run_tool(
        monkeypatch,
        "--input",
        str(tmp_path / "原始图"),
        "--output",
        str(output),
        "--recursive",
        "--quiet",
        "--mask",
        "--overlay",
    )

    assert code == 0
    # 输出保持输入的相对结构，扩展名统一为 .jpg。
    assert (output / "套件A" / "board.jpg").is_file()
    assert (output / "masks" / "套件A" / "board.png").is_file()
    assert (output / "overlays" / "套件A" / "board.jpg").is_file()

    payload = json.loads((output / "metrics.json").read_text(encoding="utf-8"))
    assert payload["total"] == 1
    assert payload["passed"] == 1
    assert payload["failed"] == 0
    item = payload["items"][0]
    assert item["passed"] is True
    assert item["failure_code"] is None
    # 紧裁边界要经过旋转插值和 bbox 取整，允许 ±2px 数值噪声。
    assert item["size"][0] == pytest.approx(720, abs=2)
    assert item["size"][1] == pytest.approx(520, abs=2)


def test_unreadable_image_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in"
    source.mkdir()
    (source / "broken.jpg").write_bytes(b"not an image")

    output = tmp_path / "out"
    code = run_tool(
        monkeypatch,
        "--input",
        str(source),
        "--output",
        str(output),
        "--quiet",
    )

    # 一张都没成功，返回 2 让调用方感知；失败原因仍写进报告。
    assert code == 2
    payload = json.loads((output / "metrics.json").read_text(encoding="utf-8"))
    assert payload["total"] == 1
    assert payload["failed"] == 1
    assert payload["failures"] == {"image_unreadable": 1}
    assert not (output / "broken.jpg").exists()


def test_duplicate_stems_do_not_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "in"
    source.mkdir()
    scene, _ = make_board_scene()
    write_image(source / "board.jpg", scene)
    write_image(source / "board.png", scene)

    output = tmp_path / "out"
    code = run_tool(
        monkeypatch,
        "--input",
        str(source),
        "--output",
        str(output),
        "--quiet",
    )

    assert code == 0
    assert (output / "board.jpg").is_file()
    assert (output / "board_2.jpg").is_file()


def test_rejects_output_equal_to_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """输出目录就是输入目录时必须拒绝，否则会原地覆盖原图。"""

    source = tmp_path / "raw"
    scene, _ = make_board_scene()
    write_image(source / "board.jpg", scene)

    with pytest.raises(SystemExit) as exc:
        run_tool(
            monkeypatch,
            "--input",
            str(source),
            "--output",
            str(source),
            "--quiet",
        )

    assert "覆盖原图" in str(exc.value)
    assert (source / "board.jpg").is_file()
