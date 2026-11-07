"""人员管理请求与响应模型。"""

from __future__ import annotations

import datetime as dt
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import Gender

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RoleBrief(BaseModel):
    """用户所属角色摘要。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str


class UserCreate(BaseModel):
    """新增人员；由管理员设置初始密码，用户首次登录须修改。"""

    username: str = Field(min_length=1, max_length=50, description="登录名，活动数据唯一")
    employee_no: str = Field(min_length=1, max_length=50, description="工号，活动数据唯一")
    real_name: str = Field(min_length=1, max_length=100)
    gender: Gender = Gender.UNKNOWN
    phone: str | None = Field(default=None, max_length=30)
    email: str | None = Field(default=None, max_length=255)
    title: str | None = Field(default=None, max_length=100, description="职称")
    position: str | None = Field(default=None, max_length=100, description="职务")
    college_id: int | None = Field(default=None, ge=1)
    department_id: int | None = Field(default=None, ge=1)
    role_ids: list[int] = Field(default_factory=list, description="初始角色集合")
    password: str | None = Field(default=None, max_length=128, description="初始密码，留空默认123456，首次登录强制修改")

    @field_validator("username", "employee_no", "real_name")
    @classmethod
    def _strip_required(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("不能为空")
        return stripped

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not _EMAIL_RE.match(value):
            raise ValueError("邮箱格式不正确")
        return value


class UserUpdate(BaseModel):
    """编辑人员；登录名不可修改，仅提交需要变更的字段。"""

    employee_no: str | None = Field(default=None, min_length=1, max_length=50)
    real_name: str | None = Field(default=None, min_length=1, max_length=100)
    gender: Gender | None = None
    phone: str | None = Field(default=None, max_length=30)
    email: str | None = Field(default=None, max_length=255)
    title: str | None = Field(default=None, max_length=100)
    position: str | None = Field(default=None, max_length=100)
    college_id: int | None = Field(default=None, ge=1)
    department_id: int | None = Field(default=None, ge=1)

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        if not _EMAIL_RE.match(value):
            raise ValueError("邮箱格式不正确")
        return value


class UserStatusUpdate(BaseModel):
    """启用/禁用人员。"""

    status: int = Field(ge=0, le=1)


class UserRolesUpdate(BaseModel):
    """替换用户角色集合。"""

    role_ids: list[int] = Field(default_factory=list, description="替换后的角色 ID 集合")


class PasswordResetRequest(BaseModel):
    """管理员重置他人密码；重置后该用户须在下次登录时修改。"""

    new_password: str = Field(min_length=1, max_length=128)


class UserRead(BaseModel):
    """人员列表/详情。"""

    id: int
    username: str
    employee_no: str
    real_name: str
    gender: Gender
    phone: str | None = None
    email: str | None = None
    title: str | None = None
    position: str | None = None
    college_id: int | None = None
    college_name: str | None = None
    department_id: int | None = None
    department_name: str | None = None
    status: int
    must_change_password: bool = False
    last_login_at: dt.datetime | None = None
    roles: list[RoleBrief] = Field(default_factory=list)


class UserImportError(BaseModel):
    """导入的单行错误。"""

    row: int = Field(description="Excel 行号（从 1 开始，含表头）")
    field: str | None = Field(default=None, description="出错字段，行级错误为空")
    message: str


class UserImportPreviewRow(BaseModel):
    """校验预览的一行（Phase 181）：让操作者在正式导入前核对归属与角色。"""

    row: int = Field(description="Excel 行号（从 1 开始，含表头）")
    employee_no: str
    real_name: str
    username: str
    org_path: str = Field(description="归属展示，如「计算机学院 / 软件教研室」")
    role_names: str = Field(description="角色展示，如「教师」")


class UserImportResult(BaseModel):
    """导入结果：区分“校验预览”与“确认导入”。"""

    total: int
    valid: int
    created: int
    dry_run: bool
    errors: list[UserImportError] = Field(default_factory=list)
    #: 仅 dry_run 且有效行不多于 200 时返回；确认导入时为空。
    preview: list[UserImportPreviewRow] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 有效权限预览（Phase 23 阶段四 4.6）
# --------------------------------------------------------------------------- #
class EffectiveScopeRead(BaseModel):
    """某角色带来的数据范围。"""

    role_code: str
    role_name: str
    data_scope: str


class EffectivePermissionRead(BaseModel):
    """权限明细（含中文名与所属模块，便于分组展示）。"""

    code: str
    name: str
    module: str


class EffectiveGrantRead(BaseModel):
    """有效审核授权（临时授权即带有效期的授权）。"""

    org_id: int
    org_name: str | None = None
    target_type: str
    # 2026-10-01：展示审核层级（学院层级 / 教研室层级）
    scope_level: str | None = None
    can_reject: bool = True
    effective_from: dt.date | None = None
    effective_to: dt.date | None = None


class EffectivePermissionsRead(BaseModel):
    """多角色合并后的有效权限预览。"""

    user_id: int
    is_super: bool = False
    username: str | None = None
    real_name: str | None = None
    college_name: str | None = None
    department_name: str | None = None
    roles: list[RoleBrief] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list, description="角色权限并集（排序）")
    permission_details: list[EffectivePermissionRead] = Field(
        default_factory=list, description="权限明细（中文名 + 模块，供分组展示）"
    )
    scopes: list[EffectiveScopeRead] = Field(default_factory=list)
    # 2026-10-01：默认数据范围（按职务推导，与登录主体口径一致）
    derived_scope: str | None = None
    derived_org_name: str | None = None
    review_grants: list[EffectiveGrantRead] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# 数据范围例外（Phase 23 阶段四 4.4）
# --------------------------------------------------------------------------- #
class UserScopeItem(BaseModel):
    """一条数据范围例外。"""

    org_id: int = Field(ge=1)
    include_descendants: bool = True
    access: Literal["READ", "WRITE"] = "READ"
    remark: str | None = Field(default=None, max_length=255)


class UserScopesUpdate(BaseModel):
    """整体替换某用户的数据范围例外集合。"""

    items: list[UserScopeItem] = Field(default_factory=list)


class UserScopeRead(BaseModel):
    """例外回显。"""

    org_id: int
    org_name: str | None = None
    include_descendants: bool = True
    access: str
    remark: str | None = None


class ResolvedDataScopeRead(BaseModel):
    """推导范围 + 例外（是否例外高亮）。"""

    user_id: int
    derived_scope: str = Field(description="ALL / COLLEGE / DEPARTMENT / SELF")
    derived_org_id: int | None = None
    derived_org_name: str | None = None
    is_super: bool = False
    has_exception: bool = False
    scopes: list[UserScopeRead] = Field(default_factory=list, description="例外集合")
