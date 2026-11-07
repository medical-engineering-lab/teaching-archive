"""修「已归档维护档案下仍有 draft 材料」—— **只读盘点 + 可安全作废**（Phase 98 §12.2）。

背景（Phase 98 D3）：Phase 98 §3 之前，`can_add_entry` 允许管理员绕过状态闸，
导致「档案已归档后仍新增 draft 材料」。这些材料既不在正常归档产物里，又占用
「档案内未作废材料数」，必须清出来。

分类（写死）：

| 分类 | 判据 | 动作 |
|---|---|---|
| `retire`（可安全作废） | 该材料 **0** 条 `archive_revision` **且** **0** 条附件 | `--apply` 时置 `status='cancelled'`（**软处置，不物理删**） |
| `manual`（人工清单） | 有 revision **抑或**有附件 | 只输出清单，**不**自动删 |

写入口径（写死）：

- **默认 dry-run**；只有 `--apply` 才写库；
- 置 `cancelled` **不写** `prev_status`（该列专供 amend 待删，Phase 98 §4.3）；
- 写审计 `post_archive_draft_retired`；
- **逐行独立事务**：一行失败只回滚该行，不回滚整批；
- **绝不硬删**：不改 `archive_id`、不删版本 / 附件 / 物理文件。

用法：

    # dry-run（默认）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_post_archive_draft_items.py
    # 备份后落库（只处理 reti 分类）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_post_archive_draft_items.py --apply

退出码：`--apply` 时只要存在失败行即返回 `1`，否则 `0`；dry-run 恒 `0`。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive, ArchiveRevision  # noqa: E402
from app.models.enums import ArchiveStatus, ArchiveType  # noqa: E402
from app.models.form import ArchiveFormAttachment  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

ACTION_RETIRE = "retire"
ACTION_MANUAL = "manual"

RETIRE_OPERATION = "post_archive_draft_retired"
RETIRE_USERNAME = "system:repair-post-archive-draft"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "maintenance_item"

TARGET_ITEM_STATUS = "draft"
RETIRED_STATUS = "cancelled"

MANIFEST_DEFAULT_NAME = "repair_post_archive_draft_items_manifest.json"


# --------------------------------------------------------------------------- 纯函数


def classify(revision_count: int, attachment_count: int) -> tuple[str, str]:
    """纯函数：`(action, reason)`。`0/0` → 可安全作废；否则人工清单。"""
    if revision_count == 0 and attachment_count == 0:
        return ACTION_RETIRE, "0 revision / 0 attachment → 可安全置 cancelled（软处置）"
    return (
        ACTION_MANUAL,
        f"{revision_count} revision / {attachment_count} attachment → 人工清单，不自动删",
    )


@dataclass
class Plan:
    item_id: int
    archive_id: int
    user_id: int
    form_id: int | None
    status: str
    revision_count: int
    attachment_count: int
    action: str
    reason: str


def manifest_rows(plans: list[Plan]) -> list[dict[str, Any]]:
    return [
        {
            "item_id": p.item_id,
            "archive_id": p.archive_id,
            "user_id": p.user_id,
            "form_id": p.form_id,
            "status": p.status,
            "revision_count": p.revision_count,
            "attachment_count": p.attachment_count,
            "action": p.action,
            "reason": p.reason,
        }
        for p in plans
    ]


def write_manifest(plans: list[Plan], path: str | Path) -> str:
    target = Path(path)
    payload = {
        "target_status": TARGET_ITEM_STATUS,
        "count": len(plans),
        "retire": len([p for p in plans if p.action == ACTION_RETIRE]),
        "manual": len([p for p in plans if p.action == ACTION_MANUAL]),
        "rows": manifest_rows(plans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return str(target)


# --------------------------------------------------------------------------- IO


async def build_plans(session: Any) -> list[Plan]:  # noqa: ANN401
    """只读盘点：`archived` 维护档案下的 `draft` 材料 + 其 revision / 附件计数。"""
    stmt = (
        select(MaintenanceItem)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            MaintenanceItem.status == TARGET_ITEM_STATUS,
            Archive.status == str(ArchiveStatus.ARCHIVED),
            Archive.archive_type == str(ArchiveType.MAINTENANCE),
        )
        .order_by(MaintenanceItem.id)
    )
    items = list((await session.execute(stmt)).scalars().all())
    if not items:
        return []
    item_ids = [int(i.id) for i in items]

    rev_counts: dict[int, int] = {}
    rows = await session.execute(
        select(ArchiveRevision.maintenance_item_id, func.count())
        .where(ArchiveRevision.maintenance_item_id.in_(item_ids))
        .group_by(ArchiveRevision.maintenance_item_id)
    )
    for item_id, total in rows.all():
        if item_id is not None:
            rev_counts[int(item_id)] = int(total or 0)

    att_counts: dict[int, int] = {}
    rows = await session.execute(
        select(ArchiveFormAttachment.maintenance_item_id, func.count())
        .where(ArchiveFormAttachment.maintenance_item_id.in_(item_ids))
        .group_by(ArchiveFormAttachment.maintenance_item_id)
    )
    for item_id, total in rows.all():
        if item_id is not None:
            att_counts[int(item_id)] = int(total or 0)

    plans: list[Plan] = []
    for item in items:
        rev = rev_counts.get(int(item.id), 0)
        att = att_counts.get(int(item.id), 0)
        action, reason = classify(rev, att)
        plans.append(
            Plan(
                item_id=int(item.id),
                archive_id=int(item.archive_id),
                user_id=int(item.user_id),
                form_id=int(item.form_id) if item.form_id else None,
                status=str(item.status),
                revision_count=rev,
                attachment_count=att,
                action=action,
                reason=reason,
            )
        )
    return plans


async def apply_plan(factory: Any, plan: Plan) -> tuple[bool, str]:  # noqa: ANN401
    """**单行独立事务**：只处理 `retire` 分类，只改 `status`。"""
    if plan.action != ACTION_RETIRE:
        return False, f"该行分类是 {plan.action}，不允许自动写入"
    async with factory() as session:
        item = await session.get(MaintenanceItem, plan.item_id)
        if item is None:
            return False, "行已不存在"
        if str(item.status) != TARGET_ITEM_STATUS:
            return False, "状态已非 draft（幂等跳过）"
        rev = int(
            await session.scalar(
                select(func.count())
                .select_from(ArchiveRevision)
                .where(ArchiveRevision.maintenance_item_id == plan.item_id)
            )
            or 0
        )
        att = int(
            await session.scalar(
                select(func.count())
                .select_from(ArchiveFormAttachment)
                .where(ArchiveFormAttachment.maintenance_item_id == plan.item_id)
            )
            or 0
        )
        if rev or att:
            return False, f"复查发现 {rev} revision / {att} attachment（跳过）"
        item.status = RETIRED_STATUS
        # Phase 98 §4.3：不写 prev_status（该列专供 amend 待删）
        item.prev_status = None
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=RETIRE_USERNAME,
            module=LOG_MODULE,
            operation_type=RETIRE_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(item.id),
            target_name=f"post-archive-draft#{int(item.id)}",
            detail={
                "archive_id": int(plan.archive_id),
                "previous_status": TARGET_ITEM_STATUS,
                "new_status": RETIRED_STATUS,
                "revision_count": 0,
                "attachment_count": 0,
                "reason": plan.reason,
            },
        )
        await session.commit()
        return True, "已置 cancelled（软处置，保留行与档案）"


async def run(*, apply: bool, factory: Any = None, manifest: str | None = None) -> int:  # noqa: ANN401
    if apply:
        print("=" * 72)
        print("⚠️  --apply 会直接写生产库。执行前必须先 pg_dump 备份（本脚本不代跑）：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-backup-$(date +%Y%m%d%H%M%S).sql")
        print("=" * 72)

    factory = factory or get_session_factory()
    async with factory() as session:
        plans = await build_plans(session)
        await session.rollback()  # dry-run 绝不落库

    print(f"已归档维护档案下的 draft 材料：{len(plans)} 条")
    print(f"已导出清单：{write_manifest(plans, manifest or MANIFEST_DEFAULT_NAME)}（{len(plans)} 行）")
    if not plans:
        print("无待处理行 → 目标集已归零。")
        return 0

    retire = 0
    manual = 0
    failed = 0
    for plan in plans:
        print(f"  [{plan.action}] item={plan.item_id} archive={plan.archive_id} "
              f"user={plan.user_id} rev={plan.revision_count} att={plan.attachment_count}")
        print(f"    原因: {plan.reason}")
        if plan.action == ACTION_MANUAL:
            manual += 1
            continue
        if not apply:
            retire += 1
            continue
        try:
            ok, note = await apply_plan(factory, plan)
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"    ✗ 写入失败（该行已回滚）：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            retire += 1
            print("    已置 cancelled")
        else:
            failed += 1
            print(f"    跳过：{note}")

    print()
    if apply:
        print(f"已作废：{retire} 条；人工清单：{manual} 条；失败：{failed} 条")
    else:
        print(f"dry-run 结束（未写库）。将作废：{retire} 条；人工清单：{manual} 条。")
        print("核对清单无误后加 --apply 执行（先 pg_dump）；人工清单请手工处理。")
    return 1 if failed else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 98 §12.2：盘点「已归档维护档案下的 draft 材料」并分类处理（默认 dry-run）"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--apply", dest="apply", action="store_true", help="写库；先 pg_dump 备份")
    parser.set_defaults(apply=False)
    parser.add_argument(
        "--manifest",
        default=MANIFEST_DEFAULT_NAME,
        help=f"清单导出路径（默认 {MANIFEST_DEFAULT_NAME}）",
    )
    args = parser.parse_args()
    return asyncio.run(run(apply=args.apply, manifest=args.manifest))


if __name__ == "__main__":
    raise SystemExit(main())
