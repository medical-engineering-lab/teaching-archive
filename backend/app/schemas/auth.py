"""认证相关请求与响应模型。"""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.models.enums import DataScope


class LoginRequest(BaseModel):
    """登录请求。"""

    username: str = Field(min_length=1, max_length=50, description="用户名")
    password: str = Field(min_length=1, max_length=128, description="明文密码，不出库")


class UserSummary(BaseModel):
    """用户摘要，供前端菜单与展示。"""

    id: int
    username: str
    real_name: str


class LoginResponse(BaseModel):
    """登录成功返回：访问令牌与主体摘要。刷新令牌仅通过 HttpOnly Cookie 下发。"""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserSummary
    roles: list[str]
    permissions: list[str]
    data_scope: DataScope


class RefreshResponse(BaseModel):
    """刷新成功返回：新访问令牌。刷新令牌通过 Cookie 轮换。"""

    access_token: str
    token_type: str = "bearer"
    expires_in: int


class MeResponse(BaseModel):
    """当前用户信息。"""

    id: int
    username: str
    real_name: str
    college_id: int | None = None
    department_id: int | None = None
    # Phase 94：顶栏展示所属组织（超管不展示；学院→学院名；教研/教师→学院·教研室）
    college_name: str | None = None
    department_name: str | None = None
    roles: list[str]
    permissions: list[str]
    data_scope: DataScope
    is_super: bool = False
    must_change_password: bool = False


class ChangePasswordRequest(BaseModel):
    """修改本人密码。"""

    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)
