"""清理 `e2e*` 自测账号及其产物（数据库级，幂等）。

自测会在库里留下临时教师、维护项、档案；产品层的「删除人员」有业务护栏
（名下还有草稿 / 未完成任务项时拒绝删除），所以收尾走这里直接清库。

用法（backend 目录）：
    /opt/tams/venv/bin/python scripts/purge_e2e.py [--dry-run]
"""

from __future__ import annotations

import asyncio
import os
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

PATTERN = "e2e%"


async def purge(dry_run: bool = False) -> dict[str, int]:
    engine = create_async_engine(os.environ["DATABASE_URL"])
    stats: dict[str, int] = {}
    async with engine.begin() as conn:
        ids = [
            int(row[0])
            for row in (
                await conn.execute(text("select id from sys_user where username like :p"), {"p": PATTERN})
            ).all()
        ]
        stats["users"] = len(ids)
        if not ids:
            await engine.dispose()
            return stats

        async def run(sql: str, params: dict) -> None:
            if dry_run:
                return
            try:
                async with conn.begin_nested():  # SAVEPOINT：单条失败不污染整个事务
                    await conn.execute(text(sql), params)
            except Exception as exc:  # noqa: BLE001 —— 表结构差异不该阻断清理
                print(f"  [skip] {sql.split(' where')[0]}: {type(exc).__name__}")

        archive_ids = [
            int(r[0])
            for r in (
                await conn.execute(
                    text(
                        "select id from archive where responsible_user_id = any(:ids) "
                        "or uploader_id = any(:ids)"
                    ),
                    {"ids": ids},
                )
            ).all()
        ]
        stats["archives"] = len(archive_ids)

        # 档案子表：多数有 ON DELETE CASCADE；delete 档案前先清掉没有级联的引用
        if archive_ids:
            await run("delete from maintenance_item where archive_id = any(:a)", {"a": archive_ids})
            await run("delete from archive where id = any(:a)", {"a": archive_ids})

        await run("delete from maintenance_item where user_id = any(:ids)", {"ids": ids})
        await run("delete from maintenance_assignment where user_id = any(:ids)", {"ids": ids})
        await run(
            "delete from archive_annual_task_item where responsible_user_id = any(:ids) "
            "or assigned_by = any(:ids) or reviewed_by = any(:ids)",
            {"ids": ids},
        )
        await run("delete from sys_notification where user_id = any(:ids)", {"ids": ids})
        await run("delete from user_scope where user_id = any(:ids)", {"ids": ids})
        await run("delete from sys_refresh_token where user_id = any(:ids)", {"ids": ids})
        await run("delete from sys_login_log where user_id = any(:ids)", {"ids": ids})
        await run("delete from sys_user_role where user_id = any(:ids)", {"ids": ids})
        await run("delete from sys_user where id = any(:ids)", {"ids": ids})
        await run(
            "delete from archive_annual_task where id not in "
            "(select distinct task_id from archive_annual_task_item)",
            {},
        )
    await engine.dispose()
    return stats


async def main() -> int:
    dry = "--dry-run" in sys.argv
    stats = await purge(dry_run=dry)
    print(("（dry-run）" if dry else "") + f"清理完成：{stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
