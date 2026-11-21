"""把 `form_catalog_topic` 按「表所在栏目的顶层分类」回填（2026-11-19，幂等，默认 dry-run）。

背景：用户裁定「主题按照之前分类做就可以，不要每项单独设置」——
读路径已改成由栏目推导（`form_service.topics_of_forms`），
但 `form_catalog_topic` 还被 `maintenance_repository` 的 `topic_id` 筛选用着，
所以存量映射也得跟着对齐，否则「表显示的主题」和「按主题筛出来的表」会两套口径。

规则：一张表**只有一个主题** = 它所在栏目往上走到 `level=1` 的那个节点。
栏目没挂（`category_id IS NULL`）的表 → 清空映射。

用法：

    python scripts/backfill_form_topics.py            # 只看差异
    python scripts/backfill_form_topics.py --apply    # 落库
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.form import ArchiveForm, FormCatalogTopic  # noqa: E402


async def main() -> None:
    parser = argparse.ArgumentParser(description="按栏目顶层分类回填表格主题")
    parser.add_argument("--apply", action="store_true", help="真正落库（默认只打印）")
    args = parser.parse_args()

    factory = get_session_factory()
    async with factory() as session:
        categories = (
            await session.scalars(select(ArchiveCategory).where(ArchiveCategory.deleted_at.is_(None)))
        ).all()
        by_id = {c.id: c for c in categories}

        def top_of(category_id: int | None) -> ArchiveCategory | None:
            cursor = by_id.get(category_id) if category_id else None
            seen: set[int] = set()
            while cursor is not None and cursor.id not in seen:
                if cursor.level <= 1:
                    return cursor
                seen.add(cursor.id)
                cursor = by_id.get(cursor.parent_id) if cursor.parent_id else None
            return None

        forms = (await session.scalars(select(ArchiveForm).order_by(ArchiveForm.id))).all()
        current: dict[int, set[int]] = {}
        for row in (await session.scalars(select(FormCatalogTopic))).all():
            current.setdefault(row.form_id, set()).add(row.topic_id)

        changes: list[tuple[ArchiveForm, ArchiveCategory | None]] = []
        for form in forms:
            want = top_of(form.category_id)
            want_ids = {want.id} if want is not None else set()
            if current.get(form.id, set()) != want_ids:
                changes.append((form, want))

        print(f"{'待回填' if args.apply else '差异'} {len(changes)} 张表（共 {len(forms)} 张）：\n")
        for form, want in changes:
            got = sorted(current.get(form.id, set()))
            target = f"{want.code} {want.name}" if want else "（清空）"
            print(f"  id={form.id:<3d} {form.form_no:<6s} {form.name[:20]:20s} "
                  f"现={got or '无'} → 目标={target}")

        if not args.apply:
            print("\n（dry-run：加 --apply 才落库）")
            return

        for form, want in changes:
            await session.execute(
                delete(FormCatalogTopic).where(FormCatalogTopic.form_id == form.id)
            )
            if want is not None:
                session.add(FormCatalogTopic(form_id=form.id, topic_id=want.id))
        await session.commit()
        print(f"\n已回填 {len(changes)} 张表。")


asyncio.run(main())
