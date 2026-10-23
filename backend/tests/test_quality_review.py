from __future__ import annotations

from backend.config.settings import DEFAULT_REVIEW_WARNING_CODES, load_settings
from backend.services.quality_review import apply_review_required, needs_review


def test_failed_quality_always_requires_review() -> None:
    quality = {"passed": False, "warnings": []}

    assert needs_review(quality, frozenset()) is True


def test_review_depends_on_configured_warning_codes() -> None:
    chain_drift = {"passed": True, "warnings": [{"code": "chain_drift"}]}
    low_coverage = {"passed": True, "warnings": [{"code": "low_coverage"}]}

    # chain_drift 默认不触发复核，需要时可通过配置打开。
    assert needs_review(chain_drift, DEFAULT_REVIEW_WARNING_CODES) is False
    assert needs_review(chain_drift, frozenset({"chain_drift"})) is True
    assert needs_review(low_coverage, DEFAULT_REVIEW_WARNING_CODES) is True


def test_empty_codes_only_reviews_failed_quality() -> None:
    quality = {"passed": True, "warnings": [{"code": "low_coverage"}]}

    assert needs_review(quality, frozenset()) is False


def test_chain_drift_residual_threshold_is_independent_of_codes() -> None:
    quality = {
        "passed": True,
        "warnings": [{"code": "chain_drift"}],
        "max_chain_residual_px": 16.5,
    }

    assert needs_review(quality, frozenset(), chain_drift_px=10.0) is True
    quality["max_chain_residual_px"] = 9.9
    assert needs_review(quality, frozenset(), chain_drift_px=10.0) is False
    # 不配置阈值或配置为 0 时，只按告警码判断。
    assert needs_review(quality, frozenset()) is False
    assert needs_review(quality, frozenset(), chain_drift_px=0) is False


def test_apply_review_required_writes_flag_in_place() -> None:
    quality = {"passed": True, "warnings": [{"code": "duplicate_capture"}]}

    returned = apply_review_required(quality, frozenset({"duplicate_capture"}))

    assert returned is quality
    assert quality["review_required"] is True


def test_review_codes_load_from_environment(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PCB_REVIEW_WARNING_CODES", "chain_drift, low_coverage")
    settings = load_settings(data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    assert settings.review_warning_codes == frozenset(
        {"chain_drift", "low_coverage"}
    )

    # 空字符串表示关闭“按告警触发复核”，只保留质量未通过时的复核。
    monkeypatch.setenv("PCB_REVIEW_WARNING_CODES", "")
    settings = load_settings(data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    assert settings.review_warning_codes == frozenset()

    monkeypatch.delenv("PCB_REVIEW_WARNING_CODES")
    settings = load_settings(data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    assert settings.review_warning_codes == DEFAULT_REVIEW_WARNING_CODES


def test_chain_drift_threshold_loads_from_environment(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PCB_CHAIN_DRIFT_REVIEW_PX", "15.5")
    settings = load_settings(data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    assert settings.chain_drift_review_px == 15.5

    monkeypatch.setenv("PCB_CHAIN_DRIFT_REVIEW_PX", "0")
    settings = load_settings(data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    assert settings.chain_drift_review_px == 0

    monkeypatch.delenv("PCB_CHAIN_DRIFT_REVIEW_PX")
    settings = load_settings(data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    assert settings.chain_drift_review_px == 10.0
