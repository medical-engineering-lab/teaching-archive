"""删除「集体备课记录（演示表）」维护项及其草稿档案（一次性手术，默认 dry-run）。

2026-11-18 用户裁决：把教师维护档案里的「集体备课记录（演示表）」全部去掉
（AskUserQuestion 确认范围 = 9 条：计算机应用 5 + 信息系统 4，对应的维护项 + 草稿档案一起删）。

外键链（实测）：
  maintenance_item (id 133–141, finalized, archive_id=840–848)
    → archive_form_instance (archive_id 60–68)     ← 无 data/pdf/attachment
    → archive_revision (maintenance_item_id 126–134)
    → archive (id 840–848, draft)
删除顺序：断环（archive.maintenance_item_id=NULL）→ revision → instance → maintenance_item → archive。

安全约定：默认 dry-run；--apply 需带 --dump-file 且文件存在非空；只删这 9 条，不扩大。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402

TITLE = "集体备课记录（演示表）"


async def _count(session, sql: str) -> int:
    return int(await session.scalar(text(sql)) or 0)


async def run(*, apply: bool) -> int:
    factory = get_session_factory()
    async with factory() as session:
        rows = (
            await session.execute(
                text("SELECT id, archive_id FROM maintenance_item WHERE title = :t ORDER BY id"),
                {"t": TITLE},
            )
        ).all()
        item_ids = [int(r[0]) for r in rows]
        archive_ids = [int(r[1]) for r in rows if r[1] is not None]
        if not item_ids:
            print("没有「集体备课记录（演示表）」维护项，无需处理")
            return 0
        mi = "(" + ",".join(map(str, item_ids)) + ")"
        ai = "(" + ",".join(map(str, archive_ids)) + ")" if archive_ids else "(NULL)"
        print(f"维护项 {len(item_ids)} 条：{item_ids}")
        print(f"关联档案 {len(archive_ids)} 份：{archive_ids}")

        steps: list[tuple[str, str]] = [
            ("① 断环 archive.maintenance_item_id", f"UPDATE archive SET maintenance_item_id = NULL WHERE maintenance_item_id IN {mi}"),
            ("② 修订记录 archive_revision", f"DELETE FROM archive_revision WHERE maintenance_item_id IN {mi}"),
            ("③ 表单实例 archive_form_instance", f"DELETE FROM archive_form_instance WHERE archive_id IN {ai}"),
            ("④ 维护项 maintenance_item", f"DELETE FROM maintenance_item WHERE id IN {mi}"),
            ("⑤ 档案 archive", f"DELETE FROM archive WHERE id IN {ai}"),
        ]

        if not apply:
            for label, sql in steps:
                if sql.startswith("UPDATE"):
                    where = sql.split("WHERE", 1)[1]
                    table = sql.split()[1]
                    n = await _count(session, f"SELECT count(*) FROM {table} WHERE {where}")
                else:
                    n = await _count(session, sql.replace("DELETE FROM", "SELECT count(*) FROM", 1))
                print(f"  [dry-run] {label} → {n} 行")
            print("dry-run 结束（未写库）。--apply --dump-file <备份> 执行。")
            return 0

        for label, sql in steps:
            if sql.startswith("UPDATE"):
                where = sql.split("WHERE", 1)[1]
                table = sql.split()[1]
                n = await _count(session, f"SELECT count(*) FROM {table} WHERE {where}")
                await session.execute(text(sql))
            else:
                n = await _count(session, sql.replace("DELETE FROM", "SELECT count(*) FROM", 1))
                await session.execute(text(sql))
            print(f"  已执行 {label} → {n} 行")
        await session.commit()
        left = await _count(
            session, "SELECT count(*) FROM maintenance_item WHERE title = :t"
        )
        left_a = await _count(session, f"SELECT count(*) FROM archive WHERE id IN {ai}")
        print(f"完成。剩余维护项={left}，剩余档案={left_a}")
        return 0 if (left == 0 and left_a == 0) else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="删除「集体备课记录（演示表）」维护项+草稿档案")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--dump-file", default="")
    args = parser.parse_args()
    if args.apply and not (
        args.dump_file
        and Path(args.dump_file).exists()
        and Path(args.dump_file).stat().st_size > 0
    ):
        print("--apply 必须带 --dump-file 且备份文件存在非空")
        return 2
    setup_logging()
    return asyncio.run(run(apply=args.apply))


if __name__ == "__main__":
    sys.exit(main())
