"""创建/同步演示账号（登录页快捷账号 + 演示管理员），组织与角色见 `demo_accounts.py`。

口令统一 `1234567890`（与 `frontend/src/views/LoginView.vue` 的 QUICK_PASSWORD 一致）。
幂等：已存在则重写口令 / 姓名 / 工号 / 学院 / 教研室 / 状态，并把角色收敛为矩阵中的那一个。

用法（在 backend 目录，需 DATABASE_URL / JWT_SECRET 可达）：
    python scripts/seed_quick_users.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.user import Role, User, UserRole  # noqa: E402
from scripts.demo_accounts import ACCOUNTS, COLLEGES, PASSWORD, ROOMS  # noqa: E402

DEMO_ROLES = {"SUPER_ADMIN", "COLLEGE_ADMIN", "DEPARTMENT_ADMIN", "TEACHER"}


async def ensure_department(
    session, *, code: str, name: str, dtype: str, parent_id: int | None = None
) -> Department:
    obj = await session.scalar(
        select(Department).where(Department.code == code, Department.deleted_at.is_(None))
    )
    if obj is None:
        obj = Department(
            type=dtype, name=name, code=code, parent_id=parent_id, status=1, sort_order=0
        )
        session.add(obj)
        await session.flush()
    else:
        obj.name = name
        obj.type = dtype
        obj.parent_id = parent_id
        obj.status = 1
    return obj


async def seed_accounts(session) -> dict[str, object]:
    """建/同步组织与账号（幂等）。可在 `seed_demo.py` 里复用同一个事务。"""
    # 1) 组织
    colleges: dict[str, Department] = {}
    for code, name in COLLEGES:
        colleges[code] = await ensure_department(session, code=code, name=name, dtype="COLLEGE")
    rooms: dict[str, Department] = {}
    for college_code, code, name in ROOMS:
        rooms[code] = await ensure_department(
            session,
            code=code,
            name=name,
            dtype="ROOM",
            parent_id=int(colleges[college_code].id),
        )
    await session.flush()

    # 2) 角色
    role_ids = {r.code: int(r.id) for r in (await session.scalars(select(Role))).all()}
    missing_roles = {a.role for a in ACCOUNTS} - set(role_ids)
    if missing_roles:
        raise RuntimeError(f"缺少角色定义：{sorted(missing_roles)}（请先跑 init_db.py）")

    admin = await session.scalar(select(User).where(User.username == "admin"))
    created_by = int(admin.id) if admin else None
    pwd_hash = hash_password(PASSWORD)

    created = updated = roles_fixed = restored = 0
    for account in ACCOUNTS:
        # 含已软删：演示账号被误删时直接恢复，而不是撞唯一键 / 建出第二个同名号
        user = await session.scalar(select(User).where(User.username == account.username))
        college_id = int(colleges[account.college].id) if account.college else None
        room_id = int(rooms[account.room].id) if account.room else None
        if user is None:
            user = User(
                username=account.username,
                password_hash=pwd_hash,
                employee_no=account.employee_no,
                real_name=account.real_name,
                gender="UNKNOWN",
                status=1,
                college_id=college_id,
                department_id=room_id,
                must_change_password=False,
            )
            session.add(user)
            await session.flush()
            created += 1
        else:
            if user.deleted_at is not None:
                user.deleted_at = None
                restored += 1
            user.password_hash = pwd_hash
            user.real_name = account.real_name
            user.employee_no = account.employee_no
            user.status = 1
            user.must_change_password = False
            user.college_id = college_id
            user.department_id = room_id
            updated += 1

        # 3) 角色收敛：只保留矩阵声明的那个演示角色
        target_role_id = role_ids[account.role]
        links = (await session.scalars(select(UserRole).where(UserRole.user_id == int(user.id)))).all()
        keep = None
        for link in links:
            if int(link.role_id) == target_role_id and keep is None:
                keep = link
                continue
            code = next((c for c, rid in role_ids.items() if rid == int(link.role_id)), None)
            if code in DEMO_ROLES:
                await session.delete(link)
                roles_fixed += 1
        if keep is None:
            session.add(
                UserRole(user_id=int(user.id), role_id=target_role_id, created_by=created_by)
            )
            roles_fixed += 1
    await session.flush()
    return {
        "created": created,
        "updated": updated,
        "restored": restored,
        "roles_fixed": roles_fixed,
        "password": PASSWORD,
    }


async def main() -> int:
    init_engine()
    factory = get_session_factory()
    stats: dict[str, object] = {}
    async with factory() as session:
        stats = await seed_accounts(session)
        await session.commit()

        # 4) 汇总：按角色 / 组织列出，便于核对
        rows = (
            await session.execute(
                select(User.username, User.real_name, Role.code, Department.name)
                .join(UserRole, UserRole.user_id == User.id)
                .join(Role, Role.id == UserRole.role_id)
                .outerjoin(Department, Department.id == User.department_id)
                .where(User.deleted_at.is_(None))
                .order_by(Role.code, Department.name, User.username)
            )
        ).all()
        stats["accounts"] = [
            {"username": r[0], "name": r[1], "role": r[2], "room": r[3]} for r in rows
        ]

    print(json.dumps(stats, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
