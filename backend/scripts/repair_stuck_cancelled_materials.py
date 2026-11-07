"""清理「卡住的待删材料」—— 作废了但一直没被真删（Phase 204 §B 存量）。

背景（2026-10-23 线上盘点）：

```text
archive 263 / item 308
archive 284 / item 372
archive 285 / item 374
```

这些材料是「归档后修改」里作废的本轮待删材料（`status='cancelled'` +
`prev_status` 非空），但审核通过时的批删被 **DR-001 的「唯一承载不能删」400** 挡掉了：
`purge_amend_cancelled_materials` 逐条 `except BusinessError → continue`，于是审核
仍然「成功」，材料却留在库里 —— 档案看起来有材料、实际是作废留档，列表与 ZIP 都错。

服务层已改（Phase 204 §B：无接棒 → 取消配置、材料照常删）；本脚本清**存量**。

判据（写死）：

```text
maintenance_item.status     = 'cancelled'
AND maintenance_item.prev_status IS NOT NULL     # 本轮待删（历史留档 prev_status 为 NULL）
AND 所属档案有效材料数（status != 'cancelled'）>= 1   # 清完不能把档案删成空壳
```

写入口径（写死）：

- **默认 dry-run**，只打印 `entry / archive / 配置 / 有效材料数`；`--write` 才落库；
- `--write` 必须同时给 `--backup <路径>`，否则拒绝执行（退出码 2）；
- 逐行独立事务：一行失败只回滚该行；
- **复用服务层级联删除** `_hard_delete_material`（版本链 / 附件 / PDF / 存储对象一次清完），
  不手写 DELETE —— 手写必然漏表；
- 无接棒的维护配置由 Phase 204 §B 的新逻辑**随之取消**（审计
  `assignment_cancelled_material_deleted`），本脚本不另造一套；
- 每行写审计 `material_delete_repaired`（含 archive / entry / 有效材料数 / backup）。

用法：

```text
# 1) 先只读核对
python scripts/repair_stuck_cancelled_materials.py --dry-run --archive-id 263,284,285

# 2) 落库（--backup 只登记路径，pg_dump 要自己先跑）
python scripts/repair_stuck_cancelled_materials.py --write \\
  --archive-id 263,284,285 --backup /root/tams-pre-phase204b.dump
```

验收 SQL（必须为 0）：

```sql
SELECT count(*) FROM maintenance_item
WHERE status = 'cancelled' AND prev_status IS NOT NULL;
```

退出码：dry-run 恒 `0`；`--write` 存在失败 / 被阻断的行 → `1`；缺 `--backup` → `2`。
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
from app.core.errors import BusinessError  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.enums import DataScope  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.models.user import Role, User, UserRole  # noqa: E402
from app.repositories import audit_repository  # noqa: E402
from app.services import archive_entry_service  # noqa: E402

ACTION_REPAIR = "repair"
ACTION_BLOCK = "block"

STATUS_CANCELLED = "cancelled"
REPAIR_OPERATION = "material_delete_repaired"
REPAIR_USERNAME = "system:repair-stuck-cancelled"
AUDIT_ACTION = "material_delete_repaired"
LOG_MODULE = "maintenance"
LOG_TARGET_TYPE = "maintenance_item"

MANIFEST_DEFAULT_NAME = "repair_stuck_cancelled_materials.json"


# --------------------------------------------------------------------------- 纯函数


def decide(live_materials: int) -> tuple[str, str]:
    """纯函数：`(action, reason)`。清完必须还剩 ≥ 1 份有效材料。"""
    if live_materials >= 1:
        return ACTION_REPAIR, f"档案还有 {live_materials} 份有效材料，清理后不会空壳"
    return (
        ACTION_BLOCK,
        "档案有效材料为 0 —— 清理会让档案彻底空壳，需人工判断（先补材料或整档处理）",
    )


@dataclass
class Plan:
    entry_id: int
    archive_id: int
    archive_no: str
    title: str | None
    assignment_id: int | None
    prev_status: str | None
    live_materials: int
    action: str
    reason: str


def manifest_rows(plans: list[Plan]) -> list[dict[str, Any]]:
    return [
        {
            "entry_id": p.entry_id,
            "archive_id": p.archive_id,
            "archive_no": p.archive_no,
            "title": p.title,
            "assignment_id": p.assignment_id,
            "prev_status": p.prev_status,
            "live_materials": p.live_materials,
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
        "block": len([p for p in plans if p.action == ACTION_BLOCK]),
        "rows": manifest_rows(plans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return str(target)


# --------------------------------------------------------------------------- IO


async def _repair_principal(session: Any) -> Principal:  # noqa: ANN401
    """审计需要一个真实账号（`operation_log.user_id` 是外键，不能手搓 0 号用户）。"""
    stmt = (
        select(User.id, User.username, User.real_name)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.code == "SUPER_ADMIN")
        .order_by(User.id.asc())
        .limit(1)
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        row = (
            await session.execute(
                select(User.id, User.username, User.real_name).order_by(User.id.asc()).limit(1)
            )
        ).first()
    if row is None:
        raise SystemExit("✗ 库里没有可用的操作人账号，无法写审计；请先初始化用户")
    return Principal(
        user_id=int(row[0]),
        username=str(row[1]),
        real_name=str(row[2]),
        college_id=None,
        department_id=None,
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=True,
    )


async def _live_material_count(session: Any, archive_id: int) -> int:  # noqa: ANN401
    return int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(
                MaintenanceItem.archive_id == int(archive_id),
                MaintenanceItem.status != STATUS_CANCELLED,
            )
        )
        or 0
    )


async def build_plans(
    session: Any,  # noqa: ANN401
    *,
    archive_ids: list[int] | None = None,
    entry_ids: list[int] | None = None,
) -> list[Plan]:
    """只读盘点：作废了、带 `prev_status`（= 本轮待删）、却还在库里的材料。"""
    stmt = select(MaintenanceItem).where(
        MaintenanceItem.status == STATUS_CANCELLED,
        MaintenanceItem.prev_status.is_not(None),
    )
    if archive_ids:
        stmt = stmt.where(MaintenanceItem.archive_id.in_([int(i) for i in archive_ids]))
    if entry_ids:
        stmt = stmt.where(MaintenanceItem.id.in_([int(i) for i in entry_ids]))
    items = list((await session.scalars(stmt.order_by(MaintenanceItem.id.asc()))).all())

    cache: dict[int, tuple[str, int]] = {}
    plans: list[Plan] = []
    for item in items:
        archive_id = int(item.archive_id or 0)
        if archive_id not in cache:
            archive = await session.get(Archive, archive_id) if archive_id else None
            live = await _live_material_count(session, archive_id) if archive_id else 0
            cache[archive_id] = (
                str(getattr(archive, "archive_no", "") or ""),
                live,
            )
        archive_no, live = cache[archive_id]
        action, reason = decide(live)
        plans.append(
            Plan(
                entry_id=int(item.id),
                archive_id=archive_id,
                archive_no=archive_no,
                title=getattr(item, "title", None),
                assignment_id=int(item.assignment_id) if item.assignment_id else None,
                prev_status=getattr(item, "prev_status", None),
                live_materials=live,
                action=action,
                reason=reason,
            )
        )
    return plans


async def residual_count(session: Any) -> int:  # noqa: ANN401
    """验收 SQL 的等价计数（修完必须为 0）。"""
    return int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(
                MaintenanceItem.status == STATUS_CANCELLED,
                MaintenanceItem.prev_status.is_not(None),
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
    """**单行独立事务**：复查后走服务层级联删除 + 补一条修复审计。"""
    if plan.action != ACTION_REPAIR:
        return False, f"该行分类是 {plan.action}，不允许自动写入"
    async with factory() as session:
        item = await session.get(MaintenanceItem, plan.entry_id)
        if item is None:
            return False, "材料已不存在（幂等跳过）"
        if str(item.status) != STATUS_CANCELLED or not item.prev_status:
            return False, f"状态已为 {item.status} / prev_status 为空（幂等跳过）"
        archive = await session.get(Archive, int(item.archive_id or 0))
        if archive is None:
            return False, "所属档案不存在"
        live = await _live_material_count(session, int(archive.id))
        action, reason = decide(live)
        if action != ACTION_REPAIR:
            return False, reason
        principal = await _repair_principal(session)
        result = await archive_entry_service._hard_delete_material(  # noqa: SLF001 - 复用唯一级联
            session,
            principal=principal,
            item=item,
            archive=archive,
            meta={"source": REPAIR_OPERATION, "backup": backup},
            audit_action=AUDIT_ACTION,
        )
        await audit_repository.create_operation_log(
            session,
            user_id=int(principal.user_id),
            username=REPAIR_USERNAME,
            module=LOG_MODULE,
            operation_type=REPAIR_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(plan.entry_id),
            target_name=str(plan.title or f"material#{plan.entry_id}"),
            detail={
                "archive_id": int(plan.archive_id),
                "archive_no": plan.archive_no,
                "entry_id": int(plan.entry_id),
                "assignment_id": plan.assignment_id,
                "prev_status": plan.prev_status,
                "live_materials": live,
                "transferred_to": (result or {}).get("transferred_to"),
                "backup": backup,
                "reason": reason,
            },
        )
        await session.commit()
        return True, "已按服务层级联删除"


async def run(  # noqa: ANN401
    *,
    apply: bool,
    backup: str | None = None,
    archive_ids: list[int] | None = None,
    entry_ids: list[int] | None = None,
    factory: Any = None,
    manifest: str | None = None,
) -> int:
    if apply:
        print("=" * 72)
        print("⚠️  --write 会直接写库（真删材料：版本链 / 附件 / 存储对象）。请确认已备份：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-pre-phase204b-$(date +%Y%m%d%H%M%S).dump")
        print(f"    本次登记的备份路径：{backup}")
        print("=" * 72)
    else:
        print("（dry-run：只打印，不写库）")

    factory = factory or get_session_factory()
    async with factory() as session:
        plans = await build_plans(session, archive_ids=archive_ids, entry_ids=entry_ids)
        before = await residual_count(session)
        await session.rollback()  # dry-run 绝不落库
    scope = []
    if archive_ids:
        scope.append(f"archive={archive_ids}")
    if entry_ids:
        scope.append(f"entry={entry_ids}")
    print(f"目标集（{' '.join(scope) or '全库'}）：{len(plans)} 条")
    print(f"验收 SQL 当前计数：{before}")
    print(
        f"已导出清单：{write_manifest(plans, manifest or MANIFEST_DEFAULT_NAME)}（{len(plans)} 行）"
    )
    if not plans:
        print("无待清理行 → 目标集已归零。")
        return 0

    fixed = 0
    blocked = 0
    failed = 0
    for plan in plans:
        print(
            f"  [{plan.action}] entry={plan.entry_id} archive={plan.archive_id}({plan.archive_no})"
            f" assignment={plan.assignment_id} prev={plan.prev_status} live={plan.live_materials}"
        )
        print(f"    原因: {plan.reason}")
        if plan.action != ACTION_REPAIR:
            blocked += 1
            continue
        if not apply:
            fixed += 1
            continue
        try:
            ok, note = await apply_plan(factory, plan, backup=backup or "")
        except BusinessError as exc:
            print(f"    被业务规则挡住（该行已回滚）：{exc.message}")
            blocked += 1
            continue
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"    ✗ 写入失败（该行已回滚）：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            fixed += 1
            print(f"    ✓ {note}")
        else:
            blocked += 1
            print(f"    跳过：{note}")

    print()
    if apply:
        print(f"已清理：{fixed} 条；被挡住：{blocked} 条；失败：{failed} 条")
        async with factory() as session:
            after = await residual_count(session)
            await session.rollback()
        print(f"验收 SQL 修复后计数：{after}（目标 0；非 0 说明还有被挡住的行）")
    else:
        print(f"dry-run 结束（未写库）。将清理：{fixed} 条；会被挡住：{blocked} 条。")
        print("核对清单无误后加 --write --backup <备份路径> 执行。")
    return 1 if (failed or blocked) else 0


def _parse_ids(values: list[str] | None) -> list[int] | None:
    if not values:
        return None
    ids: list[int] = []
    for raw in values:
        for chunk in str(raw).replace("，", ",").split(","):
            chunk = chunk.strip()
            if chunk:
                ids.append(int(chunk))
    return ids or None


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 204 §B：清理「作废了但一直没真删」的卡住材料（默认 dry-run）"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--write", dest="apply", action="store_true", help="写库（必须先备份）")
    parser.set_defaults(apply=False)
    parser.add_argument(
        "--archive-id",
        dest="archive_ids",
        action="append",
        default=None,
        help="限定档案 id，可重复或逗号分隔（如 --archive-id 263,284,285）",
    )
    parser.add_argument(
        "--entry-id",
        dest="entry_ids",
        action="append",
        default=None,
        help="限定材料 id，可重复或逗号分隔（如 --entry-id 308,372,374）",
    )
    parser.add_argument(
        "--backup",
        default=None,
        help="--write 时必填：本次备份文件的落地路径（写进 operation_log 便于追溯）",
    )
    parser.add_argument(
        "--manifest",
        default=MANIFEST_DEFAULT_NAME,
        help=f"清单导出路径（默认 {MANIFEST_DEFAULT_NAME}）",
    )
    args = parser.parse_args()
    if args.apply and not args.backup:
        print("✗ --write 必须同时给 --backup <备份路径>（先 pg_dump）", file=sys.stderr)
        return 2
    return asyncio.run(
        run(
            apply=args.apply,
            backup=args.backup,
            archive_ids=_parse_ids(args.archive_ids),
            entry_ids=_parse_ids(args.entry_ids),
            manifest=args.manifest,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
