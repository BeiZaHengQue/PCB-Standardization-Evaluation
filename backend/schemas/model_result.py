from __future__ import annotations

from pydantic import BaseModel


class ModelResultModel(BaseModel):
    """生成快照时使用的模型信息。"""

    name: str
    class_count: int | None = None


class ModelResultView(BaseModel):
    """标注查看页的模型结果图；只读，不参与标注数据。"""

    image_id: str
    image_url: str
    annotations_count: int
    model: ModelResultModel
    generated_at: str
