"""临时诊断：列出院系级已覆盖/未覆盖栏目，以及每个栏目会落到的编号前缀桶。

不写库。用于定位「后缀已用尽」到底卡在哪个主题桶。
用法（backend 目录，需 DATABASE_URL / JWT_SECRET 环境变量）：
    python scripts/_diag_college_code_buckets.py
"""

from __future__ import annotations

import asyncio
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.services.archive_code_service import theme_code_for_category  # noqa: E402

COLLEGE_ID = 1


async def main() -> None:
    init_engine()
    async with get_session_factory()() as session:
        rows = (
            await session.scalars(
                select(ArchiveCategory)
                .where(ArchiveCategory.deleted_at.is_(None), ArchiveCategory.status == 1)
                .order_by(ArchiveCategory.code)
            )
        ).all()
        parents = {int(c.parent_id) for c in rows if c.parent_id}
        leaves = [c for c in rows if int(c.id) not in parents]
        have = {
            int(cid)
            for (cid,) in (
                await session.execute(
                    select(Archive.category_id).where(
                        Archive.department_id == COLLEGE_ID,
                        Archive.deleted_at.is_(None),
                        Archive.category_id.is_not(None),
                    )
                )
            ).all()
        }
        buckets: Counter[str] = Counter()
        tails: Counter[str] = Counter()
        print(f"叶栏目 {len(leaves)} 个，院系已覆盖 {len(have & {int(c.id) for c in leaves})} 个")
        for c in leaves:
            tail = await theme_code_for_category(session, int(c.id)) or "(空)"
            tails[tail] += 1
            if int(c.id) in have:
                continue
            buckets[tail] += 1
        print("\n全部叶栏目按主题桶（tail 相同 ⇒ 编号前缀相同）：")
        for tail, n in sorted(tails.items()):
            print(f"  {tail:<8} 共 {n:>2} 个（未覆盖 {buckets[tail]:>2}）")
        dep = await session.get(Department, COLLEGE_ID)
        print(f"\n学院：{dep.name if dep else '?'} (id={COLLEGE_ID})")


if __name__ == "__main__":
    asyncio.run(main())
