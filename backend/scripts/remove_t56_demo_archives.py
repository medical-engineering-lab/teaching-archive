"""清理「演示表」维护项（T26 集体备课记录 + T56 学生奖励记录）的悬空残留。

2026-11-18 用户裁决：教师维护档案里的「集体备课记录（演示表）」都去掉；
随后又确认「学生奖励记录（演示表）」也一并清掉（其 9 份归档件此前已被院系管理员
在界面手动软删，留下 9 条悬空 finalized 维护项）。

本脚本处理 T56 的悬空残留（T26 已由 remove_t26_demo_archives.py 处理完）：
  maintenance_item 147–155 (finalized, archive_id 854–862 已软删)
    → archive_revision (archive_id 854–862) 9 条
    → archive_form_instance (archive_id 854–862) 2 个
只删维护项 + 关联残留；归档件本身已软删，不再动。

默认 dry-run；--apply 需带 --dump-file。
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

TITLE = "学生奖励记录（演示表）"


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
        archive_ids = sorted({int(r[1]) for r in rows if r[1] is not None})
        if not item_ids:
            print("没有「学生奖励记录（演示表）」维护项，无需处理")
            return 0
        mi = "(" + ",".join(map(str, item_ids)) + ")"
        ai = "(" + ",".join(map(str, archive_ids)) + ")" if archive_ids else "(NULL)"
        print(f"维护项 {len(item_ids)} 条：{item_ids}")
        print(f"关联归档件（已软删）{len(archive_ids)} 份：{archive_ids}")

        steps: list[tuple[str, str]] = [
            ("① 修订记录 archive_revision", f"DELETE FROM archive_revision WHERE archive_id IN {ai}"),
            ("② 表单实例 archive_form_instance", f"DELETE FROM archive_form_instance WHERE archive_id IN {ai}"),
            ("③ 维护项 maintenance_item", f"DELETE FROM maintenance_item WHERE id IN {mi}"),
        ]

        if not apply:
            for label, sql in steps:
                n = await _count(session, sql.replace("DELETE FROM", "SELECT count(*) FROM", 1))
                print(f"  [dry-run] {label} → {n} 行")
            print("dry-run 结束（未写库）。--apply --dump-file <备份> 执行。")
            return 0

        for label, sql in steps:
            n = await _count(session, sql.replace("DELETE FROM", "SELECT count(*) FROM", 1))
            await session.execute(text(sql))
            print(f"  已执行 {label} → {n} 行")
        await session.commit()
        left = await _count(session, "SELECT count(*) FROM maintenance_item WHERE title = '学生奖励记录（演示表）'")
        print(f"完成。剩余维护项={left}")
        return 0 if left == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="清理 T56 学生奖励演示表悬空维护项")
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
