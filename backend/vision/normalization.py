from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from backend.vision.alignment import AlignOptions, AlignQuality, AlignResult, align_to_reference
from backend.vision.board import BoardOptions, BoardQuality, BoardResult, extract_board

logger = logging.getLogger(__name__)

FailureCode = str

CODE_REFERENCE_BOARD_FAILED = "normalize_reference_board_failed"
CODE_MOVING_BOARD_FAILED = "normalize_moving_board_failed"
CODE_ALIGNMENT_FAILED = "normalize_alignment_failed"

STAGE_REFERENCE_BOARD = "reference_board"
STAGE_MOVING_BOARD = "moving_board"
STAGE_ALIGNMENT = "alignment"


@dataclass(frozen=True, slots=True)
class NormalizeOptions:
    """归一化流水线的组合参数。"""

    board: BoardOptions = field(default_factory=BoardOptions)
    align: AlignOptions = field(default_factory=AlignOptions)


@dataclass(slots=True)
class NormalizeQuality:
    """归一化质量摘要。

    ``stage`` 指向失败发生的阶段；``cause_code`` 是板提取或对齐模块给出的原始
    失败码，便于定位具体原因。``reference_board``、``moving_board`` 和
    ``alignment`` 保留各阶段的完整指标，即使流水线在后续阶段失败也不丢弃。
    """

    passed: bool
    warnings: list[dict[str, str]]
    reference_board: BoardQuality
    moving_board: BoardQuality | None = None
    alignment: AlignQuality | None = None
    stage: str | None = None
    failure_code: FailureCode | None = None
    failure_message: str | None = None
    cause_code: FailureCode | None = None

    def to_dict(self, *, include_internal: bool = False) -> dict[str, Any]:
        quality: dict[str, Any] = {
            "passed": self.passed,
            "warnings": self.warnings,
        }
        if include_internal:
            quality.update(
                {
                    "stage": self.stage,
                    "failure_code": self.failure_code,
                    "failure_message": self.failure_message,
                    "cause_code": self.cause_code,
                    "reference_board": self.reference_board.to_dict(),
                    "moving_board": (
                        self.moving_board.to_dict() if self.moving_board is not None else None
                    ),
                    "alignment": (
                        self.alignment.to_dict() if self.alignment is not None else None
                    ),
                }
            )
        return quality


@dataclass(slots=True)
class NormalizeResult:
    """归一化结果。

    成功时 ``reference_image`` 是标准板矫正图，``aligned_image`` 是变换到同一
    坐标系、与标准板同高宽的待测图，可直接交给 ``RegionEvaluator``。
    失败时不返回半成品图像，两张图均为 ``None``；各阶段指标仍保留在
    ``quality`` 与 ``*_board``/``alignment`` 字段中用于诊断。
    """

    reference_image: np.ndarray | None
    aligned_image: np.ndarray | None
    reference_board: BoardResult
    moving_board: BoardResult | None
    alignment: AlignResult | None
    quality: NormalizeQuality


