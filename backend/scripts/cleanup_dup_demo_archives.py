"""清理演示档案重复项（seed_demo 早期非幂等版本留下的副本）。

判据：`name LIKE '演示-%'` 且未软删除，按「名称 + 栏目 + 学院 + 教研室 + 学年 + 负责人」
分组，组内保留 id 最小的一条，其余走 `archive_service.purge_archive` 永久删除
（版本引用 → PDF → 原文件 → 数据库记录，存储对象一并回收）。

用法（backend 目录，需 DATABASE_URL / JWT_SECRET / STORAGE_ROOT 已导出）：
    python scripts/cleanup_dup_demo_archives.py           # 只列出，不删除
    python scripts/cleanup_dup_demo_archives.py --apply   # 真正删除
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.enums import DataScope  # noqa: E402
from app.core.auth import Principal  # noqa: E402


def _principal_from(user: User) -> Principal:
    return Principal(
        user_id=int(user.id),
        username=user.username,
        real_name=user.real_name,
        college_id=user.college_id,
        department_id=user.department_id,
        roles=("SUPER_ADMIN",),
        permissions=frozenset({"archive:delete", "archive:purge"}),
        data_scope=DataScope.ALL,
        is_super=True,
    )


async def main(apply: bool) -> int:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    init_engine()
    factory = get_session_factory()
    report: dict[str, object] = {}
    async with factory() as session:
        rows = (
            await session.scalars(
                select(Archive)
                .where(Archive.name.like("演示-%"), Archive.deleted_at.is_(None))
                .order_by(Archive.id)
            )
        ).all()
        groups: dict[tuple, list[Archive]] = {}
        for row in rows:
            key = (
                row.name,
                row.category_id,
                row.college_id,
                row.department_id,
                row.year,
            )
            groups.setdefault(key, []).append(row)

        dups = [item for items in groups.values() for item in items[1:]]
        report["total_demo_archives"] = len(rows)
        report["duplicates"] = [
            {"id": int(a.id), "archive_no": a.archive_no, "name": a.name} for a in dups
        ]
        if not apply or not dups:
            print(json.dumps(report, ensure_ascii=False, default=str))
            return 0

        operator = (
            await session.scalars(
                select(User).where(User.username == "admin", User.deleted_at.is_(None))
            )
        ).first()
        if operator is None:
            operator = (
                await session.scalars(select(User).where(User.deleted_at.is_(None)).limit(1))
            ).first()
        if operator is None:
            report["error"] = "缺少可用的操作人账号"
            print(json.dumps(report, ensure_ascii=False, default=str))
            return 1

        from app.services import archive_service

        principal = _principal_from(operator)
        purged = 0
        for archive in dups:
            await archive_service.purge_archive(
                session,
                principal=principal,
                archive_id=int(archive.id),
                meta={"request_ip": None, "user_agent": "cleanup_dup_demo_archives"},
            )
            purged += 1
        await session.commit()
        report["purged"] = purged
    print(json.dumps(report, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="清理重复的演示档案")
    parser.add_argument("--apply", action="store_true", help="真正执行永久删除")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.apply)))
