"""Phase 92 §F.D / Phase 97 §5.1：项目档案「形态 A」附件清理（**dry-run 默认**，`--apply` 才写库）。

背景（`docs/phase92-backlog-fix.md` §F.D、`docs/phase97-material-delete-review-and-consistency.md` §5.1）：
项目档案的附件要**统一材料化** —— 目标形态 = `archive_form_attachment` 挂到**材料**
（`maintenance_item_id` 有值），由 `POST /archives/{id}/entries/upload`
（`upload_archive_entry_with_file`）产生。

存量三类（生产库实测 2026-10-08）：

  形态 A：`instance_id` 有值、`maintenance_item_id` 为空
          = 旧的「项目 / 任务**表单字段附件**」形态 → **待清理**。
  形态 B：`maintenance_item_id` 有值 = **就是目标形态** → 保留只读。
  成员链：`archive_member_attachment`（Phase 47 成员维度附件）→ 只停用新增入口，存量保留可见。

处置规则（**写死**，无分支歧义）：

| 形态 | 条件 | 动作 |
|---|---|---|
| 形态 A | 能定位到唯一「同档案 + 同实例」材料 | `migrate`：回填 `maintenance_item_id` |
| 形态 A | 定位不到材料 | `soft_delete`：写 `deleted_at`（**软删链**，**不删物理文件**） |
| 形态 B | —— | `keep`：不动 |
| 成员链 | —— | `keep`：不动 |

口径（写死）：

  - **不硬删物理文件**：本脚本不调 `storage_driver.delete(...)`，不 `session.delete(...)`；
  - **逐行独立事务**：一行失败只回滚该行，不影响其它行；
  - **幂等**：迁移后 `maintenance_item_id` 有值 → 复跑跳过；软删后 `deleted_at` 有值 → 复跑跳过；
  - **写审计**：每条写 `operation_log`（`migrate_project_attachment` /
    `soft_delete_project_attachment`），可审计；
  - **默认 dry-run**：`--apply` 才写库，且启动时提示先 `pg_dump`（本脚本不代跑）。

用法（生产库执行）：

    # dry-run（默认，只打印清单）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/plan_phase92_project_attachment_cleanup.py
    # 备份后落库
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/plan_phase92_project_attachment_cleanup.py --apply

退出码：`--apply` 时只要存在失败 / 跳过的行即返回 `1`，否则 `0`；dry-run 恒 `0`。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive, ArchiveMemberAttachment  # noqa: E402
from app.models.form import ArchiveFormAttachment, ArchiveFormInstance  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

PROJECT = "PROJECT"

SHAPE_A = "形态A（仅挂实例 / 旧「表单字段附件」）"
SHAPE_B = "形态B（挂材料 —— 目标形态）"

ACTION_KEEP = "keep"
ACTION_MIGRATE = "migrate"
ACTION_SOFT_DELETE = "soft_delete"

DISPOSITION = {
    ACTION_KEEP: "保留只读",
    ACTION_MIGRATE: "回填 maintenance_item_id（迁移成材料化附件）",
    ACTION_SOFT_DELETE: "软删（打 deleted_at，不删物理文件）",
}

OP_MIGRATE = "migrate_project_attachment"
OP_SOFT_DELETE = "soft_delete_project_attachment"
SCRIPT_USERNAME = "system:phase92-attachment-cleanup"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "archive_form_attachment"


@dataclass
class Plan:
    """一行（形态 A/B）的裁定结果。"""

    att_id: int
    shape: str
    action: str
    target_item_id: int | None = None
    archive_no: str = ""
    file_name: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def disposition(self) -> str:
        return DISPOSITION[self.action]


def decide(*, has_material: bool, target_item_id: int | None) -> str:
    """纯函数：形态 A/B 的处置动作（`keep` / `migrate` / `soft_delete`）。"""
    if has_material:
        return ACTION_KEEP
    if target_item_id is not None:
        return ACTION_MIGRATE
    return ACTION_SOFT_DELETE


def pick_target_item(
    items: list[Any], *, instance_id: int | None, archive_id: int
) -> int | None:
    """纯函数：定位唯一「同档案 + 同实例」的材料 id；多个 / 零个都返回 `None`。

    多个候选时**不猜**（返回 `None` → 走软删），避免把附件错挂到另一份材料。
    """
    if instance_id is None:
        return None
    hits = [
        int(m.id)
        for m in items
        if getattr(m, "form_instance_id", None) is not None
        and int(m.form_instance_id) == int(instance_id)
        and getattr(m, "archive_id", None) is not None
        and int(m.archive_id) == int(archive_id)
    ]
    return hits[0] if len(hits) == 1 else None


def _rule(title: str) -> None:
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


async def build_plans(session: Any) -> tuple[list[Plan], int]:
    """读全量并逐行裁定（**只读**）。返回 `(plans, member_rows)`。"""
    archives = {
        int(a.id): a
        for a in (
            await session.execute(
                select(Archive).where(
                    Archive.deleted_at.is_(None), Archive.archive_type == PROJECT
                )
            )
        ).scalars()
    }
    instances = {
        int(i.id): i for i in (await session.execute(select(ArchiveFormInstance))).scalars()
    }
    items = list((await session.execute(select(MaintenanceItem))).scalars())

    plans: list[Plan] = []
    rows = (
        await session.execute(
            select(ArchiveFormAttachment).order_by(ArchiveFormAttachment.id)
        )
    ).scalars()
    for att in rows:
        if att.deleted_at is not None:
            continue
        inst = instances.get(int(att.instance_id)) if att.instance_id else None
        item = next(
            (m for m in items if int(m.id) == int(att.maintenance_item_id)), None
        ) if att.maintenance_item_id else None
        owner_id = (
            int(item.archive_id)
            if item is not None
            else (int(inst.archive_id) if inst and inst.archive_id else None)
        )
        if owner_id is None or owner_id not in archives:
            continue  # 不属 §F.D 范围（维护档案 / 任务通道）

        owner = archives[owner_id]
        if item is not None:
            plans.append(
                Plan(
                    att_id=int(att.id),
                    shape=SHAPE_B,
                    action=ACTION_KEEP,
                    target_item_id=int(item.id),
                    archive_no=owner.archive_no,
                    file_name=att.file_name or "",
                )
            )
            continue

        target_id = pick_target_item(
            items, instance_id=att.instance_id, archive_id=owner_id
        )
        plans.append(
            Plan(
                att_id=int(att.id),
                shape=SHAPE_A,
                action=decide(has_material=False, target_item_id=target_id),
                target_item_id=target_id,
                archive_no=owner.archive_no,
                file_name=att.file_name or "",
                extra={
                    "field_key": att.field_key,
                    "instance_id": int(att.instance_id) if att.instance_id else None,
                },
            )
        )

    member_rows = len(
        [
            a
            for a in (
                await session.execute(
                    select(ArchiveMemberAttachment).where(
                        ArchiveMemberAttachment.deleted_at.is_(None)
                    )
                )
            ).scalars()
            if int(a.archive_id) in archives
        ]
    )
    return plans, member_rows


async def apply_plan(factory: Any, plan: Plan) -> tuple[bool, str]:
    """**单行独立事务**：迁移或软删一条形态 A 行（不删物理文件）。"""
    if plan.action == ACTION_KEEP:
        return False, "无需处理（保留只读）"
    async with factory() as session:
        att = await session.get(ArchiveFormAttachment, plan.att_id)
        if att is None:
            return False, "行已不存在"
        if att.deleted_at is not None:
            return False, "已软删（幂等跳过）"
        if att.maintenance_item_id is not None:
            return False, "已是目标形态（幂等跳过）"

        if plan.action == ACTION_MIGRATE:
            target = await session.get(MaintenanceItem, int(plan.target_item_id or 0))
            if target is None:
                return False, "目标材料已不存在"
            if getattr(target, "form_instance_id", None) is None or int(
                target.form_instance_id
            ) != int(att.instance_id or 0):
                return False, "目标材料实例不符（跳过）"
            if getattr(target, "archive_id", None) is None or int(
                target.archive_id
            ) != int(getattr(att, "archive_id", 0) or 0):
                return False, "目标材料档案不符（跳过）"
            att.maintenance_item_id = int(target.id)
            operation = OP_MIGRATE
            new_value = int(target.id)
        else:
            att.deleted_at = dt.datetime.now(tz=dt.UTC)
            operation = OP_SOFT_DELETE
            new_value = None

        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=SCRIPT_USERNAME,
            module=LOG_MODULE,
            operation_type=operation,
            target_type=LOG_TARGET_TYPE,
            target_id=int(att.id),
            target_name=att.file_name or f"attachment#{att.id}",
            detail={
                "archive_no": plan.archive_no,
                "previous_maintenance_item_id": None,
                "new_maintenance_item_id": new_value,
                "soft_deleted": plan.action == ACTION_SOFT_DELETE,
            },
        )
        await session.commit()
        return True, operation


def report(plans: list[Plan], member_rows: int) -> None:
    _rule("A/B · archive_form_attachment（归属 PROJECT 档案的行）")
    for plan in plans:
        target = (
            f"  → material#{plan.target_item_id}" if plan.target_item_id is not None else ""
        )
        print(
            f"  aff#{plan.att_id:<5} {plan.shape:<34} 档案 {plan.archive_no}\n"
            f"          文件={plan.file_name}\n"
            f"          建议处置 = {plan.disposition}{target}"
        )

    _rule("C · archive_member_attachment（归属 PROJECT 档案的行）")
    print(f"  成员维度附件 {member_rows} 行 → 建议处置 = 保留只读（只停用新增入口）")

    _rule("汇总（建议处置计数）")
    for action in (ACTION_MIGRATE, ACTION_SOFT_DELETE, ACTION_KEEP):
        hits = [p for p in plans if p.action == action]
        print(
            f"  {DISPOSITION[action]:<34} {len(hits):>4} 行"
            + (f"  → {[h.att_id for h in hits]}" if hits else "")
        )
    print(f"  {'合计（A/B）':<34} {len(plans):>4} 行")


async def run(*, apply: bool, factory: Any = None) -> int:
    if apply:
        print("=" * 72)
        print("⚠️  --apply 会直接写生产库。执行前必须先 pg_dump 备份（本脚本不代跑）：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-backup-$(date +%Y%m%d%H%M%S).sql")
        print("=" * 72)

    factory = factory or get_session_factory()
    async with factory() as session:
        plans, member_rows = await build_plans(session)
        report(plans, member_rows)
        if not apply:
            # 显式回滚：dry-run 绝不落库
            await session.rollback()

    todo = [p for p in plans if p.action != ACTION_KEEP]
    print()
    if not todo:
        print("无待处理行（形态 A 已清零）。")
        return 0

    if not apply:
        print(f"dry-run 结束（未写库）。待处理：{len(todo)} 行（migrate + soft_delete）。")
        print("核对清单无误后加 --apply 执行（先 pg_dump）。")
        return 0

    written = 0
    failed = 0
    for plan in todo:
        try:
            ok, note = await apply_plan(factory, plan)
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"  aff#{plan.att_id} ✗ 写入失败（该行已回滚）：{type(exc).__name__}: {exc}")
            failed += 1
            continue
        if ok:
            written += 1
            print(f"  aff#{plan.att_id} 已处理（{note}）")
        else:
            failed += 1
            print(f"  aff#{plan.att_id} 跳过：{note}")

    print()
    print(f"已处理：{written} 行；失败/跳过：{failed} 行")
    return 1 if failed else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description=(
            "Phase 92 §F.D / Phase 97 §5.1：项目档案形态 A 附件清理"
            "（能定位材料则回填 maintenance_item_id，否则软删；不删物理文件）"
        )
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--apply", dest="apply", action="store_true", help="写库；执行前必须先 pg_dump 备份")
    parser.set_defaults(apply=False)
    args = parser.parse_args()
    return asyncio.run(run(apply=bool(args.apply)))


if __name__ == "__main__":
    raise SystemExit(main())
