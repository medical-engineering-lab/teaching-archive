"""孤儿材料退场 —— `archive_id IS NULL` 的材料置 `cancelled`（作废留档，不硬删）。

沿革：
    - **Phase 92 §I.9**（初版）：目标集 = `archive_id IS NULL AND status='draft'`，
      `finalized` 孤儿**留人工判断**；
    - **Phase 97 §5.2**（本版，取代 Phase 92 口径）：按用户口径「**导出清单后全部置
      `cancelled`**」—— 目标集扩为 `archive_id IS NULL AND status IN ('draft','finalized')`，
      并在退场前**导出清单（manifest）**供人工签字。`finalized` 孤儿**同样退场、绝不硬删**。

背景：孤儿无档案，回填实例无意义（生成后无处挂靠）；它们不属任何档案、也不在任何
「我维护的」列表里可达 → 退场（作废留档）。

`MaintenanceItem` **没有 `deleted_at`**；退场语义 = `status='cancelled'`（作废留档），
与既有「撤销维护配置」（`maintenance_chain_service`）同口径。故本项**零迁移**。

目标集合（只读筛选，写死）：
    `maintenance_item.archive_id IS NULL AND status IN ('draft','finalized')`

动作（逐条）：`item.status = "cancelled"`（**不硬删**，**不碰** `form_instance_id`）。

口径（写死）：
    - **导出清单**：退场前把目标行写成 JSON manifest（默认
      `retire_orphan_materials_manifest.json`，`--manifest` 可改路径），dry-run 也导出；
    - **幂等**：`status` 非目标状态的行不在目标集 → 复跑第二次目标数 = 0，不会重复退场；
    - **逐行独立事务**：一行失败只回滚该行，不影响其它行；
    - **绝不硬删**：只改 `status`，不动任何既有归属 / 实例字段。

审计：每条写入 `operation_log`（`operation_type=retire_orphan_material`），可审计。

用法（`--dry-run` 先看清单，核对无误再 `--apply`；`--apply` 前必须先 `pg_dump` 备份）：

    # dry-run（默认，只打印不写库）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/retire_orphan_materials.py
    # 备份后落库
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/retire_orphan_materials.py --apply

收尾判据：`maintenance_item.archive_id IS NULL AND status IN ('draft','finalized')` = **0**
（Phase 92 的 `status='draft'` = 0 是它的子集，同时满足）。
退出码：`--apply` 时只要存在失败/跳过的行即返回 `1`，否则 `0`；dry-run 恒 `0`。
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
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

ACTION_RETIRE = "retire"
ACTION_SKIP = "skip"

RETIRE_OPERATION = "retire_orphan_material"
RETIRE_USERNAME = "system:retire-orphan"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "maintenance_item"

# Phase 97 §5.2：目标集纳入 `finalized`（Phase 92 只处理 `draft`）。
TARGET_STATUSES: tuple[str, ...] = ("draft", "finalized")
# 主口径（收尾判据 / 既有测试引用的常量），仍是 `draft`。
TARGET_STATUS = "draft"
RETIRED_STATUS = "cancelled"

MANIFEST_DEFAULT_NAME = "retire_orphan_materials_manifest.json"


# --------------------------------------------------------------------------- 纯函数


def is_target(item: Any) -> bool:  # noqa: ANN401
    """该材料是否在退场目标集：**无档案**（孤儿）+ 状态在 `TARGET_STATUSES` 内。

    只读判定，供单元测试覆盖边界（draft 孤儿 / 已作废孤儿 / 有档案 / finalized 孤儿）。
    """
    if getattr(item, "archive_id", None) is not None:
        return False
    return getattr(item, "status", None) in TARGET_STATUSES


def decide(item: Any) -> tuple[str, str]:  # noqa: ANN401
    """纯函数：裁定该行的动作与原因。`action ∈ {retire, skip}`。"""
    if getattr(item, "archive_id", None) is not None:
        return ACTION_SKIP, "已关联档案（非孤儿，跳过）"
    status = getattr(item, "status", None)
    if status in TARGET_STATUSES:
        return ACTION_RETIRE, f"无档案孤儿 + {status} → 置 cancelled（作废留档）"
    return ACTION_SKIP, f"状态为 {status}（非目标状态，跳过）"


def manifest_rows(plans: list[Plan]) -> list[dict[str, Any]]:
    """把计划转成 manifest 行（纯函数，便于直测）。"""
    return [
        {
            "item_id": plan.item_id,
            "user_id": plan.user_id,
            "status": plan.status,
            "action": plan.action,
            "reason": plan.reason,
        }
        for plan in plans
    ]


def write_manifest(plans: list[Plan], path: str | Path) -> str:
    """**导出清单**（Phase 97 §5.2 第 1 条）：把目标行写成 JSON 供人工签字。

    写完返回实际路径的字符串。**只写一个文件**，不碰数据库。
    """
    target = Path(path)
    payload = {
        "target_statuses": list(TARGET_STATUSES),
        "count": len(plans),
        "rows": manifest_rows(plans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return str(target)


@dataclass
class Plan:
    item_id: int
    user_id: int
    status: str
    action: str
    reason: str


# --------------------------------------------------------------------------- IO


async def build_plans(session: Any) -> list[Plan]:  # noqa: ANN401
    """读全目标行并逐条裁定（只读，不写库）。

    过滤直接在 SQL 里做（无档案 + 目标状态），返回的行**都应**是 `retire`；
    `decide` 仍逐条过一遍做防御性兜底。
    """
    stmt = (
        select(MaintenanceItem)
        .where(
            MaintenanceItem.archive_id.is_(None),
            MaintenanceItem.status.in_(list(TARGET_STATUSES)),
        )
        .order_by(MaintenanceItem.id)
    )
    rows = (await session.execute(stmt)).scalars().all()
    plans: list[Plan] = []
    for item in rows:
        action, reason = decide(item)
        plans.append(
            Plan(
                item_id=int(item.id),
                user_id=int(item.user_id),
                status=str(item.status),
                action=action,
                reason=reason,
            )
        )
    return plans


async def collect_stats(session: Any) -> dict[str, int]:  # noqa: ANN401
    """只读对照计数：`archive_id IS NULL` 的材料按状态分桶 —— 供操作人核对。"""
    stmt = (
        select(MaintenanceItem.status, func.count())
        .where(MaintenanceItem.archive_id.is_(None))
        .group_by(MaintenanceItem.status)
    )
    rows = (await session.execute(stmt)).all()
    stats: dict[str, int] = {str(status): int(count) for status, count in rows}
    stats["__total__"] = sum(stats.values())
    return stats


async def apply_plan(factory: Any, plan: Plan) -> tuple[bool, str]:  # noqa: ANN401
    """**单行独立事务**：一条失败只回滚自己，不影响其它行。"""
    async with factory() as session:
        item = await session.get(MaintenanceItem, plan.item_id)
        if item is None:
            return False, "行已不存在"
        if item.archive_id is not None:
            return False, "已关联档案（非孤儿，跳过）"
        if item.status not in TARGET_STATUSES:
            return False, "状态非目标状态（幂等跳过）"

        previous = str(item.status)
        item.status = RETIRED_STATUS

        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=RETIRE_USERNAME,
            module=LOG_MODULE,
            operation_type=RETIRE_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(item.id),
            target_name=f"orphan-material#{item.id}",
            detail={
                "archive_id": None,
                "previous_status": previous,
                "new_status": RETIRED_STATUS,
                "user_id": int(item.user_id),
                "reason": plan.reason,
            },
        )
        await session.commit()
        return True, ACTION_RETIRE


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
        try:
            stats: dict[str, int] | None = await collect_stats(session)
        except Exception:  # noqa: BLE001 - 对照计数失败不影响主流程
            stats = None
        if not apply:
            # 显式回滚：dry-run 绝不落库
            await session.rollback()

    print(f"目标（无档案孤儿 + {'/'.join(TARGET_STATUSES)}）：{len(plans)} 条")
    if stats is not None:
        parts = "；".join(
            f"{name} {count} 条" for name, count in sorted(stats.items()) if name != "__total__"
        )
        print(f"对照（archive_id 为空，按状态）：{parts or '（无）'}")

    # Phase 97 §5.2 第 1 条：**导出清单**（dry-run 也导出，供人工签字）。
    manifest_path = write_manifest(plans, manifest or MANIFEST_DEFAULT_NAME)
    print(f"已导出清单：{manifest_path}（{len(plans)} 行）")

    if not plans:
        print("无待退场行 → 目标集已归零（Phase 97 §5.2 收口）。")
        return 0

    written = 0
    failed = 0
    for plan in plans:
        print(f"  [retire] item={plan.item_id} user={plan.user_id} status={plan.status}")
        print(f"    原因: {plan.reason}")
        if plan.action == ACTION_SKIP:
            failed += 1
            continue
        if not apply:
            continue
        try:
            ok, note = await apply_plan(factory, plan)
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"    ✗ 写入失败（该行已回滚）：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            written += 1
            print("    已退场（cancelled）")
        else:
            failed += 1
            print(f"    跳过：{note}")

    print()
    if apply:
        print(f"已退场：{written} 条；失败/跳过：{failed} 条")
    else:
        print(f"dry-run 结束（未写库）。将退场：{len(plans)} 条。")
        print("核对清单无误后加 --apply 执行（先 pg_dump）。")
    return 1 if failed else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 97 §5.2：孤儿材料退场（archive_id 为空 + draft/finalized → cancelled，"
        "先导出清单，作废留档，幂等）"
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
        "--manifest",
        default=MANIFEST_DEFAULT_NAME,
        help=f"清单导出路径（默认 {MANIFEST_DEFAULT_NAME}）",
    )
    args = parser.parse_args()
    return asyncio.run(run(apply=args.apply, manifest=args.manifest))


if __name__ == "__main__":
    raise SystemExit(main())
