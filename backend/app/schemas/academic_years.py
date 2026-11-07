"""学年请求与响应模型。"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, ConfigDict, Field


class AcademicYearCreate(BaseModel):
    """创建学年；`end_year` 固定为 `start_year + 1`。"""

    start_year: int = Field(ge=2000, le=2100, description="学年起始年")
    label: str | None = Field(default=None, max_length=20, description="展示名，默认 2026-2027")
    start_date: dt.date | None = Field(default=None, description="默认当年 09-01")
    end_date: dt.date | None = Field(default=None, description="默认次年 08-31")
    term1_start_date: dt.date | None = Field(default=None, description="第一学期开始，默认学年开始日")
    term1_end_date: dt.date | None = Field(default=None, description="第一学期结束，默认第一学期截止日")
    term1_deadline: dt.date | None = Field(
        default=None, description="第一学期截止（学年配置），默认次年 01-31"
    )
    term2_start_date: dt.date | None = Field(default=None, description="第二学期开始，默认第一学期结束后一天")
    term2_end_date: dt.date | None = Field(default=None, description="第二学期结束，默认学年结束日")
    term2_deadline: dt.date | None = Field(
        default=None, description="第二学期截止（学年配置），默认学年结束日"
    )
    current_term: int = Field(default=0, ge=0, le=2, description="当前学期：0 未指定 / 1 第一学期 / 2 第二学期")
    is_current: bool = False


class AcademicYearUpdate(BaseModel):
    """编辑学年展示名、起止日期、学期截止与启用状态。"""

    label: str | None = Field(default=None, max_length=20)
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    term1_start_date: dt.date | None = None
    term1_end_date: dt.date | None = None
    term1_deadline: dt.date | None = None
    term2_start_date: dt.date | None = None
    term2_end_date: dt.date | None = None
    term2_deadline: dt.date | None = None
    current_term: int | None = Field(default=None, ge=0, le=2)
    status: int | None = Field(default=None, ge=0, le=1)


class AcademicYearRead(BaseModel):
    """学年视图。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    label: str
    start_year: int
    end_year: int
    start_date: dt.date
    end_date: dt.date
    term1_start_date: dt.date
    term1_end_date: dt.date
    term1_deadline: dt.date | None = None
    term2_start_date: dt.date
    term2_end_date: dt.date
    term2_deadline: dt.date | None = None
    current_term: int
    is_current: bool
    status: int
