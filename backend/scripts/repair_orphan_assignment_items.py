"""修「active 维护配置没有 item」断链 —— **只读盘点 + 单条 apply**（Phase 98 §12.1）。

背景（Phase 98 D1）：`maintenance_assignment` 是**配置**、`maintenance_item` 是**实际材料**。
历史上出现过「配置仍在 `active`，其唯一 item 已被删除」的断链状态 —— 用户在界面上
只能看到「已跳过」，无法自救。

本脚本把断链状态**盘点出来**并给出**接棒建议**，默认 **dry-run（只读，不写库）**。

判据（写死）：

- 目标集 = `maintenance_assignment.status = 'active'`
  **且** 该 `assignment_id` 名下**没有** `maintenance_item`；
- 接棒候选 = 与配置**同 `user_id`**、**同 `form_id`**、**同 `year`**、
  `assignment_id IS NULL`、`status != 'cancelled'` 的材料；
- `transfer`：候选**唯一** → 可生成**单条** apply 动作（`--apply-item <assignment_id>`）；
- `manual`：候选**多** → 只出人工清单，**不**生成动作；
- `create_item` / `suggest_cancel`：**无候选** → 只出建议，**不**自动执行。

写入口径（写死）：

- **禁止全表 UPDATE**：脚本只允许**单行**（单条 assignment）写入，且必须显式给出
  `--apply-item <assignment_id>`；
- 单条 apply = 转移 `assignment_id` + 同步配置的 `year` / `term` / `deadline` + 写审计；
- 幂等：同一条重复 apply，第二次因「配置名下已有 item」直接判 `ok` 跳过；
- 逐行独立事务：一条失败只回滚该行；
- 全程不删任何行、不动物理文件。

用法：

    # dry-run（默认，只打印 + 导出清单）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_orphan_assignment_items.py
    # 单条修复（先 pg_dump 备份）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_orphan_assignment_items.py --apply-item 177

退出码：dry-run 恒 `0`；`--apply-item` 成功 `0`、失败 `1`。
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
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

ACTION_OK = "ok"
ACTION_TRANSFER = "transfer"
ACTION_MANUAL = "manual"
ACTION_CREATE_ITEM = "create_item"
ACTION_SUGGEST_CANCEL = "suggest_cancel"

REPAIR_OPERATION = "repair_orphan_assignment_item"
REPAIR_USERNAME = "system:repair-orphan-assignment"
LOG_MODULE = "maintenance"
LOG_TARGET_TYPE = "maintenance_assignment"

MANIFEST_DEFAULT_NAME = "repair_orphan_assignment_items_manifest.json"


# --------------------------------------------------------------------------- 纯函数


def candidates_for(assignment: Any, items: list[Any]) -> list[int]:  # noqa: ANN401
    """接棒候选 id（升序）：同 user / 同 form / 同 year / 未挂接 / 未作废。"""
    user_id = int(getattr(assignment, "user_id"))
    form_id = getattr(assignment, "form_id", None)
    year = int(getattr(assignment, "year"))
    out: list[int] = []
    for item in items:
        if getattr(item, "assignment_id", None) is not None:
            continue
        if int(getattr(item, "user_id")) != user_id:
            continue
        item_form_id = getattr(item, "form_id", None)
        if (item_form_id is None) != (form_id is None):
            continue
        if item_form_id is not None and int(item_form_id) != int(form_id):
            continue
        if int(getattr(item, "year")) != year:
            continue
        if str(getattr(item, "status", "")) == "cancelled":
            continue
        out.append(int(item.id))
    return sorted(out)


def decide(
    *, assignment: Any, candidates: list[int], has_item: bool  # noqa: ANN401
) -> tuple[str, str]:
    """纯函数：裁定单条配置的动作与原因。"""
    if has_item:
        return ACTION_OK, "该配置名下已有维护项（无需修复）"
    if len(candidates) == 1:
        return ACTION_TRANSFER, f"唯一接棒候选 item#{candidates[0]} → 可单条 apply"
    if len(candidates) > 1:
        return ACTION_MANUAL, f"多候选（{len(candidates)} 条）→ 输出人工清单，不自动执行"
    return (
        ACTION_CREATE_ITEM,
        "无候选 → 建议按配置补建 item；若该配置已作废请改用 suggest_cancel 人工取消",
    )


def suggest_cancel(assignment: Any) -> bool:  # noqa: ANN401
    """无候选时的「建议取消」判据：配置已过有效期（`effective_to` 早于今天）。"""
    import datetime as dt

    effective_to = getattr(assignment, "effective_to", None)
    if effective_to is None:
        return False
    return effective_to < dt.date.today()


@dataclass
class Plan:
    assignment_id: int
    user_id: int
    form_id: int | None
    year: int
    term: int
    candidates: list[int]
    action: str
    reason: str


def manifest_rows(plans: list[Plan]) -> list[dict[str, Any]]:
    return [
        {
            "assignment_id": p.assignment_id,
            "user_id": p.user_id,
            "form_id": p.form_id,
            "year": p.year,
            "term": p.term,
            "candidates": p.candidates,
            "action": p.action,
            "reason": p.reason,
        }
        for p in plans
    ]


def write_manifest(plans: list[Plan], path: str | Path) -> str:
    target = Path(path)
    payload = {
        "count": len(plans),
        "transfer": len([p for p in plans if p.action == ACTION_TRANSFER]),
        "manual": len([p for p in plans if p.action == ACTION_MANUAL]),
        "create_item": len([p for p in plans if p.action == ACTION_CREATE_ITEM]),
        "rows": manifest_rows(plans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return str(target)


# --------------------------------------------------------------------------- IO


async def _load_unlinked_items(session: Any) -> list[Any]:  # noqa: ANN401
    stmt = select(MaintenanceItem).where(MaintenanceItem.assignment_id.is_(None))
    return list((await session.execute(stmt)).scalars().all())


async def build_plans(session: Any) -> list[Plan]:  # noqa: ANN401
    """只读盘点：`active` 配置 + 名下 item 数 + 接棒候选。"""
    linked_ids = select(MaintenanceItem.assignment_id).where(
        MaintenanceItem.assignment_id.is_not(None)
    )
    assignments = list(
        (
            await session.scalars(
                select(MaintenanceAssignment)
                .where(
                    MaintenanceAssignment.status == "active",
                    MaintenanceAssignment.id.not_in(linked_ids),
                )
                .order_by(MaintenanceAssignment.id)
            )
        ).all()
    )
    if not assignments:
        return []
    all_items = await _load_unlinked_items(session)
    plans: list[Plan] = []
    for assignment in assignments:
        cands = candidates_for(assignment, all_items)
        action, reason = decide(assignment=assignment, candidates=cands, has_item=False)
        if action == ACTION_CREATE_ITEM and suggest_cancel(assignment):
            action = ACTION_SUGGEST_CANCEL
            reason = "无候选 + 配置已过有效期 → 建议人工取消该配置"
        plans.append(
            Plan(
                assignment_id=int(assignment.id),
                user_id=int(assignment.user_id),
                form_id=int(assignment.form_id) if assignment.form_id else None,
                year=int(assignment.year),
                term=int(assignment.term),
                candidates=cands,
                action=action,
                reason=reason,
            )
        )
    return plans


async def collect_stats(session: Any) -> dict[str, int]:  # noqa: ANN401
    total_active = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceAssignment)
            .where(MaintenanceAssignment.status == "active")
        )
        or 0
    )
    total_unlinked = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(MaintenanceItem.assignment_id.is_(None))
        )
        or 0
    )
    return {"active_assignment": total_active, "unlinked_item": total_unlinked}


async def apply_single(factory: Any, assignment_id: int, plan: Plan) -> tuple[bool, str]:  # noqa: ANN401
    """**单条** apply：只处理唯一候选（转移 + 同步 + 审计）。单行独立事务。"""
    if plan.action != ACTION_TRANSFER or len(plan.candidates) != 1:
        return False, f"该配置动作是 {plan.action}，不允许自动写入"
    async with factory() as session:
        assignment = await session.get(MaintenanceAssignment, int(assignment_id))
        if assignment is None:
            return False, "配置行已不存在"
        if str(assignment.status) != "active":
            return False, "配置已非 active（幂等跳过）"
        existing = await session.scalar(
            select(MaintenanceItem).where(
                MaintenanceItem.assignment_id == int(assignment_id)
            )
        )
        if existing is not None:
            return False, "该配置名下已有维护项（幂等跳过）"
        item = await session.get(MaintenanceItem, int(plan.candidates[0]))
        if item is None:
            return False, "候选材料已不存在"
        if item.assignment_id is not None:
            return False, "候选材料已挂接其它配置（跳过）"
        item.assignment_id = int(assignment_id)
        item.year = int(assignment.year)
        item.term = int(assignment.term)
        item.deadline = assignment.deadline
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=REPAIR_USERNAME,
            module=LOG_MODULE,
            operation_type=REPAIR_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(assignment_id),
            target_name=f"assignment#{assignment_id}",
            detail={
                "action": "assignment_successor_transfer",
                "assignment_id": int(assignment_id),
                "to_item_id": int(item.id),
                "user_id": int(assignment.user_id),
                "year": int(assignment.year),
                "term": int(assignment.term),
                "deadline": str(assignment.deadline) if assignment.deadline else None,
            },
        )
        await session.commit()
        return True, f"已把配置 #{assignment_id} 接棒给 item#{int(item.id)}"


async def run(  # noqa: ANN401
    *,
    apply_item: int | None = None,
    factory: Any = None,
    manifest: str | None = None,
) -> int:
    if apply_item is not None:
        print("=" * 72)
        print("⚠️  --apply-item 会直接写生产库。执行前必须先 pg_dump 备份（本脚本不代跑）：")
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
        await session.rollback()  # dry-run 绝不落库

    print(f"active 配置无 item：{len(plans)} 条")
    if stats is not None:
        print(
            f"对照：active 配置 {stats['active_assignment']} 条；"
            f"未挂接材料 {stats['unlinked_item']} 条"
        )
    print(f"已导出清单：{write_manifest(plans, manifest or MANIFEST_DEFAULT_NAME)}（{len(plans)} 行）")

    by_action: dict[str, int] = {}
    for plan in plans:
        by_action[plan.action] = by_action.get(plan.action, 0) + 1
        print(f"  [{plan.action}] assignment={plan.assignment_id} user={plan.user_id} "
              f"form={plan.form_id} {plan.year}/{plan.term} 候选={plan.candidates}")
        print(f"    原因: {plan.reason}")
    if not plans:
        print("无断链配置 → 目标集已归零。")
        return 0
    print()
    print("分类汇总：" + "；".join(f"{k} {v} 条" for k, v in sorted(by_action.items())))
    print("多候选 / 无候选一律**人工处理**；唯一候选可用 --apply-item <assignment_id> 单条修复。")

    if apply_item is None:
        print("dry-run 结束（未写库）。")
        return 0

    target = next((p for p in plans if p.assignment_id == int(apply_item)), None)
    if target is None:
        print(f"✗ assignment {apply_item} 不在本次盘点结果中（可能已有 item）")
        return 1
    ok, note = await apply_single(factory, int(apply_item), target)
    print(("✓ " if ok else "✗ ") + note)
    return 0 if ok else 1


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 98 §12.1：盘点「active 维护配置没有 item」并给接棒建议（默认 dry-run）"
    )
    parser.add_argument(
        "--apply-item",
        type=int,
        default=None,
        help="对**唯一候选**的单条 assignment 执行接棒（写库；先 pg_dump 备份）",
    )
    parser.add_argument(
        "--manifest",
        default=MANIFEST_DEFAULT_NAME,
        help=f"清单导出路径（默认 {MANIFEST_DEFAULT_NAME}）",
    )
    args = parser.parse_args()
    return asyncio.run(run(apply_item=args.apply_item, manifest=args.manifest))


if __name__ == "__main__":
    raise SystemExit(main())
