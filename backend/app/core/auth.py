"""认证依赖与主体（Principal）模型。

执行链：解析 Bearer -> 加载用户与角色/权限 -> 校验状态与密码版本 -> 注入 Principal。
权限与数据范围在此统一解析，禁止在路由中散落 SUPER_ADMIN 判断或仅查路由参数。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_session
from app.core.errors import BusinessError, ErrorCode, forbidden, unauthorized
from app.core.security import CSRF_COOKIE, REFRESH_COOKIE, decode_access_token, verify_csrf_token
from app.core.session_store import require_session
from app.models.enums import DataScope
from app.repositories.identity_repository import load_principal as _load_principal

# 数据范围宽度排序：数字越大表示可见范围越宽。多角色用户取最宽范围。
_SCOPE_RANK: dict[DataScope, int] = {
    DataScope.SELF: 0,
    DataScope.DEPARTMENT: 1,
    DataScope.COLLEGE: 2,
    DataScope.ALL: 3,
}

_SUPER_ROLE = "SUPER_ADMIN"


@dataclass
class Principal:
    """请求主体。权限与数据范围已由后端统一解析，前端只用于菜单渲染。"""

    user_id: int
    username: str
    real_name: str
    college_id: int | None
    department_id: int | None
    roles: tuple[str, ...] = field(default_factory=tuple)
    permissions: frozenset[str] = field(default_factory=frozenset)
    data_scope: DataScope = DataScope.SELF
    # 数据范围**例外**组织节点（Phase 23 阶段四 4.4，来自 user_scope）。
    scope_exception_org_ids: tuple[int, ...] = ()
    password_version: int = 0
    is_super: bool = False
    must_change_password: bool = False

    @property
    def role_set(self) -> frozenset[str]:
        return frozenset(self.roles)

    def allows_org(self, *, org_id: int, parent_id: int | None = None) -> bool:
        """组织节点是否落在数据范围内（含例外）。

        例外按**两级树**语义生效：命中例外节点本身，或命中其直接子节点。
        """
        if self.is_super or self.data_scope == DataScope.ALL:
            return True
        if org_id in self.scope_exception_org_ids:
            return True
        if parent_id is not None and parent_id in self.scope_exception_org_ids:
            return True
        return False

    def has_permission(self, *codes: str, require_all: bool = True) -> bool:
        """超级管理员无条件通过；其余按有效权限集合判定。"""
        if self.is_super:
            return True
        if not codes:
            return True
        if require_all:
            return set(codes) <= self.permissions
        return len(set(codes) & self.permissions) > 0


def widen_data_scope(scopes: list[DataScope]) -> DataScope:
    """取多个角色中最宽的数据范围。"""
    if not scopes:
        return DataScope.SELF
    return max(scopes, key=lambda s: _SCOPE_RANK[s])


# 键必须与 `sys_role.code` 一致（数据库里为**大写**）——P0 修正：
# 原为小写，`.get(code)` 对真实角色码全部落空 → 所有非超管塌缩成 SELF。
ROLE_SCOPE_CAP: dict[str, DataScope] = {
    "SUPER_ADMIN": DataScope.ALL,
    "COLLEGE_ADMIN": DataScope.COLLEGE,
    # Phase 346：档案检查要看全院的院系档案 + 各教研室档案 → COLLEGE
    "ARCHIVE_INSPECTOR": DataScope.COLLEGE,
    "DEPARTMENT_ADMIN": DataScope.DEPARTMENT,
    # 2026-09-30 定案：最低权限（教师）只能看到自己的 —— 档案/任务/统计/组织一律 SELF。
    "TEACHER": DataScope.SELF,
}


def resolve_org_data_scope(
    *, is_super: bool, role_codes: list[str], college_id: int | None, department_id: int | None
) -> DataScope:
    """数据范围层级 = 角色授权的**上限** ∩ 组织归属（Phase 23 8.15 验收 P0-1 修正）。

    - 超管恒 `ALL`；
    - 上限取用户全部活动角色映射中最宽的一档（`ROLE_SCOPE_CAP`）；
    - **组织归属只做降级校验，不再放大层级**：上限要求教研室而无 `department_id`
      → 降至 `COLLEGE`（有 `college_id`）→ 再降至 `SELF`；
      上限为 `COLLEGE` 而无 `college_id` → `SELF`；
    - 无任何活动角色由 `build_principal` 直接拒绝登录（不再默认 `SELF` 放行）。
    """
    if is_super:
        return DataScope.ALL
    if not role_codes:
        # 无角色：由调用方拒绝，这里防御性返回 SELF（不可见任何组织数据）
        return DataScope.SELF
    caps = [ROLE_SCOPE_CAP.get(str(code).upper(), DataScope.SELF) for code in role_codes]
    order = {DataScope.SELF: 0, DataScope.DEPARTMENT: 1, DataScope.COLLEGE: 2, DataScope.ALL: 3}
    cap = max(caps, key=lambda s: order[s])
    if cap == DataScope.ALL:
        return DataScope.ALL
    # ★ 2026-09-30 修复：SELF 必须**提前返回**。此前没有这一支，教师（cap=SELF）
    # 会因为「有教研室归属」落到下面的 DEPARTMENT 分支，数据范围被放大成整室 ——
    # 仅改 ROLE_SCOPE_CAP 不生效。组织归属只能**降级**层级，不能**放大**。
    if cap == DataScope.SELF:
        return DataScope.SELF
    if cap == DataScope.COLLEGE:
        return DataScope.COLLEGE if college_id is not None else DataScope.SELF
    # cap == DEPARTMENT：须实际挂在教研室；仅挂学院则降级 COLLEGE；否则 SELF
    if department_id is not None:
        return DataScope.DEPARTMENT
    if college_id is not None:
        return DataScope.COLLEGE
    return DataScope.SELF


def build_principal(user: Any) -> Principal:
    """从已加载的用户对象计算主体（有效权限 + 由组织节点推导的数据范围 + 例外）。"""
    role_codes: list[str] = []
    permission_codes: set[str] = set()
    is_super = False
    for role in user.roles:
        if getattr(role, "deleted_at", None) is not None or role.status != 1:
            continue
        role_codes.append(role.code)
        if role.code == _SUPER_ROLE:
            is_super = True
        for perm in role.permissions:
            permission_codes.add(perm.code)

    if is_super:
        from app.core.bootstrap_data import ALL_PERMISSION_CODES

        permission_codes = set(ALL_PERMISSION_CODES)

    if not role_codes and not is_super:
        # 8.15 验收 P0-1：无任何活动角色不允许登录/持有令牌（存量令牌即刻失效）
        raise unauthorized("账号未绑定任何有效角色，请联系管理员")

    # 例外：只取活动行（4.4）
    exception_org_ids = tuple(
        sorted(
            {
                scope.org_id
                for scope in getattr(user, "scopes", []) or []
                if getattr(scope, "deleted_at", None) is None
            }
        )
    )

    password_version = 0
    changed_at = getattr(user, "password_changed_at", None)
    if changed_at is not None:
        password_version = int(changed_at.timestamp())

    return Principal(
        user_id=user.id,
        username=user.username,
        real_name=user.real_name,
        college_id=user.college_id,
        department_id=user.department_id,
        roles=tuple(role_codes),
        permissions=frozenset(permission_codes),
    data_scope=resolve_org_data_scope(
        is_super=is_super,
        role_codes=role_codes,
        college_id=user.college_id,
        department_id=user.department_id,
    ),
        scope_exception_org_ids=exception_org_ids,
        password_version=password_version,
        is_super=is_super,
        must_change_password=bool(getattr(user, "must_change_password", False)),
    )


async def get_current_principal(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> Principal:
    """从 Bearer 令牌解析并加载主体；任何失败统一转为 401。"""
    header = request.headers.get("Authorization")
    if not header or not header.lower().startswith("bearer "):
        raise unauthorized("缺少访问令牌")
    raw = header[len("Bearer ") :].strip()
    payload = decode_access_token(raw)
    await require_session(payload.sub, payload.session_id)
    principal = await _load_principal(session, payload.sub, payload.password_version)
    return principal


async def get_optional_principal(
    request: Request,
    session: AsyncSession = Depends(get_session),
) -> Principal | None:
    """允许匿名的主体解析：供「票据或权限」双路径的内容接口使用。

    无 Bearer 头或令牌无效时返回 None（由调用方决定是否走票据路径），
    不抛出 401，避免持有有效票据的预览请求被认证拦截。
    """
    header = request.headers.get("Authorization")
    if not header or not header.lower().startswith("bearer "):
        return None
    try:
        raw = header[len("Bearer ") :].strip()
        payload = decode_access_token(raw)
        await require_session(payload.sub, payload.session_id)
        return await _load_principal(session, payload.sub, payload.password_version)
    except BusinessError:
        return None


def require_permissions(*codes: str, require_all: bool = True):
    """权限依赖工厂：在 Principal 基础上校验权限码。"""

    async def _checker(principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.has_permission(*codes, require_all=require_all):
            raise forbidden("无权限执行该操作", ErrorCode.PERMISSION_DENIED)
        return principal

    return _checker


def verify_csrf(request: Request) -> None:
    """双提交 CSRF 校验：请求头令牌必须与可读 Cookie 一致。CSRF 关闭时放行。"""
    settings = get_settings()
    if not settings.CSRF_ENABLED:
        return
    header_value = request.headers.get("X-CSRF-Token")
    cookie_value = request.cookies.get(CSRF_COOKIE)
    if not verify_csrf_token(header_value, cookie_value):
        raise forbidden("CSRF 令牌校验失败", ErrorCode.CSRF_FAILED)


def verify_origin(request: Request) -> None:
    """写请求 Origin 校验：无 Origin 放行；否则按白名单与开发环境本机来源判定。"""
    settings = get_settings()
    if not settings.is_allowed_origin(request.headers.get("origin")):
        raise forbidden("请求来源不被允许", ErrorCode.CSRF_FAILED)


async def verify_refresh_cookie(request: Request) -> str:
    """读取并校验 Refresh Cookie 存在性，返回原始密钥。"""
    secret = request.cookies.get(REFRESH_COOKIE)
    if not secret:
        raise unauthorized("刷新令牌缺失")
    return secret


_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def enforce_write_security(request: Request) -> None:
    """路由级依赖：写请求统一执行 Origin 与双提交 CSRF 校验。GET 等方法自动放行。"""
    if request.method.upper() in _WRITE_METHODS:
        verify_origin(request)
        verify_csrf(request)


__all__ = [
    "Principal",
    "widen_data_scope",
    "build_principal",
    "get_current_principal",
    "get_optional_principal",
    "require_permissions",
    "verify_csrf",
    "verify_origin",
    "verify_refresh_cookie",
    "enforce_write_security",
]
