"""表格词条初始化（Phase 30，幂等，按需执行）。

**定位纠偏**：早期把词条当「表格库的复制」是错的。`archive_form` 只存表格本体（表号 / 表名 /
字段 / 版本 / 模板），`form_entry` 存维护口径（谁维护 / 怎么维护 / 周期 / 份数 / 父子关系）。
本脚本从**实际存在的 `archive_form` 行**生成词条，**不凑数**——实测 81 张表就建 81 条词条
（`1 … 84, 85-1, 85-2`；`scripts/seed_forms.py` 的 docstring 写的「85 张」是旧口径，以实测为准）。

规则：
- 有实际表 → 建词条；没有实际表 → 不建空词条；
- 子表（`18-1` / `85-2`）→ 独立词条，`parent_entry_id` 指向主表号同名词条（如 18-1→18）；
- `entry_code` 预填原表号，可人工改（唯一键）；
- `owner_level` **留空**：归属层级是业务责任，不在脚本里替业务拍板，
  初始化后在「表格词条」页由超管逐条 / 批量确认（方案 §7 E1）；
- `frequency_override` 留空 = 沿用原表 `archive_form.form_frequency`；
- `maintenance_mode` 给草案（文字/富文本类 → ATTACHMENT，其余 → ONLINE），两个开关按后端
  `_entry_mode_flags` 口径推导，**不写入自相矛盾的组合**。

不在生产 `init_db` 内执行（对齐 `scripts/seed_forms.py`）：

    python scripts/seed_form_entries.py
    python scripts/seed_form_entries.py --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.models.form import ArchiveForm  # noqa: E402
from app.models.maintenance import FormEntry  # noqa: E402

# ---------------------------------------------------------------------------
# 草案规则（方案 §6）：仅给初始值，超管复核覆盖
# ---------------------------------------------------------------------------

#: 文字 / 富文本类（DOC / RICH）只收附件，没有在线填报的结构意义
_ATTACHMENT_TYPES = {"doc", "rich"}
#: 其余默认走在线填报（重复表 / 学期表 / 矩阵 / 综合）
ONLINE_MODE = "ONLINE"
ATTACHMENT_MODE = "ATTACHMENT"


def mode_for_form_type(form_type: str | None) -> str:
    """表结构类型 → 维护方式草案（Phase 30 §6）。"""
    return ATTACHMENT_MODE if (form_type or "").lower() in _ATTACHMENT_TYPES else ONLINE_MODE


def flags_for_mode(mode: str) -> tuple[bool, bool]:
    """维护方式 →（allow_online_fill, allow_attachment），与 Service 口径一致。"""
    if mode == ATTACHMENT_MODE:
        return False, True
    return True, True


def parent_code_of(form_no: str) -> str | None:
    """子表号（`18-1`）→ 主表号（`18`）；主表返回 None。"""
    head, _, tail = form_no.partition("-")
    return head if tail else None


async def seed_form_entries(session: AsyncSession, *, dry_run: bool = False) -> dict[str, int]:
    """幂等建词条：已存在（按 form_id + entry_code）的跳过。返回统计。"""
    forms = list((await session.scalars(select(ArchiveForm).order_by(ArchiveForm.form_no))).all())
    existing = {
        (row.form_id, row.entry_code): row
        for row in (await session.scalars(select(FormEntry))).all()
    }
    by_code = {row.entry_code: row for row in existing.values()}

    created = 0
    skipped = 0

    # 按 form_no 顺序遍历：主表（18）一定先于子表（18-1），父子链在同一次运行内可解析
    for form in forms:
        code = form.form_no
        if (form.id, code) in existing:
            skipped += 1
            continue

        mode = mode_for_form_type(form.form_type)
        allow_online, allow_attachment = flags_for_mode(mode)
        parent_form_no = parent_code_of(code)
        parent_entry = by_code.get(parent_form_no) if parent_form_no else None

        entry = FormEntry(
            entry_code=code,
            form_id=form.id,
            # 子表挂主表词条；主表自身无父
            parent_entry_id=(parent_entry.id if parent_entry is not None else None),
            title=form.name,
            owner_level=None,  # 业务责任，等超管在页面上确认
            maintenance_mode=mode,
            frequency_override=None,  # 沿用原表周期
            allow_online_fill=allow_online,
            allow_attachment=allow_attachment,
            default_required=False,
            default_copies=1,
            active=True,
            source_note=f"Phase 30 初始化：表{form.form_no}《{form.name}》，owner_level 待确认",
        )
        session.add(entry)
        await session.flush()
        by_code[code] = entry  # 后续子表的父引用要在本次运行内可见
        existing[(form.id, code)] = entry
        created += 1

    if not dry_run:
        await session.commit()
    return {
        "forms_total": len(forms),
        "created": created,
        "skipped": skipped,
        "await_owner_confirm": created,  # 新建的词条 owner_level 均为空，需超管确认
    }


async def main(dry_run: bool) -> None:
    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        result = await seed_form_entries(session, dry_run=dry_run)
    if dry_run:
        print(f"[dry-run] 表单总数 {result['forms_total']}，将新建 {result['created']} 条词条，"
              f"跳过 {result['skipped']} 条")
        return
    print(
        f"表单总数 {result['forms_total']} → 新建词条 {result['created']} 条，"
        f"已存在跳过 {result['skipped']} 条；"
        f"其中 {result['await_owner_confirm']} 条新词条的 owner_level 待超管确认"
    )
    print("注意：owner_level 全部留空，需在「表格词条」页由超管逐条/批量确认后再做配置（方案 §7 E1）。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="表格词条初始化（Phase 30）")
    parser.add_argument("--dry-run", action="store_true", help="只统计不写库")
    args = parser.parse_args()
    asyncio.run(main(args.dry_run))
