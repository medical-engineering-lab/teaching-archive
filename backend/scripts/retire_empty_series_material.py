"""Phase 103 §4 数据修复：**空壳材料退场**（`item 291` → `cancelled`，作废留档，不硬删）。

背景（见 `docs/phase103-maintenance-material-dedup.md`）：

  - `archive 277`（`MAINTENANCE` / `archived` / `review_kind=ARCHIVE_AMEND`）下有两份材料：
    `item 259`（`term=1`，真实材料，当前 `v11` / 5 次提交）与 `item 291`（`term=0`，**空壳**）；
  - `item 291` 是「维护档案用 `(archive_id, year, term)` 当幂等键」的产物：
    打开详情时 `ensure` 拿默认 `term=0` 查不到既有的 `term=1` 材料 → 自动补建；
  - 代码闸门已在 Phase 103 收紧（`_find_maintenance_entry` 忽略 `term`；终态档案不自动补建；
    手动新建命中终态 series 直接 400），本脚本只把**已产生的空壳 291** 退场。

动作（**只改一个字段**）：`maintenance_item.status = "cancelled"`（作废留档）。

  - **不物理删除**（`MaintenanceItem` 没有 `deleted_at`，退场语义 = `status=cancelled`，
    与 `retire_orphan_materials.py` / 「撤销维护配置」同口径）；
  - **不碰** `archive 277` / 归档 PDF / 附件 / 版本 / `item 259`；
  - 写一条 `operation_log`（`operation_type=retire_empty_series_material`），可审计。

安全约束（本脚本刻意做得极窄）：

  - **默认 dry-run**，只打印裁定，绝不写库；
  - `--apply` **只允许 `--item-id 291`**（其它 id 直接退出码 2，拒绝执行）；
  - 执行前逐条校验：`id == 291`、`archive_id == 277`、`revision_count == 0`、
    `attachment_count == 0`、`title is None`、`entry_no is None`；
  - 任一校验不过 → 拒绝（exit 1），不写库；
  - `status == cancelled` → **幂等**（已退场），不重复执行。

`attachment_count` 刻意**不按 `deleted_at` 过滤**（连软删过的附件行也算非空）——
本脚本只处理「从未有过附件」的空壳，判定从严。

用法（`--apply` 前必须先 `pg_dump` 备份）：

    # dry-run（默认）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/retire_empty_series_material.py
    # 备份后落库（仅 item 291 允许）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/retire_empty_series_material.py --item-id 291 --apply

退出码：`0` 待修复 / 已修复；`1` 校验拒绝；`2` 参数不被允许（非 291 的 `--apply`）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import ArchiveRevision  # noqa: E402
from app.models.form import ArchiveFormAttachment  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

# --------------------------------------------------------------------------- 常量

TARGET_ITEM_ID = 291
EXPECT_ARCHIVE_ID = 277
RETIRED_STATUS = "cancelled"

# 只读对照项（**绝不修改**）：同档案下的真实材料，报告里打印其状态供操作人核对。
SIBLING_ITEM_ID = 259

ACTION_PENDING = "pending"
ACTION_ALREADY = "already"
ACTION_REFUSE = "refuse"

RETIRE_OPERATION = "retire_empty_series_material"
RETIRE_USERNAME = "system:retire-empty"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "maintenance_item"


# --------------------------------------------------------------------------- 纯函数


def is_empty_shell(
    item: Any,
    *,
    revision_count: int,
    attachment_count: int,
) -> bool:
    """是否「空壳材料」：无标题、无编号、无内容版本、无附件。"""
    return (
        getattr(item, "title", None) in (None, "")
        and getattr(item, "entry_no", None) in (None, "")
        and int(revision_count) == 0
        and int(attachment_count) == 0
    )


def evaluate(
    item: Any,
    *,
    revision_count: int,
    attachment_count: int,
    item_id: int = TARGET_ITEM_ID,
) -> tuple[str, list[str]]:
    """纯函数：裁定该材料的动作与原因。`action ∈ {pending, already, refuse}`。

    判定与写入分离，供单测覆盖 dry-run / apply 两态（脚本本体不做断言）。
    """
    if int(getattr(item, "id", 0) or 0) != int(item_id):
        return ACTION_REFUSE, [
            f"材料 id 必须是 {item_id}（实际 {getattr(item, 'id', None)}）"
        ]
    status = str(getattr(item, "status", ""))
    # 幂等：已退场 → 不再重复执行
    if status == RETIRED_STATUS:
        return ACTION_ALREADY, [f"已是 {RETIRED_STATUS}（幂等，不重复执行）"]
    if int(getattr(item, "archive_id", 0) or 0) != EXPECT_ARCHIVE_ID:
        return ACTION_REFUSE, [
            f"archive_id 必须是 {EXPECT_ARCHIVE_ID}"
            f"（实际 {getattr(item, 'archive_id', None)}）"
        ]
    if int(revision_count) != 0:
        return ACTION_REFUSE, [f"revision_count 必须是 0（实际 {revision_count}）：非空壳，拒绝退场"]
    if int(attachment_count) != 0:
        return ACTION_REFUSE, [
            f"attachment_count 必须是 0（实际 {attachment_count}）：非空壳，拒绝退场"
        ]
    if getattr(item, "title", None) not in (None, ""):
        return ACTION_REFUSE, [f"title 必须是 null（实际 {getattr(item, 'title', None)!r}）"]
    if getattr(item, "entry_no", None) not in (None, ""):
        return ACTION_REFUSE, [f"entry_no 必须是 null（实际 {getattr(item, 'entry_no', None)!r}）"]
    return ACTION_PENDING, [
        f"校验通过 → maintenance_item.status={RETIRED_STATUS}"
        "（不硬删；不动 archive / 附件 / 版本 / PDF / 其它材料）"
    ]


# --------------------------------------------------------------------------- IO


async def _count(session: AsyncSession, stmt: Any) -> int:
    return int(await session.scalar(stmt) or 0)


async def load_target(
    session: AsyncSession, item_id: int
) -> tuple[Any, int, int, Any | None]:
    """读目标材料 + 版本数 / 附件数 + 同档案真实材料（全部**只读**）。"""
    item = await session.get(MaintenanceItem, int(item_id))
    if item is None:
        return None, 0, 0, None
    revision_count = await _count(
        session,
        select(func.count())
        .select_from(ArchiveRevision)
        .where(ArchiveRevision.maintenance_item_id == int(item_id)),
    )
    # 刻意不过滤 deleted_at：连软删过的附件行也算「非空」，判定从严。
    attachment_count = await _count(
        session,
        select(func.count())
        .select_from(ArchiveFormAttachment)
        .where(ArchiveFormAttachment.maintenance_item_id == int(item_id)),
    )
    sibling = await session.get(MaintenanceItem, SIBLING_ITEM_ID)
    return item, revision_count, attachment_count, sibling


async def apply_repair(factory: Any, item_id: int) -> tuple[bool, str]:
    """**单事务**执行退场：校验 → 改 `status` → 写 `operation_log` → commit。"""
    async with factory() as session:
        item, revision_count, attachment_count, _sibling = await load_target(session, item_id)
        if item is None:
            return False, f"材料 #{item_id} 不存在"
        action, notes = evaluate(
            item,
            revision_count=revision_count,
            attachment_count=attachment_count,
            item_id=item_id,
        )
        if action != ACTION_PENDING:
            return False, "; ".join(notes)
        before = str(getattr(item, "status", ""))
        item.status = RETIRED_STATUS
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=RETIRE_USERNAME,
            module=LOG_MODULE,
            operation_type=RETIRE_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(item_id),
            target_name=f"empty-shell-material#{item_id}",
            detail={
                "action": RETIRE_OPERATION,
                "archive_id": getattr(item, "archive_id", None),
                "previous_status": before,
                "new_status": RETIRED_STATUS,
                "revision_count": revision_count,
                "attachment_count": attachment_count,
                "untouched": [
                    f"maintenance_item#{SIBLING_ITEM_ID}",
                    "archive",
                    "archive_revision",
                    "attachment",
                    "archive_form_pdf",
                ],
            },
        )
        await session.commit()
        return True, f"已退场（{RETIRED_STATUS}，作废留档）"


async def run(*, item_id: int, apply: bool, factory: Any = None) -> int:
    if apply and int(item_id) != TARGET_ITEM_ID:
        print("=" * 72)
        print(f"✗ --apply 只允许 --item-id {TARGET_ITEM_ID}（收到 {item_id}）→ 拒绝执行。")
        print("=" * 72)
        return 2

    if apply:
        print("=" * 72)
        print("⚠️  --apply 会直接写生产库。执行前必须先 pg_dump 备份（本脚本不代跑）：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-backup-$(date +%Y%m%d%H%M%S).sql")
        print("=" * 72)

    factory = factory or get_session_factory()
    async with factory() as session:
        item, revision_count, attachment_count, sibling = await load_target(session, item_id)
        if not apply:
            # 显式回滚：dry-run 绝不落库
            await session.rollback()

    if item is None:
        print(f"✗ 材料 #{item_id} 不存在 → 无可修复。")
        return 1

    print(
        f"目标材料：#{item_id} archive_id={getattr(item, 'archive_id', None)}"
        f" user_id={getattr(item, 'user_id', None)} term={getattr(item, 'term', None)}"
    )
    print(f"  status={getattr(item, 'status', None)}")
    print(f"  title={getattr(item, 'title', None)!r} entry_no={getattr(item, 'entry_no', None)!r}")
    print(f"  revision_count={revision_count} attachment_count={attachment_count}")
    if sibling is not None:
        print(
            f"  对照（只读，不改）：item {SIBLING_ITEM_ID} "
            f"status={getattr(sibling, 'status', None)}"
            f" term={getattr(sibling, 'term', None)}"
        )

    action, notes = evaluate(
        item,
        revision_count=revision_count,
        attachment_count=attachment_count,
        item_id=item_id,
    )
    print(f"  裁定：{action}")
    for note in notes:
        print(f"    - {note}")

    if action == ACTION_REFUSE:
        print("✗ 校验未通过 → **不写库**。")
        return 1
    if action == ACTION_ALREADY:
        print("✓ 已是目标状态 → 幂等返回，未执行任何写操作。")
        return 0

    if not apply:
        print("dry-run 结束（未写库）。核对无误后加 --item-id 291 --apply 执行（先 pg_dump）。")
        return 0

    ok, message = await apply_repair(factory, item_id)
    print(("✓ " if ok else "✗ ") + message)
    return 0 if ok else 1


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description=(
            "Phase 103 §4：空壳材料退场（item 291 → cancelled，作废留档，不硬删）；"
            "默认 dry-run，仅 --apply 且 --item-id 291 才写库"
        )
    )
    parser.add_argument(
        "--item-id",
        type=int,
        default=TARGET_ITEM_ID,
        help=f"目标材料 id（默认 {TARGET_ITEM_ID}；--apply 只允许该值）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正写库（默认 dry-run 只打印裁定）；执行前必须先 pg_dump 备份",
    )
    args = parser.parse_args()
    return asyncio.run(run(item_id=args.item_id, apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
