"""修「已归档维护档案下材料状态漂移」—— **放弃修改没有把材料同步回去**（Phase 153 B1）。

背景：维护档案在「归档后修改」里保存过内容 → 材料被打回 `draft`；随后**放弃本次修改**，
Phase 152 及之前只同步了**项目档案**（`_sync_project_items_status`），维护档案缺席 ——
于是档案是 `archived`、材料却停在 `draft`：该档案既留在「我维护中」，又从「已归档」漏掉。

服务层已修（`_sync_maintenance_items_after_amend_discard`）；本脚本修**存量数据**。

判据（写死）：

- 目标集 = `archive.archive_type = 'MAINTENANCE'` **且** `archive.status = 'archived'`
  **且** `maintenance_item.status NOT IN ('finalized', 'cancelled')`；
- 目标集里**有至少一条 `submit` revision** 的材料 → `finalize`（`status → 'finalized'`）；
- **没有** `submit` revision 的材料 → 只出 `report`，**不改**（从未提交过，改成 finalized 就是造假）；
- `cancelled` 粘性：查询层就排除，永不复活。

写入口径（写死）：

- **默认 dry-run**；只有 `--apply` 才写库；
- `--apply` 必须同时给 `--backup <路径>`（备份文件的落地路径），否则直接拒绝执行；
- 逐行独立事务：一行失败只回滚该行，不回滚整批；
- 每行写 `operation_log`（`amend_discard_status_repaired`，含 before/after 与 submit 版本数）；
- 不改档案、不删版本、不动物理文件。

用法：

    # dry-run（默认，只读 + 导出清单）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_amend_discard_status.py
    # 备份后落库
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_amend_discard_status.py --apply \\
      --backup /root/tams-pre-repair-20261018.dump

验收 SQL（必须为 0）：

    SELECT count(*) FROM archive a
    JOIN maintenance_item mi ON mi.archive_id = a.id
    WHERE a.archive_type = 'MAINTENANCE' AND a.status = 'archived'
      AND mi.status NOT IN ('finalized', 'cancelled');

退出码：dry-run 恒 `0`；`--apply` 存在失败行 → `1`；缺 `--backup` → `2`。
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
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

ACTION_FINALIZE = "finalize"
ACTION_REPORT = "report"

TARGET_ARCHIVE_TYPE = str(ArchiveType.MAINTENANCE)
TARGET_ARCHIVE_STATUS = str(ArchiveStatus.ARCHIVED)
FIXED_STATUS = "finalized"
SKIP_STATUS = "cancelled"
SUBMIT_CHANGE_TYPE = "submit"

REPAIR_OPERATION = "amend_discard_status_repaired"
REPAIR_USERNAME = "system:repair-amend-discard"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "maintenance_item"

MANIFEST_DEFAULT_NAME = "repair_amend_discard_status_manifest.json"


# --------------------------------------------------------------------------- 纯函数


def decide(submit_revision_count: int) -> tuple[str, str]:
    """纯函数：`(action, reason)`。有 submit 版本才允许改成 finalized。"""
    if submit_revision_count > 0:
        return (
            ACTION_FINALIZE,
            f"有 {submit_revision_count} 条 submit 版本 → 恢复 finalized",
        )
    return (
        ACTION_REPORT,
        "0 条 submit 版本（从未提交）→ 只报告，不改（改成 finalized 等于造假）",
    )


@dataclass
class Plan:
    item_id: int
    archive_id: int
    archive_no: str
    user_id: int
    form_id: int | None
    status: str
    submit_revision_count: int
    action: str
    reason: str


def manifest_rows(plans: list[Plan]) -> list[dict[str, Any]]:
    return [
        {
            "item_id": p.item_id,
            "archive_id": p.archive_id,
            "archive_no": p.archive_no,
            "user_id": p.user_id,
            "form_id": p.form_id,
            "status": p.status,
            "submit_revision_count": p.submit_revision_count,
            "action": p.action,
            "reason": p.reason,
        }
        for p in plans
    ]


def write_manifest(plans: list[Plan], path: str | Path) -> str:
    target = Path(path)
    payload = {
        "archive_type": TARGET_ARCHIVE_TYPE,
        "archive_status": TARGET_ARCHIVE_STATUS,
        "count": len(plans),
        "finalize": len([p for p in plans if p.action == ACTION_FINALIZE]),
        "report": len([p for p in plans if p.action == ACTION_REPORT]),
        "rows": manifest_rows(plans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return str(target)


# --------------------------------------------------------------------------- IO


async def build_plans(session: Any) -> list[Plan]:  # noqa: ANN401
    """只读盘点：已归档维护档案下**非 finalized / 非 cancelled** 的材料。"""
    stmt = (
        select(MaintenanceItem, Archive)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            Archive.archive_type == TARGET_ARCHIVE_TYPE,
            Archive.status == TARGET_ARCHIVE_STATUS,
            MaintenanceItem.status.not_in([FIXED_STATUS, SKIP_STATUS]),
        )
        .order_by(MaintenanceItem.id)
    )
    rows = list((await session.execute(stmt)).all())
    if not rows:
        return []

    item_ids = [int(item.id) for item, _archive in rows]
    submit_counts: dict[int, int] = {}
    count_rows = await session.execute(
        select(ArchiveRevision.maintenance_item_id, func.count())
        .where(
            ArchiveRevision.maintenance_item_id.in_(item_ids),
            ArchiveRevision.change_type == SUBMIT_CHANGE_TYPE,
        )
        .group_by(ArchiveRevision.maintenance_item_id)
    )
    for item_id, total in count_rows.all():
        if item_id is not None:
            submit_counts[int(item_id)] = int(total or 0)

    plans: list[Plan] = []
    for item, archive in rows:
        submit_count = submit_counts.get(int(item.id), 0)
        action, reason = decide(submit_count)
        plans.append(
            Plan(
                item_id=int(item.id),
                archive_id=int(archive.id),
                archive_no=str(getattr(archive, "archive_no", "") or ""),
                user_id=int(item.user_id),
                form_id=int(item.form_id) if item.form_id else None,
                status=str(item.status),
                submit_revision_count=submit_count,
                action=action,
                reason=reason,
            )
        )
    return plans


async def residual_count(session: Any) -> int:  # noqa: ANN401
    """验收 SQL 的等价计数（修完后必须为 0）。"""
    return int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .join(Archive, Archive.id == MaintenanceItem.archive_id)
            .where(
                Archive.archive_type == TARGET_ARCHIVE_TYPE,
                Archive.status == TARGET_ARCHIVE_STATUS,
                MaintenanceItem.status.not_in([FIXED_STATUS, SKIP_STATUS]),
            )
        )
        or 0
    )


async def apply_plan(
    factory: Any,  # noqa: ANN401
    plan: Plan,
    *,
    backup: str,
) -> tuple[bool, str]:
    """**单行独立事务**：复查后把该材料置 finalized 并写审计。"""
    if plan.action != ACTION_FINALIZE:
        return False, f"该行分类是 {plan.action}，不允许自动写入"
    async with factory() as session:
        item = await session.get(MaintenanceItem, plan.item_id)
        if item is None:
            return False, "行已不存在"
        if str(item.status) in (FIXED_STATUS, SKIP_STATUS):
            return False, f"状态已为 {item.status}（幂等跳过）"
        submit_count = int(
            await session.scalar(
                select(func.count())
                .select_from(ArchiveRevision)
                .where(
                    ArchiveRevision.maintenance_item_id == plan.item_id,
                    ArchiveRevision.change_type == SUBMIT_CHANGE_TYPE,
                )
            )
            or 0
        )
        if submit_count <= 0:
            return False, "复查未发现 submit 版本（跳过）"
        previous = str(item.status)
        item.status = FIXED_STATUS
        # `prev_status` 专供 amend 待删（Phase 98 §4.3），修数据不该留下它。
        item.prev_status = None
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=REPAIR_USERNAME,
            module=LOG_MODULE,
            operation_type=REPAIR_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(item.id),
            target_name=f"amend-discard-status#{int(item.id)}",
            detail={
                "archive_id": int(plan.archive_id),
                "archive_no": plan.archive_no,
                "previous_status": previous,
                "new_status": FIXED_STATUS,
                "submit_revision_count": submit_count,
                "backup": backup,
                "reason": plan.reason,
            },
        )
        await session.commit()
        return True, f"{previous} → {FIXED_STATUS}"


async def run(  # noqa: ANN401
    *,
    apply: bool,
    backup: str | None = None,
    factory: Any = None,
    manifest: str | None = None,
) -> int:
    if apply:
        print("=" * 72)
        print("⚠️  --apply 会直接写生产库。请确认已完成备份：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-pre-repair-$(date +%Y%m%d%H%M%S).dump")
        print(f"    本次登记的备份路径：{backup}")
        print("=" * 72)
    elif backup is None:
        print("（dry-run：只打印，不写库）")

    factory = factory or get_session_factory()
    async with factory() as session:
        plans = await build_plans(session)
        before = await residual_count(session)
        await session.rollback()  # dry-run 绝不落库
    print(f"漂移材料（archived 维护档案下非 finalized/cancelled）：{len(plans)} 条")
    print(f"验收 SQL 当前计数：{before}")
    print(
        f"已导出清单：{write_manifest(plans, manifest or MANIFEST_DEFAULT_NAME)}（{len(plans)} 行）"
    )
    if not plans:
        print("无待修复行 → 目标集已归零。")
        return 0

    fixed = 0
    reported = 0
    failed = 0
    for plan in plans:
        print(
            f"  [{plan.action}] item={plan.item_id} archive={plan.archive_id}"
            f"({plan.archive_no}) user={plan.user_id} form={plan.form_id}"
            f" status={plan.status} submit={plan.submit_revision_count}"
        )
        print(f"    原因: {plan.reason}")
        if plan.action == ACTION_REPORT:
            reported += 1
            continue
        if not apply:
            fixed += 1
            continue
        try:
            ok, note = await apply_plan(factory, plan, backup=backup or "")
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"    ✗ 写入失败（该行已回滚）：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            fixed += 1
            print(f"    ✓ {note}")
        else:
            failed += 1
            print(f"    跳过：{note}")

    print()
    if apply:
        print(f"已修复：{fixed} 条；只报告：{reported} 条；失败：{failed} 条")
        async with factory() as session:
            after = await residual_count(session)
            await session.rollback()
        print(f"验收 SQL 修复后计数：{after}（目标 0；非 0 说明还剩「从未提交」的材料）")
    else:
        print(f"dry-run 结束（未写库）。将修复：{fixed} 条；只报告：{reported} 条。")
        print("核对清单无误后加 --apply --backup <备份路径> 执行。")
    return 1 if failed else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 153 B1：修「已归档维护档案下材料状态漂移」（默认 dry-run）"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--apply", dest="apply", action="store_true", help="写库（必须先备份）")
    parser.set_defaults(apply=False)
    parser.add_argument(
        "--backup",
        default=None,
        help="--apply 时必填：本次备份文件的落地路径（写进 operation_log 便于追溯）",
    )
    parser.add_argument(
        "--manifest",
        default=MANIFEST_DEFAULT_NAME,
        help=f"清单导出路径（默认 {MANIFEST_DEFAULT_NAME}）",
    )
    args = parser.parse_args()
    if args.apply and not args.backup:
        print("✗ --apply 必须同时给 --backup <备份路径>（先 pg_dump）", file=sys.stderr)
        return 2
    return asyncio.run(run(apply=args.apply, backup=args.backup, manifest=args.manifest))


if __name__ == "__main__":
    raise SystemExit(main())
