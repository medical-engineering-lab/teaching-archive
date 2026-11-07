"""生产权限同步：按 bootstrap 全集补齐 sys_permission 缺失码 + SUPER_ADMIN 全量绑定。"""

import asyncio
import sys

sys.path.insert(0, "/app")


async def main() -> None:
    from sqlalchemy import select

    from app.core.bootstrap_data import ALL_PERMISSION_CODES, PERMISSIONS
    from app.core.database import get_session_factory
    from app.models.user import Permission, Role, RolePermission

    factory = get_session_factory()
    async with factory() as session:
        perms = {
            row.code: row
            for row in (await session.scalars(select(Permission))).all()
        }
        created = 0
        for code in ALL_PERMISSION_CODES:
            if code in perms:
                continue
            spec = next(item for item in PERMISSIONS if item[0] == code)
            _, name, module, action, description = spec
            perm = Permission(name=name, code=code, module=module, action=action, description=description)
            session.add(perm)
            await session.flush()
            perms[code] = perm
            created += 1
        print("新建权限码:", created, [c for c in ALL_PERMISSION_CODES if c not in perms or perms[c].id is None][:5])

        super_admin = (
            await session.scalars(select(Role).where(Role.code == "SUPER_ADMIN"))
        ).first()
        existing = {
            row.permission_id
            for row in (
                await session.scalars(
                    select(RolePermission).where(RolePermission.role_id == super_admin.id)
                )
            ).all()
        }
        granted = 0
        for code in ALL_PERMISSION_CODES:
            pid = perms[code].id
            if pid in existing:
                continue
            session.add(RolePermission(role_id=super_admin.id, permission_id=pid))
            granted += 1
        await session.commit()
        print("SUPER_ADMIN 补绑定:", granted)
        print("最终：权限码", len(perms), "个；SUPER_ADMIN 绑定", len(existing) + granted)


asyncio.run(main())
