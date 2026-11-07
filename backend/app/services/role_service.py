"""角色与权限服务：角色 CRUD、权限替换与权限目录。

分层：`API -> Service -> Repository -> Model`。权限码在 API 层校验；本层负责
系统角色保护、编码唯一、角色占用检查与操作日志。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.bootstrap_data import ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode, conflict, forbidden, not_found
from app.models.enums import DataScope, OperationType
from app.models.user import Permission, Role
from app.repositories import audit_repository, role_repository
from app.schemas.roles import (
    PermissionRead,
    RoleCreate,
    RoleDetail,
    RolePermissionsUpdate,
    RoleRead,
    RoleUpdate,
)

MODULE = "role"
TARGET_TYPE = "role"
SUPER_ROLE = "SUPER_ADMIN"


def _to_read(role: Role) -> RoleRead:
    return RoleRead(
        id=role.id,
        name=role.name,
        code=role.code,
        data_scope=DataScope(role.data_scope),
        description=role.description,
        is_system=role.is_system,
        status=role.status,
    )


def _perm_read(permission: Permission) -> PermissionRead:
    return PermissionRead(
        id=permission.id,
        name=permission.name,
        code=permission.code,
        module=permission.module,
        action=permission.action,
        description=permission.description,
    )


async def _detail(session: AsyncSession, role: Role) -> RoleDetail:
    perms = await role_repository.permissions_for_role(session, role.id)
    return RoleDetail(**_to_read(role).model_dump(), permissions=[_perm_read(p) for p in perms])


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation_type: OperationType,
    role: Role,
    *,
    detail: dict[str, Any] | None,
    meta: dict[str, Any],
) -> None:
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=operation_type,
        target_type=TARGET_TYPE,
        target_id=role.id,
        target_name=role.name,
        detail=detail,
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


async def _get_role(session: AsyncSession, role_id: int) -> Role:
    role = await role_repository.get_by_id(session, role_id)
    if role is None:
        raise not_found("角色不存在", ErrorCode.NOT_FOUND)
    return role


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
async def list_roles(
    session: AsyncSession, *, keyword: str | None = None, status: int | None = None
) -> list[RoleRead]:
    roles = await role_repository.list_roles(session, keyword=keyword, status=status)
    return [_to_read(role) for role in roles]


async def get_role(session: AsyncSession, *, role_id: int) -> RoleDetail:
    role = await _get_role(session, role_id)
    return await _detail(session, role)


async def get_role_permissions(session: AsyncSession, *, role_id: int) -> list[PermissionRead]:
    await _get_role(session, role_id)
    perms = await role_repository.permissions_for_role(session, role_id)
    return [_perm_read(p) for p in perms]


async def list_permissions(
    session: AsyncSession, *, module: str | None = None
) -> list[PermissionRead]:
    perms = await role_repository.list_permissions(session, module=module)
    return [_perm_read(p) for p in perms]


# --------------------------------------------------------------------------- #
# 写入
# --------------------------------------------------------------------------- #
async def create_role(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: RoleCreate,
    meta: dict[str, Any],
) -> RoleDetail:
    if payload.code == SUPER_ROLE:
        raise forbidden("超级管理员角色不可创建", ErrorCode.PERMISSION_DENIED)
    if await role_repository.get_by_code(session, payload.code) is not None:
        raise conflict("角色编码已存在", ErrorCode.DUPLICATE_KEY)
    if payload.permission_ids:
        perms = await role_repository.get_permissions_by_ids(session, payload.permission_ids)
        if len({p.id for p in perms}) != len(set(payload.permission_ids)):
            raise conflict("存在无效权限项", ErrorCode.INVALID_PARAMETER)
    all_permissions = await role_repository.list_permissions(session)
    id_by_code = {perm.code: perm.id for perm in all_permissions}
    baseline_ids = [
        id_by_code[code]
        for code in ROLE_PERMISSIONS.get("TEACHER", [])
        if code in id_by_code
    ]
    permission_ids = list(dict.fromkeys([*baseline_ids, *payload.permission_ids]))
    role = await role_repository.create_role(
        session,
        name=payload.name,
        code=payload.code,
        data_scope=payload.data_scope.value,
        description=payload.description,
        is_system=False,
        status=1,
    )
    if permission_ids:
        await role_repository.set_permissions(session, role.id, permission_ids)
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        role,
        detail={
            "code": role.code,
            "data_scope": role.data_scope,
            "permission_count": len(permission_ids),
        },
        meta=meta,
    )
    return await _detail(session, role)


async def update_role(
    session: AsyncSession,
    *,
    principal: Principal,
    role_id: int,
    payload: RoleUpdate,
    meta: dict[str, Any],
) -> RoleDetail:
    role = await _get_role(session, role_id)
    data = payload.model_dump(exclude_unset=True)
    if role.code == SUPER_ROLE:
        # 超级管理员数据范围固定为 ALL，不得降级。
        if "data_scope" in data and data["data_scope"] != DataScope.ALL:
            raise forbidden("超级管理员数据范围不可降级", ErrorCode.PERMISSION_DENIED)
        data.pop("data_scope", None)
    for key, value in data.items():
        if key == "data_scope" and value is not None:
            value = value.value if isinstance(value, DataScope) else value
        setattr(role, key, value)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        role,
        detail={"fields": sorted(data.keys())},
        meta=meta,
    )
    return await _detail(session, role)


async def delete_role(
    session: AsyncSession, *, principal: Principal, role_id: int, meta: dict[str, Any]
) -> None:
    role = await _get_role(session, role_id)
    if role.is_system:
        raise forbidden("系统内置角色不可删除", ErrorCode.PERMISSION_DENIED)
    used = await role_repository.role_user_count(session, role_id)
    if used > 0:
        raise BusinessError(
            ErrorCode.CONFLICT,
            "角色仍被用户使用，无法删除",
            409,
            data={"users": used},
        )
    await role_repository.soft_delete(session, role)
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        role,
        detail={"code": role.code},
        meta=meta,
    )


async def set_role_permissions(
    session: AsyncSession,
    *,
    principal: Principal,
    role_id: int,
    payload: RolePermissionsUpdate,
    meta: dict[str, Any],
) -> RoleDetail:
    role = await _get_role(session, role_id)
    if role.code == SUPER_ROLE:
        raise forbidden("超级管理员权限不可修改", ErrorCode.PERMISSION_DENIED)
    if payload.permission_ids:
        perms = await role_repository.get_permissions_by_ids(session, payload.permission_ids)
        if len({p.id for p in perms}) != len(set(payload.permission_ids)):
            raise conflict("存在无效权限项", ErrorCode.INVALID_PARAMETER)
    await role_repository.set_permissions(session, role.id, payload.permission_ids)
    await _audit(
        session,
        principal,
        OperationType.PERMISSION_CHANGE,
        role,
        detail={"permission_count": len(payload.permission_ids)},
        meta=meta,
    )
    return await _detail(session, role)
