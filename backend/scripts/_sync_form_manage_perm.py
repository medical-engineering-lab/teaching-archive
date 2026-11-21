"""把 `form:manage`（表格配置）补齐到生产库：建权限码 + 绑定学院管理员。

背景（2026-11-18）：原「表格库」只读，改成「表格配置」后新增了 `form:manage`。
- 超级管理员不用管：`build_principal()` 对 SUPER_ADMIN 直接给 `ALL_PERMISSION_CODES`；
- 学院管理员要真的能编辑，必须写 `sys_role_permission`；
- 教研室管理员**故意不绑** —— 用户裁决只给院系（学院）与超管。

幂等：权限码已存在就复用，绑定已存在就跳过。可反复执行。

用法（WSL，backend 目录下）：
    /opt/tams/venv/bin/python scripts/_sync_form_manage_perm.py
"""

from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TARGET_PERMISSION = "form:manage"
TARGET_ROLES = ("COLLEGE_ADMIN",)


async def main() -> None:
    from sqlalchemy import select

    from app.core.bootstrap_data import PERMISSIONS
    from app.core.database import get_session_factory
    from app.models.user import Permission, Role, RolePermission

    spec = next((item for item in PERMISSIONS if item[0] == TARGET_PERMISSION), None)
    if spec is None:
        raise SystemExit(f"bootstrap 里没有 {TARGET_PERMISSION}，先改 bootstrap_data")

    factory = get_session_factory()
    async with factory() as session:
        perm = (
            await session.scalars(
                select(Permission).where(Permission.code == TARGET_PERMISSION)
            )
        ).first()
        if perm is None:
            _, name, module, action, description = spec
            perm = Permission(
                name=name, code=TARGET_PERMISSION, module=module, action=action,
                description=description,
            )
            session.add(perm)
            await session.flush()
            print(f"新建权限码: {TARGET_PERMISSION} (id={perm.id})")
        else:
            print(f"权限码已存在: {TARGET_PERMISSION} (id={perm.id})")

        for role_code in TARGET_ROLES:
            role = (
                await session.scalars(select(Role).where(Role.code == role_code))
            ).first()
            if role is None:
                print(f"角色不存在，跳过: {role_code}")
                continue
            exists = (
                await session.scalars(
                    select(RolePermission).where(
                        RolePermission.role_id == role.id,
                        RolePermission.permission_id == perm.id,
                    )
                )
            ).first()
            if exists is not None:
                print(f"已绑定，跳过: {role_code}")
                continue
            session.add(RolePermission(role_id=role.id, permission_id=perm.id))
            print(f"绑定成功: {role_code} ← {TARGET_PERMISSION}")

        await session.commit()

    # 回读确认
    async with factory() as session:
        rows = (
            await session.execute(
                select(Role.code, Permission.code)
                .join(RolePermission, RolePermission.role_id == Role.id)
                .join(Permission, Permission.id == RolePermission.permission_id)
                .where(Permission.code == TARGET_PERMISSION)
            )
        ).all()
        print("持有该权限码的角色:", [code for code, _ in rows] or "（无）")


asyncio.run(main())
