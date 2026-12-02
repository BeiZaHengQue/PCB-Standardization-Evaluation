"""防止 load_settings 的显式默认值与 Settings 字段默认值再次漂移。

2026-12-02：按类阈值/偏移表只在 dataclass 字段里更新，load_settings 仍写死
旧四类，生产环境丢掉按类阈值，导致大量在位元件被判 needs_review。
"""

from __future__ import annotations

from backend.config.settings import Settings, load_settings


def _clear_region_env(monkeypatch) -> None:
    for name in (
        "PCB_REGION_CATEGORY_PASS_SCORES",
        "PCB_REGION_CATEGORY_SHIFT_PX",
    ):
        monkeypatch.delenv(name, raising=False)


def test_load_settings_keeps_category_pass_scores(monkeypatch) -> None:
    _clear_region_env(monkeypatch)
    settings = load_settings()

    pass_scores = dict(settings.region_category_pass_scores)
    assert pass_scores["接口"] == 0.42
    assert pass_scores["排针"] == 0.35
    assert pass_scores["芯片"] == 0.55


def test_load_settings_keeps_category_shift_px(monkeypatch) -> None:
    _clear_region_env(monkeypatch)
    settings = load_settings()

    shift = dict(settings.region_category_shift_px)
    assert shift["拨动开关"] == 25.0
    assert shift["电解电容"] == 40.0
    assert shift["排针"] == 30.0


def test_a_route_defaults_to_x_group(monkeypatch) -> None:
    _clear_region_env(monkeypatch)
    monkeypatch.delenv("PCB_DETECTOR_PIPELINE_CONFIG_A", raising=False)

    settings = load_settings()
    assert settings.detector_pipeline_config_path_a.name == "pcb_x.yaml"


def test_load_settings_keeps_direction_categories(monkeypatch) -> None:
    _clear_region_env(monkeypatch)
    monkeypatch.delenv("PCB_SCORING_DIRECTION_CATEGORIES", raising=False)
    settings = load_settings()

    categories = set(settings.scoring_direction_categories)
    assert {"贴片发光二极管", "电解电容", "光敏电阻", "电位器"} <= categories
    # 无方向要求的类别不能列进来，否则会误报装反。
    assert "按钮开关" not in categories
    assert "贴片电阻" not in categories


def test_load_settings_defaults_match_dataclass(monkeypatch, tmp_path) -> None:
    _clear_region_env(monkeypatch)
    loaded = load_settings(data_dir=tmp_path, logs_dir=tmp_path)
    direct = Settings(
        project_root=tmp_path,
        data_dir=tmp_path,
        logs_dir=tmp_path,
    )

    assert (
        loaded.region_category_pass_scores
        == direct.region_category_pass_scores
    )
    assert (
        loaded.region_category_shift_px == direct.region_category_shift_px
    )
    assert loaded.scoring_luma_limits == direct.scoring_luma_limits
