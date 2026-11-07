"""按「每院一套完整台账」补齐演示档案：两个学院 × 全部叶子栏目（81 项）。

背景：`seed_demo` 只给每位教师造了 5 份档案（覆盖 5 个栏目），学院管理员进「档案中心」
只看到十几条，看起来"85 表不全"。本脚本按**每个学院各一份完整台账**补齐：

- 覆盖 `archive_category` 的全部叶子栏目（9 大类下 81 个叶节点，表号 T01–T85 的对应项）；
- 每份档案的负责人按该院教师轮转，学院管理员登录即可看到本院完整一套；
- 文件类型按序轮转（pdf / txt / png 为主，少量 docx / xlsx 用于演示在线预览）；
- 状态直接置 `archived`（演示"历史台账已归档"），并写 `archived_at`；
- 幂等：同（名称, 学院, 学年）已存在则跳过；`--reset` 先清掉本脚本产出的档案。

用法（backend 目录）：
    python scripts/seed_full_coverage.py [--reset] [--year 2026]
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.auth import Principal  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.enums import ArchiveStatus, ArchiveType, DataScope  # noqa: E402
from app.models.user import Role, User, UserRole  # noqa: E402

NAME_PREFIX = "台账-"
# 文件类型轮转：少量 docx/xlsx 走 LibreOffice 转 PDF，其余用免转换类型控制耗时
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
                select(Department)
                .where(
                    Department.deleted_at.is_(None),
                    Department.status == 1,
                    Department.parent_id.is_(None),
                )
                .order_by(Department.id)
            )
        ).all()
    )


async def _teachers_by_college(session) -> dict[int, list[User]]:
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
        if user.college_id:
            result.setdefault(int(user.college_id), []).append(user)
    return result


async def _operator(session) -> Principal:
    admin = (
        await session.scalars(
            select(User).where(
                User.username.in_(("GM", "admin")), User.deleted_at.is_(None)
            )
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


async def purge(session, year: int) -> int:
    rows = (
        await session.scalars(
            select(Archive).where(
                Archive.deleted_at.is_(None),
                Archive.name.like(f"{NAME_PREFIX}%"),
                Archive.year == year,
            )
        )
    ).all()
    for row in rows:
        await session.delete(row)
    await session.flush()
    return len(rows)


async def seed(session, *, year: int, reset: bool = False) -> dict[str, object]:
    from app.schemas.archives import ArchiveCreate
    from app.services import archive_service
    from scripts.seed_demo import _BytesReader, sample_bytes

    settings = get_settings()
    stats: dict[str, object] = {}

    if reset:
        stats["purged"] = await purge(session, year)

    leaves = await _leaves(session)
    colleges = await _colleges(session)
    teachers = await _teachers_by_college(session)
    operator = await _operator(session)
    if not leaves or not colleges:
        raise SystemExit("缺少栏目或学院，请先跑 seed_demo.py")

    created = skipped = 0
    per_college: dict[str, int] = {}
    for college in colleges:
        pool = teachers.get(int(college.id)) or []
        if not pool:
            stats.setdefault("warnings", []).append(f"{college.name} 无教师，跳过")
            continue
        count = 0
        for index, category in enumerate(leaves):
            owner = pool[index % len(pool)]
            name = f"{NAME_PREFIX}{category.code} {category.name}"
            exists = await session.scalar(
                select(Archive.id).where(
                    Archive.name == name,
                    Archive.college_id == college.id,
                    Archive.year == year,
                    Archive.deleted_at.is_(None),
                )
            )
            if exists:
                skipped += 1
                continue
            kind = _kind_index(category.code or str(index))
            created_row = await archive_service.create_archive(
                session,
                principal=operator,
                payload=ArchiveCreate(
                    name=name,
                    category_id=int(category.id),
                    college_id=int(college.id),
                    department_id=int(owner.department_id),
                    year=year,
                    responsible_user_id=int(owner.id),
                    archive_type=str(ArchiveType.PROJECT),
                    description=f"{year} 年度教学档案台账（演示）",
                    version_remark="演示台账样本",
                ),
                file=_BytesReader(f"{name}.{kind}", sample_bytes(kind)),
                meta={"request_ip": None, "user_agent": "seed_full_coverage"},
            )
            row = await session.get(Archive, int(created_row.archive_id))
            if row is not None:
                row.status = str(ArchiveStatus.ARCHIVED)
                row.archived_at = dt.datetime.now(tz=dt.UTC)
                row.lifecycle_status = "active"
            created += 1
            count += 1
            if created % 20 == 0:
                await session.commit()
        per_college[college.name] = count
        await session.commit()

    stats.update(
        {
            "leaves": len(leaves),
            "colleges": len(colleges),
            "created": created,
            "skipped": skipped,
            "per_college": per_college,
            "storage": settings.STORAGE_ROOT,
        }
    )
    return stats


async def main() -> int:
    parser = argparse.ArgumentParser(description="每院一套完整栏目台账（81 项 × 2 院）")
    parser.add_argument("--year", type=int, default=int(dt.date.today().year))
    parser.add_argument("--reset", action="store_true", help="先删除本脚本产出的台账档案")
    args = parser.parse_args()

    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        stats = await seed(session, year=args.year, reset=args.reset)
    print(json.dumps(stats, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
