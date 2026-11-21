"""删除「院系级档案-…（待认领）」未分配池演示件（一次性数据手术）。

2026-11-18 用户裁决：系部也要有自己的完整 81 项台账，且**不要**那 5 份待认领草稿并存在内
（选择「新建 81 份，删掉 5 份」）。所以先清掉池演示件，再跑
`fill_dept_category_coverage.py` 给学院补满 81 项 —— 顺序不能反：
先补的话，这 5 个栏目会被判定为「已有档案」而跳过，学院就只剩 76 份台账 + 5 份草稿。

删除范围**严格按名字 + 归属**双重限定（`department_id = 学院 id` 且名称形如
`院系级档案-…（待认领）`），不会碰任何台账。

用法（backend 目录）：
    python scripts/remove_pool_demo_archives.py --dry-run
    python scripts/remove_pool_demo_archives.py --apply --dump-file /mnt/h/档案/backups/xxx.dump

FK 顺序照 `clear_archives.DELETE_STEPS`：版本（RESTRICT 钉着文件）→ 文件 → 成员 → 档案。
物理文件**不删**（`storage` 里最多留几个孤儿，18MB 量级，后续可用工具清理）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402

NAME_PATTERN = "院系级档案-%（待认领）"

#: 按 FK 安全顺序：先删引用方，最后删档案本身。
DELETE_STEPS: list[tuple[str, str]] = [
    ("archive_member_attachment", "DELETE FROM archive_member_attachment WHERE archive_id = ANY(:ids)"),
    ("archive_revision", "DELETE FROM archive_revision WHERE archive_id = ANY(:ids)"),
    ("archive_version", "DELETE FROM archive_version WHERE archive_id = ANY(:ids)"),
    ("archive_file", "DELETE FROM archive_file WHERE id = ANY(:file_ids)"),
    ("archive_form_instance", "DELETE FROM archive_form_instance WHERE archive_id = ANY(:ids)"),
    ("archive_member", "DELETE FROM archive_member WHERE archive_id = ANY(:ids)"),
    ("archive_view_grant", "DELETE FROM archive_view_grant WHERE archive_id = ANY(:ids)"),
    ("review_record", "DELETE FROM review_record WHERE archive_id = ANY(:ids)"),
    ("archive", "DELETE FROM archive WHERE id = ANY(:ids)"),
]


async def _targets(session) -> list[tuple[int, str]]:
    rows = (
        await session.execute(
            text(
                "SELECT a.id, a.name FROM archive a "
                "JOIN department d ON d.id = a.department_id "
                "WHERE a.deleted_at IS NULL AND d.type = 'COLLEGE' AND a.name LIKE :pat "
                "ORDER BY a.id"
            ),
            {"pat": NAME_PATTERN},
        )
    ).all()
    return [(int(r[0]), str(r[1])) for r in rows]


async def main() -> int:
    parser = argparse.ArgumentParser(description="删除院系级未分配池演示件")
    parser.add_argument("--apply", action="store_true", help="实际写库（默认 dry-run）")
    parser.add_argument("--dump-file", default="", help="--apply 必填：pg_dump 后悔药文件路径")
    args = parser.parse_args()
    setup_logging()

    if args.apply and not args.dump_file:
        raise SystemExit("--apply 必须同时给 --dump-file（先备份再动数据）")

    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        targets = await _targets(session)
        if not targets:
            print("没有匹配的待认领演示件，无需处理。")
            return 0

        ids = [tid for tid, _ in targets]
        print(f"命中 {len(ids)} 份院系级待认领件：")
        for tid, name in targets:
            print(f"  #{tid} {name}")

        file_ids = [
            int(fid)
            for (fid,) in (
                await session.execute(
                    text("SELECT file_id FROM archive_version WHERE archive_id = ANY(:ids)"),
                    {"ids": ids},
                )
            ).all()
        ]
        print(f"关联版本 {len(file_ids)} 个文件")

        if not args.apply:
            print("\n[dry-run] 未写库。加 --apply --dump-file <路径> 实际删除。")
            return 0

        for label, sql in DELETE_STEPS:
            params: dict[str, object] = {"ids": ids, "file_ids": file_ids}
            result = await session.execute(text(sql), params)
            print(f"  {label:<28} 删除 {result.rowcount}")
        await session.commit()

        left = (
            await session.execute(
                text("SELECT count(*) FROM archive WHERE id = ANY(:ids)"), {"ids": ids}
            )
        ).scalar_one()
        total = (
            await session.execute(
                text("SELECT count(*) FROM archive WHERE deleted_at IS NULL")
            )
        ).scalar_one()
        print(f"\n完成：目标档案剩余 {left} 条（应为 0）；全库未删档案 {total} 条")
        return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
