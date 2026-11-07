"""修「材料有表 (`form_id`) 但没实例 (`form_instance_id`)」断链 —— **只读盘点 + 单条 apply**。

背景（Phase 99 §1）：`maintenance_item`（材料）应当有两条表绑定信息：

- `form_id` —— 这一条材料**用的是哪张表**（配置层，模板）；
- `form_instance_id` —— 这一条材料**对应的那一份在线表格实例**（数据层，可填写）。

历史上出现过「`form_id` 有值、`form_instance_id` 为空」的存量材料（生产样本：item 273 / 274）。
症状：协作人在列表点「填写」时前端的 `onEditContentRow` 拿不到实例 → 只能提示
「该材料尚未生成表格实例，请刷新后重试」；刷新也补不上（后端不会自己补），
于是「协作人不能 ready → 负责人被『协作人未完成』拦住 → 项目档案永远提交不进审核」。

本脚本把这类材料**盘点出来**，默认 **dry-run（只读，不写库）**。

判据（写死）：

- 目标集 = `maintenance_item.form_id IS NOT NULL`
  **且** `maintenance_item.form_instance_id IS NULL`
  **且** `status != 'cancelled'`；
- 修复动作 = 复用**线上同一条**服务链 `maintenance_chain_service.ensure_archive_for_item()`
  （即前端「填写」按钮背后那条链）—— 不另写一套开实例逻辑，避免与线上漂移；
- `status = 'cancelled'` → `skip_cancelled`（作废材料不修）；
- `form_id IS NULL` → `no_form`（仅附件材料，本来就没有在线表，**不在**目标集内）。

写入口径（写死）：

- **禁止全表 UPDATE**：脚本只允许**单行**写入，且必须显式给出 `--apply-item <item_id>`；
- 单条 apply = 借材料归属人的身份跑 `ensure_archive_for_item`（幂等）+ 写审计；
- 幂等：同一条重复 apply，第二次因「`form_instance_id` 已有值」直接判 `ok` 跳过；
- 逐条独立事务：一条失败只回滚该条；
- 全程不删任何行、不动物理文件。

用法：

    # dry-run（默认，只打印 + 导出清单）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_missing_form_instances.py
    # 单条修复（先 pg_dump 备份）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_missing_form_instances.py --apply-item 273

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

from app.core.auth import Principal  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.models.user import User  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

ACTION_OK = "ok"
ACTION_REPAIR = "repair"
ACTION_SKIP_CANCELLED = "skip_cancelled"
ACTION_NO_FORM = "no_form"

REPAIR_OPERATION = "repair_missing_form_instance"
REPAIR_USERNAME = "system:repair-missing-form-instance"
LOG_MODULE = "maintenance"
LOG_TARGET_TYPE = "maintenance_item"

MANIFEST_DEFAULT_NAME = "repair_missing_form_instances_manifest.json"


# --------------------------------------------------------------------------- 纯函数


def classify(item: Any) -> tuple[str, str]:  # noqa: ANN401
    """纯函数：裁定单条材料的动作与原因。"""
    if getattr(item, "form_id", None) is None:
        return ACTION_NO_FORM, "仅附件材料（无 form_id），本来没有在线表格 → 不修"
    if getattr(item, "form_instance_id", None) is not None:
        return ACTION_OK, "已有表格实例（无需修复）"
    if str(getattr(item, "status", "")) == "cancelled":
        return ACTION_SKIP_CANCELLED, "材料已作废 → 不补实例"
    return ACTION_REPAIR, "有表无实例 → 可按 `ensure_archive_for_item` 单条补建（幂等）"


def is_target(item: Any) -> bool:  # noqa: ANN401
    """目标集判据（与 `classify` 的 `ACTION_REPAIR` **等价**，供查询侧复用）。"""
    return classify(item)[0] == ACTION_REPAIR


def owner_principal(user: Any, item: Any) -> Principal:  # noqa: ANN401
    """为**材料归属人**构造执行主体。

    为什么不是 `_system_principal()`：补建链 `ensure_archive_for_item` → `_load_mine`
    要求「操作人 = 材料归属人」，且开实例 / 建档要写 `created_by`。
    这里**借归属人身份 + 置超管**绕过数据范围（脚本是运维通道，不吃登录态），
    因此不动用户真实权限。
    """
    return Principal(
        user_id=int(item.user_id),
        username=str(getattr(user, "username", "") or f"user{int(item.user_id)}"),
        real_name=str(getattr(user, "real_name", "") or ""),
        college_id=int(getattr(item, "college_id", 0) or 0) or None,
        department_id=int(getattr(item, "department_id", 0) or 0) or None,
        permissions=frozenset(),
        is_super=True,
    )


@dataclass
class Plan:
    item_id: int
    user_id: int
    form_id: int | None
    form_instance_id: int | None
    archive_id: int | None
    year: int
    term: int
    status: str
    action: str
    reason: str


def manifest_rows(plans: list[Plan]) -> list[dict[str, Any]]:
    return [
        {
            "item_id": p.item_id,
            "user_id": p.user_id,
            "form_id": p.form_id,
            "form_instance_id": p.form_instance_id,
            "archive_id": p.archive_id,
            "year": p.year,
            "term": p.term,
            "status": p.status,
            "action": p.action,
            "reason": p.reason,
        }
        for p in plans
    ]


def write_manifest(plans: list[Plan], path: str | Path) -> str:
    target = Path(path)
    payload = {
        "count": len(plans),
        "repair": len([p for p in plans if p.action == ACTION_REPAIR]),
        "skip_cancelled": len([p for p in plans if p.action == ACTION_SKIP_CANCELLED]),
        "rows": manifest_rows(plans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return str(target)


# --------------------------------------------------------------------------- IO


async def build_plans(session: Any) -> list[Plan]:  # noqa: ANN401
    """只读盘点：有表无实例的材料（含作废的，分类里标出来）。"""
    rows = (
        await session.scalars(
            select(MaintenanceItem)
            .where(
                MaintenanceItem.form_id.is_not(None),
                MaintenanceItem.form_instance_id.is_(None),
            )
            .order_by(MaintenanceItem.id)
        )
    ).all()
    plans: list[Plan] = []
    for item in rows:
        action, reason = classify(item)
        plans.append(
            Plan(
                item_id=int(item.id),
                user_id=int(item.user_id),
                form_id=int(item.form_id) if item.form_id else None,
                form_instance_id=(
                    int(item.form_instance_id) if item.form_instance_id else None
                ),
                archive_id=int(item.archive_id) if item.archive_id else None,
                year=int(item.year),
                term=int(item.term),
                status=str(item.status),
                action=action,
                reason=reason,
            )
        )
    return plans


async def collect_stats(session: Any) -> dict[str, int]:  # noqa: ANN401
    total_with_form = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(MaintenanceItem.form_id.is_not(None))
        )
        or 0
    )
    total_missing_instance = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(
                MaintenanceItem.form_id.is_not(None),
                MaintenanceItem.form_instance_id.is_(None),
            )
        )
        or 0
    )
    return {
        "with_form": total_with_form,
        "missing_instance": total_missing_instance,
    }


async def apply_single(  # noqa: ANN401
    factory: Any, item_id: int, *, ensure: Any = None
) -> tuple[bool, str]:
    """**单条** apply：借归属人身份跑线上补建链（幂等）+ 审计。单行独立事务。"""
    async with factory() as session:
        item = await session.get(MaintenanceItem, int(item_id))
        if item is None:
            return False, "材料已不存在"
        action, reason = classify(item)
        if action == ACTION_OK:
            return False, "该材料已有表格实例（幂等跳过）"
        if action != ACTION_REPAIR:
            return False, f"该材料动作是 {action}，不允许写入（{reason}）"
        user = await session.get(User, int(item.user_id))
        if user is None:
            return False, f"材料归属人 user#{int(item.user_id)} 不存在，无法借身份执行"
        runner = ensure or _ensure_archive_for_item
        before_archive = int(item.archive_id) if item.archive_id else None
        before_instance = int(item.form_instance_id) if item.form_instance_id else None
        result = await runner(
            session,
            principal=owner_principal(user, item),
            item_id=int(item_id),
            meta={"source": "scripts/repair_missing_form_instances.py"},
        )
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=REPAIR_USERNAME,
            module=LOG_MODULE,
            operation_type=REPAIR_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(item_id),
            target_name=f"maintenance_item#{item_id}",
            detail={
                "action": "missing_form_instance_repair",
                "item_id": int(item_id),
                "user_id": int(item.user_id),
                "form_id": int(item.form_id) if item.form_id else None,
                "archive_id_before": before_archive,
                "form_instance_id_before": before_instance,
                "archive_id_after": result.get("archive_id"),
                "form_instance_id_after": result.get("form_instance_id"),
                "created": bool(result.get("created")),
            },
        )
        await session.commit()
        return True, (
            f"已为 item#{item_id} 补建表格实例 form_instance_id="
            f"{result.get('form_instance_id')}（archive_id={result.get('archive_id')}）"
        )


async def _ensure_archive_for_item(  # noqa: ANN401
    session: Any, *, principal: Principal, item_id: int, meta: dict[str, Any]
) -> dict[str, Any]:
    """线上同一条补建链（**唯一真源**，不另写开实例逻辑）。"""
    from app.services import maintenance_chain_service

    return await maintenance_chain_service.ensure_archive_for_item(
        session, principal=principal, item_id=int(item_id), meta=meta
    )


async def run(  # noqa: ANN401
    *,
    apply_item: int | None = None,
    factory: Any = None,
    manifest: str | None = None,
    ensure: Any = None,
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

    targets = [p for p in plans if p.action == ACTION_REPAIR]
    print(f"有表无实例的材料：{len(targets)} 条（目标集共 {len(plans)} 条，含跳过项）")
    if stats is not None:
        print(
            f"对照：有表材料 {stats['with_form']} 条；"
            f"其中缺实例 {stats['missing_instance']} 条"
        )
    print(f"已导出清单：{write_manifest(plans, manifest or MANIFEST_DEFAULT_NAME)}（{len(plans)} 行）")

    by_action: dict[str, int] = {}
    for plan in plans:
        by_action[plan.action] = by_action.get(plan.action, 0) + 1
        print(
            f"  [{plan.action}] item={plan.item_id} user={plan.user_id} "
            f"form={plan.form_id} instance={plan.form_instance_id} "
            f"archive={plan.archive_id} {plan.year}/{plan.term} status={plan.status}"
        )
        print(f"    原因: {plan.reason}")
    if not plans:
        print("无「有表无实例」材料 → 目标集已归零。")
    else:
        print()
        print("分类汇总：" + "；".join(f"{k} {v} 条" for k, v in sorted(by_action.items())))
        print("仅 [repair] 条目可用 --apply-item <item_id> 单条修复（幂等）。")

    if apply_item is None:
        print("dry-run 结束（未写库）。")
        return 0

    if not any(p.item_id == int(apply_item) for p in plans):
        print(f"✗ item {apply_item} 不在本次盘点结果中（可能已有实例）")
        return 1
    ok, note = await apply_single(factory, int(apply_item), ensure=ensure)
    print(("✓ " if ok else "✗ ") + note)
    return 0 if ok else 1


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description=(
            "Phase 99 §6：盘点「材料有 form_id 但无 form_instance_id」并单条补建"
            "（默认 dry-run）"
        )
    )
    parser.add_argument(
        "--apply-item",
        type=int,
        default=None,
        help="对单条 item 补建表格实例（写库；先 pg_dump 备份）",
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
