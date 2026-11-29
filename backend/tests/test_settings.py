"""Settings 里可配置的运行参数：默认值能跑，但都不能写死。"""

from __future__ import annotations

from backend.config.settings import load_settings


def test_job_worker_count_defaults_to_adaptive(tmp_path, monkeypatch) -> None:
    """默认 0 表示按硬件自适应；显式配置才固定线程数。"""

    monkeypatch.delenv("PCB_JOB_WORKER_COUNT", raising=False)
    settings = load_settings(data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    assert settings.job_worker_count == 0


def test_job_worker_count_loads_from_environment(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("PCB_JOB_WORKER_COUNT", "3")
    settings = load_settings(data_dir=tmp_path / "data", logs_dir=tmp_path / "logs")
    assert settings.job_worker_count == 3
