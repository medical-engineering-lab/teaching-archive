"""档案栏目请求与响应模型：栏目树、年度要求与负责人。"""

from __future__ import annotations

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import RequiredCountMode, RequirementScopeType

# 填报周期（方案 C 完整版）：semester 会按学期拆成两条任务，其余按学年一条。
FormFrequency = Literal["annual", "semester", "on_change", "first", "na"]

# 填报类型（2026-11-19）：栏目固有属性，决定这类档案怎么维护。
#  UPLOAD = 只有文件上传（word）；FORM = 在线表格（多人填 + 一人审）+ 佐证材料；
#  AUTO   = 由其他表格自动汇总。
EntryMode = Literal["UPLOAD", "FORM", "AUTO"]


def _normalize_extensions(values: list[str] | None) -> list[str] | None:
    if values is None:
        return None
    result: list[str] = []
    for raw in values:
        ext = str(raw).strip().lower()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = f".{ext}"
        if ext not in result:
            result.append(ext)
    return result


class CategoryCreate(BaseModel):
    """新增栏目；`level` 由服务端按父节点推导。"""

    parent_id: int | None = Field(default=None, ge=1)
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=50, description="栏目编码，活动数据唯一")
    description: str | None = Field(default=None, max_length=2000)
    required: bool = False
    annual_required: bool = False
    form_frequency: FormFrequency = "annual"
    allowed_extensions: list[str] | None = None
    entry_mode: EntryMode = "FORM"
    needs_evidence: bool = False

    @field_validator("name", "code")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("不能为空")
        return stripped

    @field_validator("allowed_extensions")
    @classmethod
    def _exts(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_extensions(value)


class CategoryUpdate(BaseModel):
    """编辑栏目；父子关系通过移动接口调整。"""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    code: str | None = Field(default=None, min_length=1, max_length=50)
    description: str | None = Field(default=None, max_length=2000)
    required: bool | None = None
    annual_required: bool | None = None
    form_frequency: FormFrequency | None = None
    allowed_extensions: list[str] | None = None
    entry_mode: EntryMode | None = None
    needs_evidence: bool | None = None

    @field_validator("allowed_extensions")
    @classmethod
    def _exts(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_extensions(value)


class CategoryMove(BaseModel):
    """移动栏目；`parent_id` 为空表示移到根。"""

    parent_id: int | None = Field(default=None, ge=1)


class CategorySort(BaseModel):
    """同层排序。"""

    sort_order: int = Field(ge=0, le=9999)


class CategoryStatus(BaseModel):
    """启用/禁用栏目。"""

    status: int = Field(ge=0, le=1)


class CategoryRead(BaseModel):
    """栏目平铺项。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    parent_id: int | None = None
    name: str
    code: str
    description: str | None = None
    level: int
    required: bool
    annual_required: bool
    form_frequency: FormFrequency = "annual"
    allowed_extensions: list[str] | None = None
    entry_mode: EntryMode = "FORM"
    needs_evidence: bool = False
    status: int
    sort_order: int


class CategoryTreeNode(BaseModel):
    """栏目树节点。"""

    id: int
    name: str
    code: str
    level: int
    required: bool
    annual_required: bool
    form_frequency: FormFrequency = "annual"
    entry_mode: EntryMode = "FORM"
    needs_evidence: bool = False
    # 2026-11-19：该条目有没有 word 空白表模板（决定界面给不给「下载模板」）
    has_template: bool = False
    status: int
    sort_order: int
    children: list[CategoryTreeNode] = Field(default_factory=list)


CategoryTreeNode.model_rebuild()


class ResponsibleItem(BaseModel):
    """负责人的一项。"""

    user_id: int = Field(ge=1)
    is_primary: bool = False
    start_date: dt.date | None = None
    end_date: dt.date | None = None

    @field_validator("end_date")
    @classmethod
    def _range(cls, value: dt.date | None, info) -> dt.date | None:  # noqa: ANN001
        start = info.data.get("start_date")
        if value is not None and start is not None and value < start:
            raise ValueError("结束日期不能早于开始日期")
        return value


class ResponsibleUpdate(BaseModel):
    """替换栏目负责人集合。"""

    responsibles: list[ResponsibleItem] = Field(default_factory=list)


class ResponsibleRead(BaseModel):
    """负责人视图。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    username: str | None = None
    real_name: str | None = None
    is_primary: bool
    start_date: dt.date | None = None
    end_date: dt.date | None = None


class AnnualRequirementUpsert(BaseModel):
    """创建/更新年度要求。"""

    scope_type: RequirementScopeType
    college_id: int | None = Field(default=None, ge=1)
    department_id: int | None = Field(default=None, ge=1)
    required: bool = True
    required_count_mode: RequiredCountMode = RequiredCountMode.FIXED
    required_count: int = Field(default=1, ge=0, le=999)
    deadline: dt.date | None = None
    allowed_extensions: list[str] | None = None
    status: int = Field(default=1, ge=0, le=1)

    @field_validator("allowed_extensions")
    @classmethod
    def _exts(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_extensions(value)


class AnnualRequirementRead(BaseModel):
    """年度要求视图。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    category_id: int
    year: int
    scope_type: RequirementScopeType
    college_id: int | None = None
    college_name: str | None = None
    department_id: int | None = None
    department_name: str | None = None
    required: bool
    required_count_mode: RequiredCountMode
    required_count: int
    deadline: dt.date | None = None
    allowed_extensions: list[str] | None = None
    status: int
