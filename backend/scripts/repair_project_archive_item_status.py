"""修「已归档项目档案的材料状态漂移」—— **只读盘点 + 可安全回填**（Phase 109 §2.3）。

背景（Phase 109 §1.1）：项目档案的 `maintenance_item.status` 是 `archive.status` 的**镜像**，
靠 `archive_service._sync_project_items_status()` 维护。而「归档后修改」的三条终态路径
（`submit_amend` / `_review_amend` / `discard_amend_draft`）此前**漏调同步**，
导致链路：**正常归档（材料 = `archived`）→ 教师改内容并保存（材料被打回 `draft`）
→ 走完 amend 终态（档案回到 `archived`，无人把材料同步回去）→ 材料永久停在 `draft`**。

于是「档案已归档 + 材料仍是 draft/submitted/... 」这个**病态组合**被固化，
前端「我维护中的档案」收走该行、「已归档」漏掉该行（Phase 109 §1.2 前端判据也已修）。

分类（写死）：本脚本**只改状态列**，不删任何行。

| 分类 | 判据 | 动作 |
|---|---|---|
| `sync`（可安全回填） | 项目档案 `status='archived'` 且材料 `status` 仍是 `draft/pending/rejected/submitted/reviewing` | `--apply` 时置材料 `status='archived'` |
| （无其它分类） | 材料已 `archived` **或** `cancelled` | 不在目标集，天然跳过（幂等） |

写入口径（写死）：

- **默认 dry-run**；只有 `--apply` 才写库；dry-run 结束显式 `await session.rollback()`；
- 逐条打印 `archive_id / archive_no / item_id / 旧状态 → 新状态 / 原因`，供对清单签字；
- 写 `operation_log`（`operation_type = 'repair_project_item_status'`）留痕；
- **逐行独立事务**：一行失败只回滚该行，不回滚整批；
- **绝不硬删**：只改 `maintenance_item.status`，不改 `archive_id`、不删版本 / 附件 / 物理文件
  （脚本内无 `session.delete`、无 `DELETE` 语句）。

用法：

    # dry-run（默认，只读）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_project_archive_item_status.py
    # 备份后落库
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_project_archive_item_status.py --apply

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

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.enums import ArchiveStatus, ArchiveType  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

# 目标集：项目档案已归档，材料状态却仍停在「非 archived」的漂移值。
# 与 §2.3 写死的五值一一对应；`cancelled` 刻意不在内（作废材料永不回填）。
TARGET_ITEM_STATUSES = ("draft", "pending", "rejected", "submitted", "reviewing")
TARGET_ARCHIVE_TYPE = str(ArchiveType.PROJECT)
TARGET_ARCHIVE_STATUS = str(ArchiveStatus.ARCHIVED)
NEW_ITEM_STATUS = "archived"

SYNC_OPERATION = "repair_project_item_status"
SYNC_USERNAME = "system:repair-project-item-status"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "maintenance_item"

MANIFEST_DEFAULT_NAME = "repair_project_archive_item_status_manifest.json"


# --------------------------------------------------------------------------- 纯函数


def is_drift(current_status: str) -> bool:
    """纯函数：材料当前状态是否属于「已归档项目档案下的漂移值」。"""
    return str(current_status) in TARGET_ITEM_STATUSES


def plan_reason(current_status: str) -> str:
    """纯函数：给出该行被回填的原因（面向人工核对清单）。"""
    return (
        f"项目档案已归档，材料状态仍为 {current_status}（amend 终态漏同步，Phase 109 §1.1）"
        f" → 同步为 {NEW_ITEM_STATUS}"
    )


@dataclass
class Plan:
    item_id: int
    archive_id: int
    archive_no: str
    user_id: int
    old_status: str
    new_status: str
    reason: str


def manifest_rows(plans: list[Plan]) -> list[dict[str, Any]]:
    return [
        {
            "item_id": p.item_id,
            "archive_id": p.archive_id,
            "archive_no": p.archive_no,
            "user_id": p.user_id,
            "old_status": p.old_status,
            "new_status": p.new_status,
            "reason": p.reason,
        }
        for p in plans
    ]


def write_manifest(plans: list[Plan], path: str | Path) -> str:
    target = Path(path)
    payload = {
        "target_statuses": list(TARGET_ITEM_STATUSES),
        "new_status": NEW_ITEM_STATUS,
        "count": len(plans),
        "archives": sorted({p.archive_id for p in plans}),
        "rows": manifest_rows(plans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return str(target)


# --------------------------------------------------------------------------- IO


async def build_plans(session: Any) -> list[Plan]:  # noqa: ANN401
    """只读盘点：`archived` 项目档案下状态仍是漂移值的材料。

    与运行时 `_sync_project_items_status` 的查询保持同源（按 `archive_id` + 项目 + 已归档筛，
    `cancelled` 不在目标集内），确保脚本回填与产品语义**逐字一致**。
    """
    stmt = (
        select(MaintenanceItem, Archive.archive_no)
        .join(Archive, Archive.id == MaintenanceItem.archive_id)
        .where(
            Archive.archive_type == TARGET_ARCHIVE_TYPE,
            Archive.status == TARGET_ARCHIVE_STATUS,
            MaintenanceItem.status.in_(TARGET_ITEM_STATUSES),
        )
        .order_by(MaintenanceItem.id)
    )
    rows = (await session.execute(stmt)).all()

    plans: list[Plan] = []
    for item, archive_no in rows:
        old_status = str(item.status)
        if not is_drift(old_status):  # 防御：SQL 已筛，这里再兜一层
            continue
        plans.append(
            Plan(
                item_id=int(item.id),
                archive_id=int(item.archive_id),
                archive_no=str(archive_no or ""),
                user_id=int(item.user_id),
                old_status=old_status,
                new_status=NEW_ITEM_STATUS,
                reason=plan_reason(old_status),
            )
        )
    return plans


async def apply_plan(factory: Any, plan: Plan) -> tuple[bool, str]:  # noqa: ANN401
    """**单行独立事务**：只改 `maintenance_item.status`，写一条审计。"""
    async with factory() as session:
        item = await session.get(MaintenanceItem, plan.item_id)
        if item is None:
            return False, "行已不存在（跳过）"
        current = str(item.status)
        if not is_drift(current):
            return False, f"状态已非漂移值（{current}），幂等跳过"
        archive = await session.get(Archive, plan.archive_id)
        if archive is None:
            return False, "所属档案已不存在（跳过）"
        if (
            str(getattr(archive, "archive_type", "")) != TARGET_ARCHIVE_TYPE
            or str(getattr(archive.status, "value", archive.status)) != TARGET_ARCHIVE_STATUS
        ):
            return False, "所属档案已非「项目 + 已归档」，复查失败（跳过）"

        item.status = NEW_ITEM_STATUS
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=SYNC_USERNAME,
            module=LOG_MODULE,
            operation_type=SYNC_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(item.id),
            target_name=f"repair-project-item#{int(item.id)}",
            detail={
                "archive_id": int(plan.archive_id),
                "archive_no": plan.archive_no,
                "previous_status": current,
                "new_status": NEW_ITEM_STATUS,
                "reason": plan.reason,
            },
        )
        await session.commit()
        return True, "已同步为 archived（仅改状态列，保留行与档案）"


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

    archives = sorted({p.archive_id for p in plans})
    print(f"已归档项目档案下状态漂移的材料：{len(plans)} 条（涉及 {len(archives)} 个档案）")
    print(f"已导出清单：{write_manifest(plans, manifest or MANIFEST_DEFAULT_NAME)}（{len(plans)} 行）")
    if not plans:
        print("无待处理行 → 目标集已归零。")
        return 0

    synced = 0
    failed = 0
    for plan in plans:
        print(
            f"  [sync] archive={plan.archive_id} ({plan.archive_no}) "
            f"item={plan.item_id} user={plan.user_id} "
            f"{plan.old_status} → {plan.new_status}"
        )
        print(f"    原因: {plan.reason}")
        if not apply:
            synced += 1
            continue
        try:
            ok, note = await apply_plan(factory, plan)
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"    ✗ 写入失败（该行已回滚）：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            synced += 1
            print("    已同步为 archived")
        else:
            failed += 1
            print(f"    跳过：{note}")

    print()
    if apply:
        print(f"已同步：{synced} 条；失败：{failed} 条")
    else:
        print(f"dry-run 结束（未写库）。将同步：{synced} 条。")
        print("核对清单无误后加 --apply 执行（先 pg_dump）。")
    return 1 if failed else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 109 §2.3：盘点「已归档项目档案的材料状态漂移」并回填（默认 dry-run）"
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
