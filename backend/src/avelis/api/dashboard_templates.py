"""模板只接收语义层绑定，不接收客户端构造的查询、版本或组件树。"""

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class DashboardTemplateIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=200)
    layout: Literal["ranking", "trend"]
    metric_code: str = Field(min_length=1, max_length=64)
    secondary_metric_code: str | None = Field(default=None, min_length=1, max_length=64)
    dimension: str = Field(min_length=1, max_length=255)
    start_date: date
    end_date: date
    rolling: bool = False


class DashboardTemplateMetricOut(BaseModel):
    code: str
    name: str
    dimensions: list[str]
    dimension_labels: dict[str, str] = Field(default_factory=dict)
    data_grain: str


class TemplateSourceOut(BaseModel):
    """由服务端生成的受治理查询。仅用于看板输出，不能作为固定卡片的来源。"""

    type: Literal["template"]
