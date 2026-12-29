"""组织管理请求与响应模型：学院、教研室与组织树。

字段与 `docs/database.md` 3.1 `department` 表、`docs/api.md` 2.2 保持一致。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import DepartmentType, OrgPosition


class _OrgWriteBase(BaseModel):
    """学院/教研室写入公共字段。"""

    name: str = Field(min_length=1, max_length=100, description="组织名称")
    code: str = Field(min_length=1, max_length=50, description="组织编码，活动数据唯一")
    phone: str | None = Field(default=None, max_length=30, description="联系电话")
    description: str | None = Field(default=None, max_length=2000, description="说明")
    leader_id: int | None = Field(
        default=None, ge=1, description="负责人用户 ID，必须存在于操作者数据范围内"
    )

    @field_validator("name", "code")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("不能为空")
        return stripped


class CollegeCreate(_OrgWriteBase):
    """新增学院；学院无父节点。"""


class CollegeUpdate(BaseModel):
    """编辑学院；仅提交需要变更的字段（未提交的字段保持不变）。"""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    code: str | None = Field(default=None, min_length=1, max_length=50)
    phone: str | None = Field(default=None, max_length=30)
    description: str | None = Field(default=None, max_length=2000)
    leader_id: int | None = Field(default=None, ge=1)

    @field_validator("name", "code")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("不能为空")
        return stripped


class RoomCreate(_OrgWriteBase):
    """新增教研室；必须归属一个启用学院。"""

    college_id: int = Field(ge=1, description="所属学院 ID")


class RoomUpdate(BaseModel):
    """编辑教研室；`college_id` 用于将教研室调整到其他学院。"""

    college_id: int | None = Field(default=None, ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=100)
    code: str | None = Field(default=None, min_length=1, max_length=50)
    phone: str | None = Field(default=None, max_length=30)
    description: str | None = Field(default=None, max_length=2000)
    leader_id: int | None = Field(default=None, ge=1)

    @field_validator("name", "code")
    @classmethod
    def _strip_optional(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("不能为空")
        return stripped


class OrgStatusUpdate(BaseModel):
    """启用/禁用组织。"""

    status: int = Field(ge=0, le=1, description="1 启用，0 禁用")


class OrgSortUpdate(BaseModel):
    """同层排序；值越小越靠前。"""

    sort_order: int = Field(ge=0, le=9999, description="排序值")


class OrgRead(BaseModel):
    """组织详情/列表项。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    type: DepartmentType
    #: Phase 307：院系 `COLLEGE` / 教研室 `TEACHING` / 职能部门 `FUNCTIONAL`
    kind: str | None = None
    parent_id: int | None = None
    name: str
    code: str
    leader_id: int | None = None
    leader_name: str | None = None
    phone: str | None = None
    description: str | None = None
    status: int
    sort_order: int


class OrgTreeNode(BaseModel):
    """组织树节点：学院含教研室子节点，教研室 children 为空。"""

    id: int
    type: DepartmentType
    # 2026-10-05：子节点必须带 parent_id —— 前端点教研室要用它定位所属学院。
    parent_id: int | None = None
    name: str
    code: str
    status: int
    sort_order: int
    leader_id: int | None = None
    children: list[OrgTreeNode] = Field(default_factory=list)


OrgTreeNode.model_rebuild()


# --------------------------------------------------------------------------- #
# 组织节点岗位（Phase 23 阶段四 4.2b）
# --------------------------------------------------------------------------- #
class OrgPositionItem(BaseModel):
    """岗位一项：某人担任某岗位。"""

    position: OrgPosition = Field(description="FILLER 填报人 / REVIEWER1 初审人 / REVIEWER2 复审人")
    user_id: int = Field(ge=1)
    is_agent: bool = Field(default=False, description="是否代理（休假代办）")
    remark: str | None = Field(default=None, max_length=255)


class OrgPositionsUpdate(BaseModel):
    """整体替换某组织节点的岗位集合。"""

    items: list[OrgPositionItem] = Field(default_factory=list)


class OrgPositionRead(BaseModel):
    """岗位回显。"""

    position: OrgPosition
    user_id: int
    user_name: str | None = None
    is_agent: bool = False
    remark: str | None = None
