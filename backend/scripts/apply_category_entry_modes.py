"""把 81 个叶栏目的填报类型写进库，并回填存量档案的 `archive_mode`（2026-11-19）。

数据来源：`app/core/category_entry_modes.py`（用户给定清单，唯一事实来源）。本脚本只写三处：

1. `archive_category.entry_mode` / `needs_evidence`；
2. `UPLOAD` 类栏目的 `allowed_extensions = ['.doc', '.docx']`（其余栏目**不碰**，
   以免覆盖管理员手工收窄过的白名单）；
3. 各栏目下**存量档案**的 `archive_mode`：
   `UPLOAD → ATTACHMENT_ONLY`、`FORM/AUTO → FORM_AND_ATTACHMENT`。

**幂等**：重复执行结果一致；`--apply` 才落库，默认 dry-run 只打统计。
**不碰**：软删的档案与栏目、项目档案的 `archive_type`、任何文件。

用法：

    # 预览
    PYTHONPATH=/app python scripts/apply_category_entry_modes.py
    # 落库
    PYTHONPATH=/app python scripts/apply_category_entry_modes.py --apply
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select, update  # noqa: E402

from app.core.category_entry_modes import (  # noqa: E402
    CATEGORY_ENTRY_MODES,
    UPLOAD_EXTENSIONS,
    archive_mode_of,
    counts,
)
from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402


async def run(apply: bool) -> int:
    factory = get_session_factory()
    async with factory() as session:
        rows = list(
            (
                await session.scalars(
                    select(ArchiveCategory).where(
                        ArchiveCategory.deleted_at.is_(None),
                        ArchiveCategory.level == 2,
                    )
                )
            ).all()
        )
        live_codes = {c.code: c for c in rows}
        missing = sorted(set(CATEGORY_ENTRY_MODES) - set(live_codes))
        unlisted = sorted(set(live_codes) - set(CATEGORY_ENTRY_MODES))

        print(f"库里叶栏目 {len(live_codes)} 项；清单 {len(CATEGORY_ENTRY_MODES)} 项")
        if missing:
            print(f"✗ 清单里有、库里没有的编码：{missing}")
            return 2
        if unlisted:
            # 不致命：清单外栏目保持 'FORM' 默认，只是提示一下
            print(f"! 库里有、清单没列的编码（保持默认 FORM）：{unlisted}")

        stat = counts()
        print(
            f"清单口径：文件上传 {stat['UPLOAD']} / 表格 {stat['FORM']} / 自动计算 {stat['AUTO']}"
            f"（其中需佐证材料 {stat['evidence']} 项）"
        )

        changed_cat = 0
        changed_arch = 0
        for code, (mode, needs) in CATEGORY_ENTRY_MODES.items():
            category = live_codes[code]
            fields: dict[str, Any] = {}
            if str(category.entry_mode or "") != mode:
                fields["entry_mode"] = mode
            if bool(category.needs_evidence) != needs:
                fields["needs_evidence"] = needs
            if mode == "UPLOAD":
                current = [str(x).lower() for x in (category.allowed_extensions or [])]
                if current != UPLOAD_EXTENSIONS:
                    fields["allowed_extensions"] = list(UPLOAD_EXTENSIONS)
            if fields:
                changed_cat += 1
                if apply:
                    for key, value in fields.items():
                        setattr(category, key, value)

            target_mode = archive_mode_of(mode)
            ids = select(Archive.id).where(
                Archive.category_id == int(category.id),
                Archive.deleted_at.is_(None),
                func.coalesce(Archive.archive_mode, "") != target_mode,
            )
            pending = list((await session.scalars(ids)).all())
            changed_arch += len(pending)
            if apply and pending:
                await session.execute(
                    update(Archive)
                    .where(Archive.id.in_(pending))
                    .values(archive_mode=target_mode)
                )

        if apply:
            await session.commit()
            print(f"✓ 已落库：栏目改动 {changed_cat} 项，档案模式改动 {changed_arch} 份")
        else:
            print(f"（dry-run）待改：栏目 {changed_cat} 项、档案 {changed_arch} 份；加 --apply 落库")

        # 落库后复核：统计各模式档案数与各类型栏目数
        by_mode = await session.execute(
            select(Archive.archive_mode, func.count())
            .where(Archive.deleted_at.is_(None))
            .group_by(Archive.archive_mode)
            .order_by(Archive.archive_mode)
        )
        print("\n档案模式分布：", {m or "NULL": n for m, n in by_mode.all()})
        by_entry = await session.execute(
            select(ArchiveCategory.entry_mode, func.count())
            .where(ArchiveCategory.deleted_at.is_(None), ArchiveCategory.level == 2)
            .group_by(ArchiveCategory.entry_mode)
            .order_by(ArchiveCategory.entry_mode)
        )
        print("叶栏目类型分布：", dict(by_entry.all()))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="写入栏目填报类型并回填档案模式")
    parser.add_argument("--apply", action="store_true", help="真正落库（默认只看统计）")
    args = parser.parse_args()
    return asyncio.run(run(apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