def normalize_pair(
    reference: np.ndarray | None,
    moving: np.ndarray | None,
    options: NormalizeOptions | None = None,
) -> NormalizeResult:
    """把待测图归一化到标准图的板面坐标系。

    ``reference`` 是套件标准图，``moving`` 是待测拼接图。两者都应包含完整的
    PCB 板及其周围背景：先分别提取并矫正板面，再把待测板对齐到标准板坐标系。
    标准图只包含板面、没有可分割背景时会以 ``normalize_reference_board_failed``
    失败，而不是悄悄跳过提取，避免两边坐标系口径不一致。
    """

    opts = options or NormalizeOptions()
    warnings: list[dict[str, str]] = []

    reference_board = extract_board(reference, opts.board)
    warnings.extend(_tag_warnings(reference_board, STAGE_REFERENCE_BOARD))
    if not reference_board.quality.passed:
        return _failure(
            code=CODE_REFERENCE_BOARD_FAILED,
            stage=STAGE_REFERENCE_BOARD,
            cause=reference_board.quality.failure_code,
            message=f"标准图板面提取失败：{reference_board.quality.failure_message}",
            warnings=warnings,
            reference_board=reference_board,
        )

    moving_board = extract_board(moving, opts.board)
    warnings.extend(_tag_warnings(moving_board, STAGE_MOVING_BOARD))
    if not moving_board.quality.passed:
        return _failure(
            code=CODE_MOVING_BOARD_FAILED,
            stage=STAGE_MOVING_BOARD,
            cause=moving_board.quality.failure_code,
            message=f"待测图板面提取失败：{moving_board.quality.failure_message}",
            warnings=warnings,
            reference_board=reference_board,
            moving_board=moving_board,
        )

    reference_image = reference_board.image
    moving_image = moving_board.image
    if reference_image is None or moving_image is None:
        # extract_board 承诺 passed=True 时返回图像，这里只防内部状态不一致。
        reference_missing = reference_image is None
        return _failure(
            code=(
                CODE_REFERENCE_BOARD_FAILED if reference_missing else CODE_MOVING_BOARD_FAILED
            ),
            stage=STAGE_REFERENCE_BOARD if reference_missing else STAGE_MOVING_BOARD,
            cause="board_result_inconsistent",
            message="板提取报告成功但未返回矫正图，内部状态不一致。",
            warnings=warnings,
            reference_board=reference_board,
            moving_board=moving_board,
        )

    alignment = align_to_reference(reference_image, moving_image, opts.align)
    if not alignment.quality.passed:
        return _failure(
            code=CODE_ALIGNMENT_FAILED,
            stage=STAGE_ALIGNMENT,
            cause=alignment.quality.failure_code,
            message=f"板面对齐失败：{alignment.quality.failure_message}",
            warnings=warnings,
            reference_board=reference_board,
            moving_board=moving_board,
            alignment=alignment,
        )

    if alignment.image is None:
        return _failure(
            code=CODE_ALIGNMENT_FAILED,
            stage=STAGE_ALIGNMENT,
            cause="align_result_inconsistent",
            message="对齐报告成功但未返回图像，内部状态不一致。",
            warnings=warnings,
            reference_board=reference_board,
            moving_board=moving_board,
            alignment=alignment,
        )

    quality = NormalizeQuality(
        passed=True,
        warnings=warnings,
        reference_board=reference_board.quality,
        moving_board=moving_board.quality,
        alignment=alignment.quality,
    )
    logger.info(
        "归一化完成 reference=%sx%s moving=%s -> matches=%s inliers=%s overlap=%s",
        reference_board.image.shape[1],
        reference_board.image.shape[0],
        moving_board.image.shape[:2],
        alignment.quality.matches,
        alignment.quality.inliers,
        alignment.quality.overlap_ratio,
    )
    return NormalizeResult(
        reference_image=reference_board.image,
        aligned_image=alignment.image,
        reference_board=reference_board,
        moving_board=moving_board,
        alignment=alignment,
        quality=quality,
    )


def _tag_warnings(board: BoardResult, stage: str) -> list[dict[str, str]]:
    """复制板提取告警并标明来自标准图还是待测图，避免修改原始结果。"""

    return [{**warning, "stage": stage} for warning in board.quality.warnings]


def _failure(
    *,
    code: FailureCode,
    stage: str,
    cause: FailureCode | None,
    message: str,
    warnings: list[dict[str, str]],
    reference_board: BoardResult,
    moving_board: BoardResult | None = None,
    alignment: AlignResult | None = None,
) -> NormalizeResult:
    logger.warning(
        "归一化失败 stage=%s code=%s cause=%s message=%s", stage, code, cause, message
    )
    return NormalizeResult(
        reference_image=None,
        aligned_image=None,
        reference_board=reference_board,
        moving_board=moving_board,
        alignment=alignment,
        quality=NormalizeQuality(
            passed=False,
            warnings=warnings,
            reference_board=reference_board.quality,
            moving_board=moving_board.quality if moving_board is not None else None,
            alignment=alignment.quality if alignment is not None else None,
            stage=stage,
            failure_code=code,
            failure_message=message,
            cause_code=cause,
        ),
    )
