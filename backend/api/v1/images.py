from __future__ import annotations

import logging
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse

from backend.api.deps import ContainerDep, RequestIdDep
from backend.api.responses import IMAGE_ERROR_RESPONSES, KIT_ERROR_RESPONSES
from backend.core.errors import (
    FILE_NOT_FOUND,
    FILE_TOO_LARGE,
    FILE_TYPE_NOT_SUPPORTED,
    STANDARD_IMAGE_NOT_DELETABLE,
    AppError,
)
from backend.schemas.common import ListResponse, ResponseMeta, SingleResponse
from backend.schemas.image import (
    DeleteImageData,
    DetectionImageUploadData,
    ExistingFileRef,
    ImageAsset,
    ImageTrashEntry,
    PurgeImageTrashData,
    RestoreImageTrashData,
    StandardImageUploadData,
)
from backend.services.image_service import IMAGE_ORIGIN_CAMERA

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/kits", tags=["images"])


async def read_upload_limited(file: UploadFile, max_bytes: int) -> bytes:
    """读取上传内容；``max_bytes <= 0`` 表示不限制（本地运行默认）。"""

    if max_bytes <= 0:
        return await file.read()

    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise AppError(
                413,
                FILE_TOO_LARGE,
                "上传文件超过大小限制",
                details={"max_bytes": max_bytes},
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _read_registered_image(
    container: Any, file_id: str
) -> tuple[bytes, dict[str, Any]]:
    """读取已登记文件的字节与登记记录，校验图片类型与大小。"""

    record, path = container.image_service.resolve_file(file_id)
    content_type = str(record.get("content_type") or "")
    if not content_type.startswith("image/"):
        raise AppError(
            422,
            FILE_TYPE_NOT_SUPPORTED,
            "只能导入图片文件",
            details={"file_id": file_id, "content_type": content_type},
        )
    max_bytes = container.settings.max_upload_bytes
    if max_bytes > 0 and path.stat().st_size > max_bytes:
        raise AppError(
            413,
            FILE_TOO_LARGE,
            "文件超过大小限制",
            details={"max_bytes": max_bytes},
        )
    return path.read_bytes(), record


def _mark_capture_imported(
    container: Any, record: dict[str, Any], image_id: str
) -> None:
    """拍照文件导入套件后，回写相机会话里的导入标记。

    关闭会话时用它区分「已导入」与「未处理」，决定清文件还是自动导入。
    标记失败不影响导入本身，只记日志。
    """

    session_id = record.get("session_id")
    file_id = record.get("file_id")
    if not session_id or not file_id:
        return
    try:
        container.camera_service.mark_capture_imported(
            str(session_id), str(file_id), image_id
        )
    except Exception:  # noqa: BLE001 - 会话已删除等情况不影响导入
        logger.exception(
            "回写拍照导入标记失败 session_id=%s file_id=%s",
            session_id,
            file_id,
        )


@router.post(
    "/{kit_id}/standard-image",
    response_model=SingleResponse[StandardImageUploadData],
    status_code=201,
    responses=IMAGE_ERROR_RESPONSES,
)
async def upload_standard_image(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    response: Response,
    file: Annotated[UploadFile, File(...)],
    auto_annotate: Annotated[bool, Form()] = True,
) -> SingleResponse[StandardImageUploadData]:
    """上传/更换套件的标准图。

    草稿页的主入口：本地选图或扫码直传都走这里。直传不会自动跑
    「板面处理 → 冻结模板 → 自动标注」，由前端显式串这三步；同一张图
    重复上传返回 200 与 ``duplicate=true``，不重复落盘。
    """

    # 已发布套件必须先下线；自动标注等任务运行中也不允许换标准图。
    kit = container.kit_service.get(str(kit_id))
    container.kit_service.assert_editable(kit, action="更换标准图")
    container.job_service.assert_kit_idle(str(kit_id))

    data = await read_upload_limited(file, container.settings.max_upload_bytes)
    result = container.image_service.upload_standard_image(
        str(kit_id),
        filename=file.filename,
        data=data,
    )
    if result["duplicate"]:
        response.status_code = 200
    elif auto_annotate:
        try:
            result["annotation_job"] = (
                container.job_service.create_auto_annotation_job(
                    str(kit_id), image_id=result["image"]["id"]
                )
            )
        except AppError as exc:
            # 标准图已保存成功；自动标注启动失败只提示，不回滚上传。
            result["warnings"].append(
                {"code": exc.code, "message": exc.message}
            )
    return SingleResponse[StandardImageUploadData](
        data=StandardImageUploadData(**result), request_id=request_id
    )


@router.post(
    "/{kit_id}/standard-image/from-file",
    response_model=SingleResponse[StandardImageUploadData],
    status_code=201,
    responses=IMAGE_ERROR_RESPONSES,
)
def import_standard_image_from_file(
    kit_id: UUID,
    payload: ExistingFileRef,
    container: ContainerDep,
    request_id: RequestIdDep,
    response: Response,
) -> SingleResponse[StandardImageUploadData]:
    """把已登记的文件导入为套件标准图。

    电脑摄像头入口使用：``POST /camera/sessions/{id}/captures`` 拍照后，
    用 ``capture.image.id`` 调这里。文件会复制进套件目录，原拍照记录保留。
    后续「板面处理 → 冻结模板 → 自动标注」仍由前端显式串（同上传入口）。
    """

    kit = container.kit_service.get(str(kit_id))
    container.kit_service.assert_editable(kit, action="更换标准图")
    container.job_service.assert_kit_idle(str(kit_id))

    data, record = _read_registered_image(container, payload.file_id)
    filename = record.get("original_filename")
    # 电脑摄像头入口：自动标注按来源走 A 组模型。
    result = container.image_service.upload_standard_image(
        str(kit_id),
        filename=filename if isinstance(filename, str) else None,
        data=data,
        origin=IMAGE_ORIGIN_CAMERA,
    )
    _mark_capture_imported(container, record, str(result["image"]["id"]))
    if result["duplicate"]:
        response.status_code = 200
    elif payload.auto_annotate:
        try:
            result["annotation_job"] = (
                container.job_service.create_auto_annotation_job(
                    str(kit_id), image_id=result["image"]["id"]
                )
            )
        except AppError as exc:
            result["warnings"].append(
                {"code": exc.code, "message": exc.message}
            )
    return SingleResponse[StandardImageUploadData](
        data=StandardImageUploadData(**result), request_id=request_id
    )


@router.post(
    "/{kit_id}/images",
    response_model=SingleResponse[DetectionImageUploadData],
    status_code=201,
    responses=IMAGE_ERROR_RESPONSES,
)
async def upload_detection_image(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    response: Response,
    file: Annotated[UploadFile, File(...)],
) -> SingleResponse[DetectionImageUploadData]:
    """上传待测板图片；不会修改套件的标准图或标准模板引用。

    检测页的主入口，已发布套件也可直接上传。同一张图重复上传返回 200 与
    ``duplicate=true``，复用套件里已有的那张。
    """

    data = await read_upload_limited(file, container.settings.max_upload_bytes)
    result = container.image_service.upload_detection_image(
        str(kit_id), filename=file.filename, data=data
    )
    if result["duplicate"]:
        response.status_code = 200
    return SingleResponse[DetectionImageUploadData](
        data=DetectionImageUploadData(**result), request_id=request_id
    )


@router.post(
    "/{kit_id}/images/from-file",
    response_model=SingleResponse[DetectionImageUploadData],
    status_code=201,
    responses=IMAGE_ERROR_RESPONSES,
)
def import_detection_image_from_file(
    kit_id: UUID,
    payload: ExistingFileRef,
    container: ContainerDep,
    request_id: RequestIdDep,
    response: Response,
) -> SingleResponse[DetectionImageUploadData]:
    """把已登记的文件导入为待测图（电脑摄像头拍照后使用）。"""

    data, record = _read_registered_image(container, payload.file_id)
    filename = record.get("original_filename")
    result = container.image_service.upload_detection_image(
        str(kit_id),
        filename=filename if isinstance(filename, str) else None,
        data=data,
        origin=IMAGE_ORIGIN_CAMERA,
    )
    _mark_capture_imported(container, record, str(result["image"]["id"]))
    if result["duplicate"]:
        response.status_code = 200
    return SingleResponse[DetectionImageUploadData](
        data=DetectionImageUploadData(**result), request_id=request_id
    )


@router.delete(
    "/{kit_id}/images/{image_id}",
    response_model=SingleResponse[DeleteImageData],
    responses=IMAGE_ERROR_RESPONSES,
)
def delete_image(
    kit_id: UUID,
    image_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[DeleteImageData]:
    # 有排队/运行中的任务时删图会让任务读到已删除的文件。
    container.job_service.assert_kit_idle(str(kit_id))
    kit = container.kit_service.get(str(kit_id))
    asset = container.image_service.get_image_asset(kit["id"], str(image_id))
    if asset is None:
        raise AppError(404, FILE_NOT_FOUND, "未找到该套件的图片")
    # 标准图只能通过更换进入回收站，直接删除会让套件失去标准侧。
    if (
        asset.get("kind") == "standard_uploaded"
        or (kit.get("standard_image") or {}).get("id") == str(image_id)
    ):
        raise AppError(
            409,
            STANDARD_IMAGE_NOT_DELETABLE,
            "标准图不能直接删除，请通过更换标准图替换",
        )

    # 待测图不物理删除：连同标注、派生文件一起移入图片回收站，7 天内可还原。
    result = container.image_trash_service.trash_image(
        kit["id"], str(image_id)
    )
    return SingleResponse[DeleteImageData](
        data=DeleteImageData(**result), request_id=request_id
    )


@router.get(
    "/{kit_id}/images",
    response_model=ListResponse[ImageAsset],
    responses=KIT_ERROR_RESPONSES,
)
def list_images(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListResponse[ImageAsset]:
    images, total = container.image_service.list_images(
        str(kit_id), limit=limit, offset=offset
    )
    return ListResponse[ImageAsset](
        data=[ImageAsset(**image) for image in images],
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )


@router.get(
    "/{kit_id}/images/trash",
    response_model=ListResponse[ImageTrashEntry],
    responses=KIT_ERROR_RESPONSES,
)
def list_image_trash(
    kit_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
    kind: Annotated[
        Literal["standard", "detection"] | None, Query()
    ] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ListResponse[ImageTrashEntry]:
    """图片回收站：删除时间倒序，可按标准/待测分类过滤。"""

    entries, total = container.image_trash_service.list_trash(
        str(kit_id), kind=kind, limit=limit, offset=offset
    )
    return ListResponse[ImageTrashEntry](
        data=[ImageTrashEntry(**entry) for entry in entries],
        meta=ResponseMeta(total=total, limit=limit, offset=offset),
        request_id=request_id,
    )


@router.post(
    "/{kit_id}/images/trash/{entry_id}/restore",
    response_model=SingleResponse[RestoreImageTrashData],
    responses=IMAGE_ERROR_RESPONSES,
)
def restore_image_trash(
    kit_id: UUID,
    entry_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[RestoreImageTrashData]:
    """还原一张图：原 ``image_id`` 与文件路径不变，派生数据需重新生成。

    标准图还原时若套件已有标准图，先把当前标准图移入回收站，等价于换回旧图。
    """

    container.job_service.assert_kit_idle(str(kit_id))
    result = container.image_trash_service.restore(
        str(kit_id), str(entry_id)
    )
    return SingleResponse[RestoreImageTrashData](
        data=RestoreImageTrashData(**result), request_id=request_id
    )


@router.delete(
    "/{kit_id}/images/trash/{entry_id}",
    response_model=SingleResponse[PurgeImageTrashData],
    responses=IMAGE_ERROR_RESPONSES,
)
def purge_image_trash(
    kit_id: UUID,
    entry_id: UUID,
    container: ContainerDep,
    request_id: RequestIdDep,
) -> SingleResponse[PurgeImageTrashData]:
    """立即彻底删除回收站条目，不等保留期。"""

    result = container.image_trash_service.purge(
        str(kit_id), str(entry_id)
    )
    return SingleResponse[PurgeImageTrashData](
        data=PurgeImageTrashData(**result), request_id=request_id
    )


@router.get(
    "/{kit_id}/images/trash/{entry_id}/thumbnail",
    response_class=FileResponse,
    responses=IMAGE_ERROR_RESPONSES,
)
def get_image_trash_thumbnail(
    kit_id: UUID,
    entry_id: UUID,
    container: ContainerDep,
) -> FileResponse:
    path = container.image_trash_service.thumbnail_path(
        str(kit_id), str(entry_id)
    )
    return FileResponse(
        path,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "private, max-age=3600",
            "X-Content-Type-Options": "nosniff",
        },
    )


