from __future__ import annotations

from typing import Any


class PipelineError(RuntimeError):
    """处理流程失败；``stage`` 用于告诉调用方失败发生在哪一段。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        stage: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.stage = stage
        self.details = details or {}


class PreparationError(RuntimeError):
    """板面提取失败；只携带视觉层质量，具体错误码由流程层决定。"""

    def __init__(self, quality: dict[str, Any]) -> None:
        super().__init__("板面提取失败")
        self.quality = quality


class TemplateError(RuntimeError):
    """标准模板不可用。"""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        cause_code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.cause_code = cause_code
        self.details = details or {}
