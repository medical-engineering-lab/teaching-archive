"""角色与权限管理请求与响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import DataScope


class PermissionRead(BaseModel):
    """权限目录项。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str
    module: str
    action: str
    description: str | None = None


class RoleCreate(BaseModel):
    """新增角色；SUPER_ADMIN 由系统固定，不可通过本接口创建。"""

    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=50, description="角色码，活动数据唯一")
    data_scope: DataScope = DataScope.SELF
    description: str | None = Field(default=None, max_length=2000)
    permission_ids: list[int] = Field(default_factory=list, description="初始权限集合")

    @field_validator("name", "code")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("不能为空")
        return stripped


class RoleUpdate(BaseModel):
    """编辑角色与数据范围；系统角色不允许降级数据范围。"""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    data_scope: DataScope | None = None
    description: str | None = Field(default=None, max_length=2000)


class RoleRead(BaseModel):
    """角色列表/详情。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    code: str
    data_scope: DataScope
    description: str | None = None
    is_system: bool = False
    status: int


class RoleDetail(RoleRead):
    """角色详情，含权限集合。"""

    permissions: list[PermissionRead] = Field(default_factory=list)


class RolePermissionsUpdate(BaseModel):
    """替换角色权限集合。"""

    permission_ids: list[int] = Field(default_factory=list)
