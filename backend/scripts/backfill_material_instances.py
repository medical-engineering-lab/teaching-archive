"""Phase 92 §F.F 收口：存量「有表无实例」的维护材料回填 —— 逐条开实例并回链。

背景（`docs/phase92-backlog-fix.md` §F.F）：
Phase 92 之前，部分维护材料（`maintenance_item.form_id` 非空）**没有对应的
`archive_form_instance`**（`item.form_instance_id IS NULL`）—— 这类材料点「修改」进不去
（无实例可开）。Phase 92 起**新写路径已修正**：`archive_entry_service.create_material` 在
`form_id is not None and item.form_instance_id is None` 时调
`form_service.open_manual_instance(...)` 并回填 `item.form_instance_id`（同事务）。
**本脚本只处理存量**，不改任何产品代码。

生产库实证（2026-10-08）：材料 `250`（10:11:48）已有实例 `195`，而其前 14 秒的
材料 `249`（10:11:34）没有实例 —— 说明「建材料带实例」的逻辑恰在这两条之间上线；
`249` 是上线前的残留。存量目标 = **9 条**（对照：已有实例 14 条；仅附件型 `form_id IS NULL`
29 条 —— 二者都不动）。

目标集合（只读筛选，写死）：
    `maintenance_item.form_id IS NOT NULL AND form_instance_id IS NULL`
    且其所属 `archive.deleted_at IS NULL`（已软删档案的材料一律跳过）。

动作（逐条）：
    调 `form_service.open_manual_instance(archive_id, form_id, year=item.year, term=item.term,
        college_id=item.college_id, department_id=item.department_id,
        created_by=<操作人>，member_user_id=item.user_id)`
    → 回填 `item.form_instance_id`（+ `item.form_version_id`）。

口径（写死）：
    - **一材料一实例**：每条材料各开一份新空白实例（`seq = 该 (档案, 表, 成员) 的 max+1`，
      **不复用**他人实例）；
    - **幂等**：`form_instance_id` 已非空的行不在目标集 → 复跑第二次目标数 = 0，不会重复开实例；
    - **逐行独立事务**：一行失败（如该表已停用）只回滚该行，不影响其它行；
    - **绝不硬删**：只新增实例 + 回链，不动任何既有行。

审计：每条写入 `operation_log`（`operation_type=backfill_material_instance`），可审计。

用法（`--dry-run` 先看清单，核对无误再 `--apply`；`--apply` 前必须先 `pg_dump` 备份）：

    # dry-run（默认，只打印不写库）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/backfill_material_instances.py
    # 备份后落库
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/backfill_material_instances.py --apply

收尾判据：`maintenance_item.form_id IS NOT NULL AND form_instance_id IS NULL`（且档案未删）= **0**。
退出码：`--apply` 时只要存在失败/跳过的行即返回 `1`，否则 `0`；dry-run 恒 `0`。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402
from app.services import form_service  # noqa: E402

ACTION_BACKFILL = "backfill"
ACTION_SKIP = "skip"

BACKFILL_OPERATION = "backfill_material_instance"
BACKFILL_USERNAME = "system:backfill"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "maintenance_item"


# --------------------------------------------------------------------------- 纯函数


def is_target(item: Any, *, archive_deleted: bool) -> bool:
    """该材料是否在回填目标集：有表 + 无实例 + 所属档案未删除。

    只读判定，供单元测试覆盖四种边界（目标 / 仅附件 / 已有实例 / 档案已删）。
    """
    if archive_deleted:
        return False
    if getattr(item, "archive_id", None) is None:
        return False
    if getattr(item, "form_id", None) is None:
        return False
    return getattr(item, "form_instance_id", None) is None


def decide(item: Any, *, archive_deleted: bool) -> tuple[str, str]:
    """纯函数：裁定该行的动作与原因。`action ∈ {backfill, skip}`。"""
    if archive_deleted:
        return ACTION_SKIP, "所属档案已删除（跳过）"
    if getattr(item, "archive_id", None) is None:
        return ACTION_SKIP, "材料未关联档案（跳过）"
    if getattr(item, "form_id", None) is None:
        return ACTION_SKIP, "仅附件材料（无表，跳过）"
    if getattr(item, "form_instance_id", None) is not None:
        return ACTION_SKIP, "已有实例（幂等跳过）"
    return ACTION_BACKFILL, "有表无实例 → 开实例并回填"


@dataclass
class Plan:
    item_id: int
    archive_id: int
    form_id: int
    member_user_id: int
    action: str
    reason: str


# --------------------------------------------------------------------------- IO


async def build_plans(session: Any) -> list[Plan]:
    """读全目标行并逐条裁定（只读，不写库）。

    过滤直接在 SQL 里做（有表 + 无实例 + 档案未删），返回的行**都应**是 `backfill`；
    `decide` 仍逐条过一遍做防御性兜底（如并发下档案刚被删）。
    """
    stmt = (
        select(MaintenanceItem, Archive.deleted_at)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            MaintenanceItem.archive_id.is_not(None),
            MaintenanceItem.form_id.is_not(None),
            MaintenanceItem.form_instance_id.is_(None),
            Archive.deleted_at.is_(None),
        )
        .order_by(MaintenanceItem.id)
    )
    rows = (await session.execute(stmt)).all()
    plans: list[Plan] = []
    for item, deleted_at in rows:
        action, reason = decide(item, archive_deleted=deleted_at is not None)
        plans.append(
            Plan(
                item_id=int(item.id),
                archive_id=int(item.archive_id),
                form_id=int(item.form_id),
                member_user_id=int(item.user_id),
                action=action,
                reason=reason,
            )
        )
    return plans


async def collect_stats(session: Any) -> dict[str, int]:
    """只读对照计数：已有实例 / 仅附件（无表）—— 供操作人核对，二者都不在目标集。"""
    with_instance = await session.scalar(
        select(func.count())
        .select_from(MaintenanceItem)
        .where(MaintenanceItem.form_instance_id.is_not(None))
    )
    attachment_only = await session.scalar(
        select(func.count())
        .select_from(MaintenanceItem)
        .where(MaintenanceItem.form_id.is_(None))
    )
    return {"with_instance": int(with_instance or 0), "attachment_only": int(attachment_only or 0)}


async def apply_plan(factory: Any, plan: Plan, *, created_by: int | None) -> tuple[bool, str]:
    """**单行独立事务**：一条失败/冲突只回滚自己，不影响其它行。"""
    async with factory() as session:
        item = await session.get(MaintenanceItem, plan.item_id)
        if item is None:
            return False, "行已不存在"
        if item.form_id is None:
            return False, "仅附件材料（无表，跳过）"
        if item.form_instance_id is not None:
            return False, "已有实例（幂等跳过）"
        if item.archive_id is None:
            return False, "材料未关联档案（跳过）"
        archive = await session.get(Archive, int(item.archive_id))
        if archive is None:
            return False, "所属档案缺失（跳过）"
        if archive.deleted_at is not None:
            return False, "所属档案已删除（跳过）"

        instance = await form_service.open_manual_instance(
            session,
            archive_id=int(item.archive_id),
            form_id=int(item.form_id),
            year=int(item.year),
            term=int(item.term),
            college_id=item.college_id,
            department_id=item.department_id,
            created_by=int(created_by if created_by is not None else item.user_id),
            member_user_id=int(item.user_id),
        )
        item.form_instance_id = int(instance.id)
        if instance.version_id:
            item.form_version_id = int(instance.version_id)

        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=BACKFILL_USERNAME,
            module=LOG_MODULE,
            operation_type=BACKFILL_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(item.id),
            target_name=f"material#{item.id} form#{item.form_id}",
            detail={
                "archive_id": int(item.archive_id),
                "form_id": int(item.form_id),
                "form_instance_id": int(instance.id),
                "form_version_id": int(instance.version_id) if instance.version_id else None,
                "member_user_id": int(item.user_id),
                "seq": int(instance.seq),
                "reason": plan.reason,
            },
        )
        await session.commit()
        return True, ACTION_BACKFILL


async def run(*, apply: bool, created_by: int | None = None, factory: Any = None) -> int:
    if apply:
        print("=" * 72)
        print("⚠️  --apply 会直接写生产库。执行前必须先 pg_dump 备份（本脚本不代跑）：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-backup-$(date +%Y%m%d%H%M%S).sql")
        print("=" * 72)

    factory = factory or get_session_factory()
    async with factory() as session:
        plans = await build_plans(session)
        try:
            stats: dict[str, int] | None = await collect_stats(session)
        except Exception:  # noqa: BLE001 - 对照计数失败不影响主流程
            stats = None
        if not apply:
            # 显式回滚：dry-run 绝不落库
            await session.rollback()

    print(f"目标（有表无实例 + 所属档案未删除）：{len(plans)} 条")
    if stats is not None:
        print(
            f"对照（不在目标集）：已有实例 {stats['with_instance']} 条；"
            f"仅附件（无表）{stats['attachment_only']} 条"
        )
    if not plans:
        print("无待回填行 → 已完成 §F.F 收口（目标集已归零）。")
        return 0

    written = 0
    failed = 0
    for plan in plans:
        print(
            f"  [backfill] item={plan.item_id} archive={plan.archive_id} "
            f"form={plan.form_id} member={plan.member_user_id}"
        )
        print(f"    原因: {plan.reason}")
        if plan.action == ACTION_SKIP:
            failed += 1
            continue
        if not apply:
            continue
        try:
            ok, note = await apply_plan(factory, plan, created_by=created_by)
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"    ✗ 写入失败（该行已回滚）：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            written += 1
            print("    已回填")
        else:
            failed += 1
            print(f"    跳过：{note}")

    print()
    if apply:
        print(f"已回填：{written} 条；失败/跳过：{failed} 条")
    else:
        print(f"dry-run 结束（未写库）。将回填：{len(plans)} 条。")
        print("核对清单无误后加 --apply 执行（先 pg_dump）。")
    return 1 if failed else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 92 §F.F：存量「有表无实例」维护材料回填（开实例并回链，幂等）"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）"
    )
    group.add_argument(
        "--apply", dest="apply", action="store_true", help="写库；执行前必须先 pg_dump 备份"
    )
    parser.set_defaults(apply=False)
    parser.add_argument(
        "--created-by",
        type=int,
        default=None,
        help="新实例的 created_by（默认取材料所属 user_id）",
    )
    args = parser.parse_args()
    return asyncio.run(run(apply=args.apply, created_by=args.created_by))


if __name__ == "__main__":
    raise SystemExit(main())
