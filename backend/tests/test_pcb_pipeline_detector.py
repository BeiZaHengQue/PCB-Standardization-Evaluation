from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from backend.config.settings import Settings
from backend.services.container import Container
from backend.vision.detector import DetectorError
from backend.vision.pcb_pipeline_detector import (
    PcbPipelineDetector,
    tile_for_shape,
)


class FakeDetection:
    def __init__(self, label: str, box: tuple[float, float, float, float], score: float, class_id: int) -> None:
        self.label = label
        self.box = box
        self.score = score
        self.class_id = class_id


class FakeInspector:
    def __init__(self, detections: list[FakeDetection] | None = None) -> None:
        self.detections = detections or []
        self.calls = 0

    def inspect(self, image: np.ndarray, *, keep_unknown: bool = False) -> list[FakeDetection]:
        self.calls += 1
        return list(self.detections)


def write_config(
    tmp_path: Path,
    weights: Path | None = None,
    cls_weights: Path | None = None,
) -> Path:
    weights = weights or (tmp_path / "checkpoint" / "det.pt")
    config = tmp_path / "configs" / "pcb_inspect.yaml"
    config.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"det_weights: {weights.as_posix()}"]
    if cls_weights is not None:
        lines.append(f"cls_weights: {cls_weights.as_posix()}")
    lines.append("tile: 320")
    config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return config


def make_detector(
    tmp_path: Path, detections: list[FakeDetection] | None = None
) -> tuple[PcbPipelineDetector, FakeInspector]:
    config = write_config(tmp_path)
    inspector = FakeInspector(detections)
    detector = PcbPipelineDetector(config, inspector_factory=lambda _: inspector)
    return detector, inspector


def test_detect_keeps_class_names_and_boxes(tmp_path: Path) -> None:
    detections = [
        FakeDetection("贴片发光二极管", (1.0, 2.0, 11.0, 12.0), 0.93, 1),
        FakeDetection("瓷片电容", (20.0, 30.0, 40.0, 50.0), 0.88, 14),
        FakeDetection("光敏电阻", (5.0, 5.0, 9.0, 9.0), 0.5, 19),
    ]
    detector, inspector = make_detector(tmp_path, detections)

    boxes = detector.detect(np.zeros((10, 10, 3), dtype=np.uint8))

    assert inspector.calls == 1
    assert [box.class_name for box in boxes] == [
        "贴片发光二极管",
        "瓷片电容",
        "光敏电阻",
    ]
    assert boxes[0].class_id == 1
    assert boxes[0].confidence == pytest.approx(0.93)
    assert (boxes[1].x1, boxes[1].y1, boxes[1].x2, boxes[1].y2) == (
        20.0,
        30.0,
        40.0,
        50.0,
    )


def test_class_aliases_can_be_overridden(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    inspector = FakeInspector(
        [FakeDetection("贴片发光二极管", (0.0, 0.0, 1.0, 1.0), 0.9, 1)]
    )
    detector = PcbPipelineDetector(
        config,
        class_aliases={"贴片发光二极管": "发光二极管"},
        inspector_factory=lambda _: inspector,
    )

    boxes = detector.detect(np.zeros((4, 4, 3), dtype=np.uint8))

    assert boxes[0].class_name == "发光二极管"


def test_detect_rejects_empty_image(tmp_path: Path) -> None:
    detector, inspector = make_detector(tmp_path)

    with pytest.raises(DetectorError):
        detector.detect(np.zeros((0, 0, 3), dtype=np.uint8))

    assert inspector.calls == 0


def test_detect_wraps_inspector_errors(tmp_path: Path) -> None:
    class BrokenInspector:
        def inspect(self, image, *, keep_unknown=False):
            raise RuntimeError("boom")

    config = write_config(tmp_path)
    detector = PcbPipelineDetector(config, inspector_factory=lambda _: BrokenInspector())

    with pytest.raises(DetectorError):
        detector.detect(np.zeros((4, 4, 3), dtype=np.uint8))


def test_reads_detection_and_classification_weights(tmp_path: Path) -> None:
    config = write_config(
        tmp_path,
        weights=tmp_path / "checkpoint" / "det.pt",
        cls_weights=tmp_path / "checkpoint" / "cls.pt",
    )
    detector = PcbPipelineDetector(config)

    assert detector.weights == tmp_path / "checkpoint" / "det.pt"
    assert detector.classification_weights == tmp_path / "checkpoint" / "cls.pt"


def test_available_requires_config_and_weights(tmp_path: Path, monkeypatch) -> None:
    import backend.vision.pcb_pipeline_detector as module

    monkeypatch.setattr(
        module.importlib.util,
        "find_spec",
        lambda name: object() if name in {"ultralytics", "yaml", "PIL"} else None,
    )
    missing_config = PcbPipelineDetector(tmp_path / "nope.yaml")
    assert missing_config.available() is False

    config = write_config(tmp_path)
    detector = PcbPipelineDetector(config)
    assert detector.available() is False  # 权重文件还没创建

    weights = tmp_path / "checkpoint" / "det.pt"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(b"%fake")
    assert detector.available() is True
    assert detector.weights == weights


def test_tile_adapts_to_image_short_side(tmp_path: Path) -> None:
    assert tile_for_shape((1116, 1774, 3)) == 640
    assert tile_for_shape((1651, 2636, 3)) == 320
    assert tile_for_shape((3072, 4096, 3)) == 320

    class FakeConfig:
        tile = 999

    class InspectorWithCfg(FakeInspector):
        def __init__(self) -> None:
            super().__init__([])
            self.cfg = FakeConfig()

    config = write_config(tmp_path)
    inspector = InspectorWithCfg()
    detector = PcbPipelineDetector(config, inspector_factory=lambda _: inspector)

    detector.detect(np.zeros((1116, 1774, 3), dtype=np.uint8))
    assert inspector.cfg.tile == 640
    detector.detect(np.zeros((1651, 2636, 3), dtype=np.uint8))
    assert inspector.cfg.tile == 320


def test_available_rejects_lfs_pointer_weights(tmp_path: Path, monkeypatch) -> None:
    import backend.vision.pcb_pipeline_detector as module

    monkeypatch.setattr(
        module.importlib.util,
        "find_spec",
        lambda name: object() if name in {"ultralytics", "yaml", "PIL"} else None,
    )
    config = write_config(tmp_path)
    weights = tmp_path / "checkpoint" / "det.pt"
    weights.parent.mkdir(parents=True)
    weights.write_bytes(
        b"version https://git-lfs.github.com/spec/v1\noid sha256:deadbeef\n"
    )

    assert PcbPipelineDetector(config).available() is False


def test_container_uses_pipeline_engine(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    settings = Settings(
        project_root=tmp_path,
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
        detector_engine="pcb_yolo",
        detector_pipeline_config=config,
    )

    container = Container.create(settings)

    assert isinstance(container.annotation_service.detector, PcbPipelineDetector)
