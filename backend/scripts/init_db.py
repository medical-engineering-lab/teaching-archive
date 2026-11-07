"""数据库初始化脚本（幂等）。

执行内容：
1. 43 个原子权限
2. 4 个系统角色与角色权限映射
3. 25 项系统默认配置
4. 当前学年及前后各一个学年
5. 初始超级管理员（用户名与初始密码来自环境变量）

用法（在 backend 目录）：
    python scripts/init_db.py
重复执行不会产生重复数据；已存在的配置与管理员工号不会被覆盖。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.bootstrap_data import (  # noqa: E402
    PERMISSIONS,
    ROLE_PERMISSIONS,
    ROLES,
    SYSTEM_CONFIGS,
    build_academic_years,
    current_academic_year,
)
from app.core.config import get_settings  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.core.logging import get_logger, setup_logging  # noqa: E402
from app.models import (  # noqa: E402
    AcademicYear,
    Permission,
    Role,
    RolePermission,
    SystemConfig,
    User,
    UserRole,
)
from argon2 import PasswordHasher  # noqa: E402
from sqlalchemy import delete, select  # noqa: E402

logger = get_logger("init_db")
_hasher = PasswordHasher()


async def init_permissions(session) -> int:
    existing = {row.code for row in (await session.scalars(select(Permission))).all()}
    created = 0
    for code, name, module, action, description in PERMISSIONS:
        if code in existing:
            continue
        session.add(
            Permission(
                code=code,
                name=name,
                module=module,
                action=action,
                description=description,
                status=1,
            )
        )
        created += 1
    await session.flush()
    return created


async def init_roles(session) -> int:
    existing = {row.code: row for row in (await session.scalars(select(Role))).all()}
    created = 0
    for code, name, data_scope, description in ROLES:
        role = existing.get(code)
        if role is None:
            session.add(
                Role(
                    code=code,
                    name=name,
                    data_scope=str(data_scope),
                    description=description,
                    is_system=True,
                    status=1,
                )
            )
            created += 1
        elif code == "SUPER_ADMIN" and role.data_scope != "ALL":
            # 防止超管数据范围被降级
            role.data_scope = "ALL"
    await session.flush()
    return created


async def sync_role_permissions(session) -> int:
    permissions = {row.code: row.id for row in (await session.scalars(select(Permission))).all()}
    roles = {row.code: row for row in (await session.scalars(select(Role))).all()}
    changed = 0
    for role_code, codes in ROLE_PERMISSIONS.items():
        role = roles.get(role_code)
        if role is None:
            continue
        existing = {
            row.permission_id
            for row in (
                await session.scalars(
                    select(RolePermission).where(RolePermission.role_id == role.id)
                )
            ).all()
        }
        target = {permissions[code] for code in codes if code in permissions}
        for permission_id in target - existing:
            session.add(RolePermission(role_id=role.id, permission_id=permission_id))
            changed += 1
        stale = existing - target
        if stale:
            await session.execute(
                delete(RolePermission).where(
                    RolePermission.role_id == role.id,
                    RolePermission.permission_id.in_(stale),
                )
            )
            changed += len(stale)
    await session.flush()
    return changed


async def init_configs(session) -> int:
    existing = {row.config_key for row in (await session.scalars(select(SystemConfig))).all()}
    created = 0
    for seed in SYSTEM_CONFIGS:
        if seed.config_key in existing:
            continue
        session.add(
            SystemConfig(
                config_key=seed.config_key,
                config_value={"value": seed.value},
                value_type=str(seed.value_type),
                config_group=str(seed.group),
                description=seed.description,
                is_public=seed.is_public,
            )
        )
        created += 1
    await session.flush()
    return created


async def init_academic_years(session) -> int:
    settings = get_settings()
    base_year = settings.INITIAL_ACADEMIC_YEAR or current_academic_year()
    existing = {row.start_year for row in (await session.scalars(select(AcademicYear))).all()}
    has_current = any(
        row.is_current
        for row in (await session.scalars(select(AcademicYear))).all()
    )
    created = 0
    for seed in build_academic_years(base_year):
        if seed.start_year in existing:
            continue
        session.add(
            AcademicYear(
                label=seed.label,
                start_year=seed.start_year,
                end_year=seed.end_year,
                start_date=seed.start_date,
                end_date=seed.end_date,
                # 学期周期与截止是学年配置：初始化时写入默认值，之后可随校历调整
                term1_start_date=seed.term1_start_date,
                term1_end_date=seed.term1_end_date,
                term1_deadline=seed.term1_deadline,
                term2_start_date=seed.term2_start_date,
                term2_end_date=seed.term2_end_date,
                term2_deadline=seed.term2_deadline,
                current_term=seed.current_term,
                is_current=seed.is_current and not has_current,
                status=1,
            )
        )
        if seed.is_current and not has_current:
            has_current = True
        created += 1
    await session.flush()
    return created


async def init_admin(session) -> str:
    settings = get_settings()
    username = settings.INITIAL_ADMIN_USERNAME
    password = settings.INITIAL_ADMIN_PASSWORD
    if not username or not password:
        return "skipped"

    existing = (
        await session.scalars(select(User).where(User.username == username))
    ).first()
    if existing is not None:
        await _ensure_super_admin_role(session, existing.id)
        return "exists"

    admin = User(
        username=username,
        password_hash=_hasher.hash(password),
        employee_no=username,
        real_name="系统管理员",
        gender="UNKNOWN",
        status=1,
        must_change_password=True,
    )
    session.add(admin)
    await session.flush()
    await _ensure_super_admin_role(session, admin.id)
    return "created"


async def _ensure_super_admin_role(session, user_id: int) -> None:
    role = (await session.scalars(select(Role).where(Role.code == "SUPER_ADMIN"))).first()
    if role is None:
        return
    exists = (
        await session.scalars(
            select(UserRole).where(UserRole.user_id == user_id, UserRole.role_id == role.id)
        )
    ).first()
    if exists is None:
        session.add(UserRole(user_id=user_id, role_id=role.id, created_by=user_id))
        await session.flush()


async def main() -> int:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    factory = get_session_factory()
    async with factory() as session:
        stats = {
            "permissions_created": await init_permissions(session),
            "roles_created": await init_roles(session),
            "role_permissions_added": await sync_role_permissions(session),
            "configs_created": await init_configs(session),
            "academic_years_created": await init_academic_years(session),
            "initial_admin": await init_admin(session),
        }
        await session.commit()
    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
