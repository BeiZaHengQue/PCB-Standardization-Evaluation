from backend.schemas.common import ErrorResponse

KIT_ERROR_RESPONSES = {
    404: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    500: {"model": ErrorResponse},
}

# 删除/发布套件时可能因已发布或存在排队/运行中的任务返回 409。
KIT_DELETE_ERROR_RESPONSES = {
    **KIT_ERROR_RESPONSES,
    409: {"model": ErrorResponse},
}

KIT_PUBLISH_ERROR_RESPONSES = {
    **KIT_ERROR_RESPONSES,
    409: {"model": ErrorResponse},
}

IMAGE_ERROR_RESPONSES = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    413: {"model": ErrorResponse},
    415: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    500: {"model": ErrorResponse},
}

CAMERA_ERROR_RESPONSES = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    500: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}

JOB_ERROR_RESPONSES = {
    404: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
    500: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}

DETECTION_ERROR_RESPONSES = {
    **JOB_ERROR_RESPONSES,
    409: {"model": ErrorResponse},
}

ANNOTATION_ERROR_RESPONSES = {
    **KIT_ERROR_RESPONSES,
    409: {"model": ErrorResponse},
    503: {"model": ErrorResponse},
}
