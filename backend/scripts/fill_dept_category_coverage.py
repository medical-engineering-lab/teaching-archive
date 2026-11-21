"""按「每教研室 × 全部叶子栏目」补齐台账档案（增量，不动已有数据）。

背景：`seed_full_coverage.py` 是**按学院**建台账（每个叶栏目在每个学院各 1 份）。
合并成单一学院后，162 份台账分属 4 个教研室，每室只覆盖 43 个栏目 ——
教研室主任进档案中心看不到「本室完整的 81 项」。

本脚本按「室 × 栏目」补齐缺口：某室在某叶栏目下已经有档案就跳过，没有才建。
**只增不改**：已有 162 份的 id / 编号 / 文件 / 负责人全部保留。

补齐后每室各 81 份台账，档案总量 235 → 397（+162）。

2026-11-18 追加（用户裁决「系部的档案也是 81 项和教研室一样」）：
**学院本身也是一个补齐目标** —— `department_id = 学院 id`（与院系级公共池同一判据），
负责人固定为该院 `COLLEGE_ADMIN`，同样补满 81 个叶栏目。这样「院系档案」筛选出来的
是与教研室同形的一套完整台账，而不是只有几份待认领件。`--no-college` 可退回旧行为。

用法（backend 目录）：
    python scripts/fill_dept_category_coverage.py --dry-run   # 只算缺口，不写库
    python scripts/fill_dept_category_coverage.py             # 实际补（含院系级）
    python scripts/fill_dept_category_coverage.py --no-college # 只补教研室
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.auth import Principal  # noqa: E402
from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.enums import ArchiveStatus, ArchiveType, DataScope  # noqa: E402
from app.models.user import Role, User, UserRole  # noqa: E402

NAME_PREFIX = "台账-"
# 与 seed_full_coverage 完全一致的文件类型轮转，保证同栏目新老档案文件类型相同
KIND_CYCLE = ("pdf", "txt", "png", "pdf", "docx", "txt", "pdf", "png", "xlsx", "txt")


def _kind_index(category_code: str) -> str:
    return KIND_CYCLE[sum(ord(ch) for ch in category_code) % len(KIND_CYCLE)]


async def _leaves(session) -> list[ArchiveCategory]:
    rows = (
        await session.scalars(
            select(ArchiveCategory)
            .where(ArchiveCategory.deleted_at.is_(None), ArchiveCategory.status == 1)
            .order_by(ArchiveCategory.code)
        )
    ).all()
    parents = {int(c.parent_id) for c in rows if c.parent_id}
    return [c for c in rows if int(c.id) not in parents]


async def _colleges(session) -> list[Department]:
    return list(
        (
            await session.scalars(
                select(Department).where(
                    Department.deleted_at.is_(None),
                    Department.status == 1,
                    Department.parent_id.is_(None),
                )
            )
        ).all()
    )


async def _rooms(session) -> list[Department]:
    return list(
        (
            await session.scalars(
                select(Department)
                .where(
                    Department.deleted_at.is_(None),
                    Department.status == 1,
                    Department.parent_id.is_not(None),
                )
                .order_by(Department.id)
            )
        ).all()
    )


async def _teachers_by_department(session) -> dict[int, list[User]]:
    rows = (
        await session.execute(
            select(User)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                Role.code == "TEACHER",
                User.deleted_at.is_(None),
                User.status == 1,
            )
            .order_by(User.id)
        )
    ).all()
    result: dict[int, list[User]] = {}
    for (user,) in rows:
        if user.department_id:
            result.setdefault(int(user.department_id), []).append(user)
    return result


async def _college_admins(session) -> dict[int, User]:
    """学院 id → 该院的 COLLEGE_ADMIN（院系级台账的负责人）。

    2026-11-18 用户裁决「系部的档案也是 81 项和教研室一样」：
    院系自己保存一套完整台账，负责人挂学院管理员（与既有 5 份待认领件同一个人）。
    """
    rows = (
        await session.execute(
            select(User)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                Role.code == "COLLEGE_ADMIN",
                User.deleted_at.is_(None),
                User.status == 1,
            )
            .order_by(User.id)
        )
    ).all()
    result: dict[int, User] = {}
    for (user,) in rows:
        if user.college_id:
            result.setdefault(int(user.college_id), user)
    return result


async def _operator(session) -> Principal:
    admin = (
        await session.scalars(
            select(User).where(User.username.in_(("GM", "admin")), User.deleted_at.is_(None))
        )
    ).first()
    return Principal(
        user_id=int(admin.id),
        username=admin.username,
        real_name=admin.real_name,
        college_id=None,
        department_id=None,
        roles=("SUPER_ADMIN",),
        permissions=frozenset({"archive:create", "archive:update", "archive:view"}),
        data_scope=DataScope.ALL,
        is_super=True,
    )


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--year", type=int, default=dt.date.today().year)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--college", default="", help="只补某个学院（默认全部）")
    parser.add_argument(
        "--no-college",
        action="store_true",
        help="跳过院系级台账（默认**包含**：每个学院也各持一套 81 项，2026-11-18 起）",
    )
    args = parser.parse_args()
    setup_logging()

    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        from app.schemas.archives import ArchiveCreate
        from app.services import archive_service
        from scripts.seed_demo import _BytesReader, sample_bytes

        leaves = await _leaves(session)
        colleges = await _colleges(session)
        rooms = await _rooms(session)
        teachers = await _teachers_by_department(session)
        operator = await _operator(session)
        if args.college:
            colleges = [c for c in colleges if args.college in c.name]
            keep = {int(c.id) for c in colleges}
            rooms = [r for r in rooms if int(r.parent_id or 0) in keep]
        # 「暂不设置档案」的教研室跳过（demo_accounts.ARCHIVE_EXCLUDED_ROOM_CODES，2026-11-18）
        from scripts.demo_accounts import ARCHIVE_EXCLUDED_ROOM_CODES

        rooms = [r for r in rooms if (r.code or "") not in ARCHIVE_EXCLUDED_ROOM_CODES]
        if not leaves or not rooms:
            raise SystemExit("缺少栏目或教研室，请先跑 seed_demo.py / seed_full_coverage.py")

        create_archive = archive_service.create_archive
        created = skipped = 0
        detail: list[tuple[str, int, int]] = []

        # 补齐目标统一成「标签 / 学院 id / 归属部门 id / 负责池」四元组：
        #   教研室 —— 归属 = 教研室 id，负责人平摊给本室教师（原逻辑）；
        #   院系    —— 归属 = **学院 id**（`archive.department_id === college_id`，
        #              与院系级公共池同一判据），负责人固定为学院管理员。
        targets: list[tuple[str, int, int, list[User]]] = []
        for room in rooms:
            room_college_id = int(room.parent_id or 0)
            if not room_college_id:
                continue
            pool = teachers.get(int(room.id)) or []
            if not pool:
                print(f"  ! {room.name} 无教师，跳过")
                continue
            targets.append((room.name, room_college_id, int(room.id), pool))

        if not args.no_college:
            admins = await _college_admins(session)
            for college in colleges:
                admin = admins.get(int(college.id))
                if admin is None:
                    print(f"  ! {college.name} 无学院管理员，跳过院系级台账")
                    continue
                targets.append((f"{college.name}（院系）", int(college.id), int(college.id), [admin]))

        if not targets:
            raise SystemExit("没有可补的目标（既无教研室也无学院管理员）")

        for label, college_id, dept_id, pool in targets:
            have = {
                int(cid)
                for (cid,) in (
                    await session.execute(
                        select(Archive.category_id).where(
                            Archive.department_id == dept_id,
                            Archive.deleted_at.is_(None),
                            Archive.category_id.is_not(None),
                        )
                    )
                ).all()
            }
            need = [c for c in leaves if int(c.id) not in have]
            detail.append((label, len(have & {int(c.id) for c in leaves}), len(need)))
            if args.dry_run:
                skipped += len(need)
                continue
            for index, category in enumerate(need):
                owner = pool[index % len(pool)]
                name = f"{NAME_PREFIX}{category.code} {category.name}"
                kind = _kind_index(category.code or str(category.id))
                row = await create_archive(
                    session,
                    principal=operator,
                    payload=ArchiveCreate(
                        name=name,
                        category_id=int(category.id),
                        college_id=college_id,
                        department_id=dept_id,
                        year=args.year,
                        responsible_user_id=int(owner.id),
                        archive_type=str(ArchiveType.PROJECT),
                        description=f"{args.year} 年度教学档案台账（演示）",
                        version_remark="演示台账样本",
                    ),
                    file=_BytesReader(f"{name}.{kind}", sample_bytes(kind)),
                    meta={"request_ip": None, "user_agent": "fill_dept_category_coverage"},
                )
                archive = await session.get(Archive, int(row.archive_id))
                if archive is not None:
                    archive.status = str(ArchiveStatus.ARCHIVED)
                    archive.archived_at = dt.datetime.now(tz=dt.UTC)
                    archive.lifecycle_status = "active"
                    # 院系级台账**不是**公共池：`create_archive` 对
                    # `department_id == college_id` 一律置 `unassigned`（那是「院系保存、
                    # 待下发教研室」的语义），会让教研室主任在本室列表里多出 81 条并可认领走。
                    # 院系自己那一套台账与教研室台账同形，必须 `assigned` 才能「彼此独立」。
                    if dept_id == college_id:
                        archive.assign_status = "assigned"
                created += 1
                if created % 20 == 0:
                    await session.commit()
                    print(f"  ... 已补 {created} 份")
            await session.commit()

        print("\n各目标补齐情况（已有栏目 / 本次新建）：")
        for name, have, need in detail:
            print(f"  {name:<12} 已有 {have:>2} 栏目，新建 {need:>2} 栏目")
        if args.dry_run:
            print(f"\n[dry-run] 待补 {skipped} 份，未写库")
        else:
            print(f"\n完成：新建 {created} 份台账")


if __name__ == "__main__":
    asyncio.run(main())
