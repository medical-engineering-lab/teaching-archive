"""修：分配负责人后，**材料归属**与**实例成员**还挂在旧负责人名下。

背景（Phase 226，2026-11-19）：教研室主任把档案分配给老师后，只改
`archive.responsible_user_id` 是不够的 —— 还有两处跟着「谁来做」走：

- `maintenance_item.user_id`（= 一份材料的归属）→ `can_edit_maintenance_material()`
  用它判「是不是我的材料」，不换就只读，老师点保存直接 400「当前状态不可编辑」；
- `archive_form_instance.member_user_id`（可空）→ `_assert_instance_visible(for_write=True)`
  的写权限判据，非空且不等于本人时会 403「只能修改分配给本人的在线表格」。

`reassign_responsible` 自本 Phase 起在同一事务里同步这两列；本脚本修**修复前**
就已分配掉的存量数据，可重复执行。

判据（只修「明确坏了」的，不碰协作人）：
    归属人**已经不在**该档案的 `archive_member` 里 → 认定是被换掉的旧负责人
    → 改成该档案的 OWNER（= 当前负责人）。

用法（backend 目录）：
    python scripts/repair_instance_member_after_assign.py --dry-run
    python scripts/repair_instance_member_after_assign.py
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

# 「归属人不是该档案成员」= 被换掉的旧负责人。两个表同一条判据。
_STALE_ITEM_SQL = text(
    """
    select 'material' as kind, mi.id as row_id, mi.archive_id,
           mi.user_id as old_user, a.responsible_user_id as new_user, a.name as archive_name
    from maintenance_item mi
    join archive a on a.id = mi.archive_id
    where a.deleted_at is null
      and mi.archive_id is not null
      and mi.user_id <> a.responsible_user_id
      and not exists (
        select 1 from archive_member m
        where m.archive_id = mi.archive_id and m.user_id = mi.user_id
      )
    union all
    select 'instance', fi.id, fi.archive_id,
           fi.member_user_id, a.responsible_user_id, a.name
    from archive_form_instance fi
    join archive a on a.id = fi.archive_id
    where a.deleted_at is null
      and fi.member_user_id is not null
      and fi.member_user_id <> a.responsible_user_id
      and not exists (
        select 1 from archive_member m
        where m.archive_id = fi.archive_id and m.user_id = fi.member_user_id
      )
    order by 2
    """
)

_UPDATES = {
    "material": "update maintenance_item set user_id = :new_user where id = :row_id",
    "instance": "update archive_form_instance set member_user_id = :new_user where id = :row_id",
}


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    setup_logging()
    init_engine()
    factory = get_session_factory()

    async with factory() as session:
        rows = (await session.execute(_STALE_ITEM_SQL)).all()
        print(f"待修：{len(rows)} 条")
        for row in rows[:20]:
            print(
                f"  [{row.kind}] id={row.row_id} archive={row.archive_id} "
                f"{row.old_user} → {row.new_user}  {str(row.archive_name)[:22]}"
            )
        if len(rows) > 20:
            print(f"  ...（其余 {len(rows) - 20} 条略）")
        if args.dry_run or not rows:
            print("[dry-run] 未写库" if args.dry_run else "无需修复")
            return
        for row in rows:
            await session.execute(
                text(_UPDATES[row.kind]),
                {"new_user": int(row.new_user), "row_id": int(row.row_id)},
            )
        await session.commit()
        print(f"已修复 {len(rows)} 条")


if __name__ == "__main__":
    asyncio.run(main())
