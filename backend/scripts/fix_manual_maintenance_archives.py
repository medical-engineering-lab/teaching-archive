"""Phase 92 §B 修正：这 3 条不是「缺 series_key」，是「撞唯一键的重复 / 空档案」。

背景（`docs/phase92-backlog-fix.md` §F.0b / §F.B）：
Phase 92 §A 之前手动上传建的维护档案落到 `archive_type=MAINTENANCE` 且 `series_key IS NULL`。
原脚本的处置是「补 series_key」。**生产库实证否掉了这条路线**：

  - 唯一索引 `uq_archive_series_key` = UNIQUE(series_key) WHERE series_key IS NOT NULL AND deleted_at IS NULL；
  - 键 `MAINT:college=1:department=3:owner=3:category=1:form=0:year=2026` **已被 id=253**
    （`MAINT-253`「维护档案（仅附件）」，archived，**4 条材料**）占用；
  - 待处置 3 条（**items 全 = 0，皆空档案**）：
      `246` owner=4（键不冲突）· `240` owner=3（**与 253 同键**）· `242` owner=3（**与 253 同键**）；
  - 原脚本 `--apply` 给 `240` 补键 → `UniqueViolationError` → 事务整体回滚（**数据零损失**）。

判定：`240` / `242` 与 `253` 同 (学院/教研室/负责人/栏目/表/学年) —— 维护档案的设计就是「同键收敛成一条」，
这 2 条是同一条档案的**早期重复残留**；三条又**全是 0 条材料的空档案** → **处置应为软删，而非补键**。
软删后 `MAINTENANCE + series_key IS NULL + 未删除` 归零 → 即 §F.C 撤兜底的硬前置。

两个模式：
  - `--mode soft-delete`（**默认**）：逐条裁定 —— **有材料的行 refuse 跳过**（绝不删非空档案）；
    撞键 → 软删（重复异物）；其余空档案 → 软删（统一口径）。
  - `--mode backfill`：旧路线（补 `series_key` + `status` + `lifecycle_status`）；
    **撞键的行跳过**（不再让一条冲突拖垮整批），仅适用于键不冲突者（如 `246`）。

软删走**既有删除链**（`archive_repository.soft_delete` + 记 `prev_status` 以便恢复），
并写 `operation_log`（`operation_type=cleanup_dup_maintenance`，可审计）。本脚本**不做硬删**。

用法（`--dry-run` 先看清单，核对无误再 `--apply`；`--apply` 前必须先 `pg_dump` 备份）：

    # 默认 soft-delete（dry-run）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/fix_manual_maintenance_archives.py
    # 备份后落库
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/fix_manual_maintenance_archives.py --apply
    # 旧路线（仅补键；撞键跳过）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/fix_manual_maintenance_archives.py --mode backfill [--apply]

退出码：只要存在被 **refuse/跳过** 的行即返回 `1`（提示「`series_key IS NULL` 尚未归零」），否则 `0`。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.repositories import archive_repository, audit_repository  # noqa: E402
from app.services.archive_entry_service import build_series_key  # noqa: E402

MAINTENANCE = "MAINTENANCE"

TARGET_STATUS = "archived"
TARGET_LIFECYCLE = "active"

MODE_SOFT_DELETE = "soft-delete"
MODE_BACKFILL = "backfill"
MODES = (MODE_SOFT_DELETE, MODE_BACKFILL)

ACTION_SOFT_DELETE = "soft_delete"
ACTION_BACKFILL = "backfill"
ACTION_SKIP = "skip"

CLEANUP_OPERATION = "cleanup_dup_maintenance"
CLEANUP_USERNAME = "system:cleanup"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "archive"

_TAG = {
    ACTION_SOFT_DELETE: "soft-delete",
    ACTION_BACKFILL: "backfill",
    ACTION_SKIP: "refuse",
}


# --------------------------------------------------------------------------- 纯函数


def would_be_series_key(archive: Any) -> str:
    """该行「若补键」会拿到的 `series_key`（MAINT 规则、手动档案无配置表 → `form=0`）。"""
    return build_series_key(
        college_id=int(archive.college_id),
        department_id=int(archive.department_id),
        owner_user_id=int(archive.responsible_user_id),
        category_id=int(archive.category_id),
        form_id=None,
        year=int(archive.year),
    )


def compute_fix(archive: Any) -> dict[str, Any] | None:
    """`backfill` 模式：给定档案行，返回需要写入的字段；无需变更时返回 None。

    判定与写入分离，供单元测试覆盖 dry-run / apply 两态（脚本本体不做断言）。
    """
    if str(getattr(archive, "archive_type", "")) != MAINTENANCE:
        return None
    if getattr(archive, "series_key", None) is not None:
        return None
    fixes: dict[str, Any] = {}
    if str(getattr(archive, "status", "")) != TARGET_STATUS:
        fixes["status"] = TARGET_STATUS
    if str(getattr(archive, "lifecycle_status", "") or "") != TARGET_LIFECYCLE:
        fixes["lifecycle_status"] = TARGET_LIFECYCLE
    fixes["series_key"] = would_be_series_key(archive)
    return fixes


def decide(
    archive: Any,
    *,
    conflict_holder_id: int | None,
    material_count: int,
    mode: str,
) -> tuple[str, str]:
    """纯函数：裁定该行的动作与原因。`action ∈ {soft_delete, backfill, skip}`。

    - 非维护档案 / 已有 `series_key` → skip（不在目标集，防御性兜底）。
    - `backfill`：撞键 → skip（不再让一条冲突拖垮整批）；否则 → backfill。
    - `soft-delete`（默认）：**有材料 → skip（拒绝删非空档案）**；
      撞键 → soft_delete（重复异物）；其余 → soft_delete（空档案，统一口径）。
    """
    if str(getattr(archive, "archive_type", "")) != MAINTENANCE:
        return ACTION_SKIP, "非维护档案"
    if getattr(archive, "series_key", None) is not None:
        return ACTION_SKIP, "已有 series_key"
    if mode == MODE_BACKFILL:
        if conflict_holder_id is not None:
            return (
                ACTION_SKIP,
                f"键已被 #{conflict_holder_id} 占用（backfill 不改；如需删改用 --mode soft-delete）",
            )
        return ACTION_BACKFILL, "键不冲突 → 补 series_key / status / lifecycle"
    if material_count > 0:
        return ACTION_SKIP, f"有 {material_count} 条材料（非空档案，拒绝软删）"
    if conflict_holder_id is not None:
        return ACTION_SOFT_DELETE, f"与 #{conflict_holder_id} 同 key（重复异物）"
    return ACTION_SOFT_DELETE, "空档案（key 不冲突，按口径统一软删）"


@dataclass
class Plan:
    archive_id: int
    archive_no: str
    name: str
    action: str
    reason: str
    series_key: str


# --------------------------------------------------------------------------- IO


async def build_plans(session: AsyncSession, *, mode: str) -> list[Plan]:
    """读全目标行并逐条裁定（只读，不写库）。"""
    rows = (
        await session.scalars(
            select(Archive)
            .where(
                Archive.archive_type == MAINTENANCE,
                Archive.series_key.is_(None),
                Archive.deleted_at.is_(None),
            )
            .order_by(Archive.id)
        )
    ).all()
    plans: list[Plan] = []
    for archive in rows:
        key = would_be_series_key(archive)
        holder = await session.scalar(
            select(Archive.id)
            .where(
                Archive.series_key == key,
                Archive.deleted_at.is_(None),
                Archive.id != archive.id,
            )
            .limit(1)
        )
        material_count = int(
            await session.scalar(
                select(func.count())
                .select_from(MaintenanceItem)
                .where(MaintenanceItem.archive_id == archive.id)
            )
            or 0
        )
        action, reason = decide(
            archive,
            conflict_holder_id=int(holder) if holder is not None else None,
            material_count=material_count,
            mode=mode,
        )
        plans.append(
            Plan(
                archive_id=int(archive.id),
                archive_no=str(archive.archive_no),
                name=str(archive.name),
                action=action,
                reason=reason,
                series_key=key,
            )
        )
    return plans


async def apply_plan(factory: Any, plan: Plan) -> tuple[bool, str]:
    """**单行独立事务**：一条失败/冲突只回滚自己，不影响其它行。"""
    async with factory() as session:
        archive = await session.get(Archive, plan.archive_id)
        if archive is None:
            return False, "行已不存在"
        if archive.deleted_at is not None:
            return False, "已删除（跳过）"
        if archive.series_key is not None:
            return False, "已有 series_key（跳过）"
        now = dt.datetime.now(tz=dt.UTC)
        if plan.action == ACTION_SOFT_DELETE:
            # 记删除前状态，恢复时原样还原（照抄 `archive_service.delete_archive`）。
            if archive.prev_status is None:
                archive.prev_status = str(archive.status)
            await archive_repository.soft_delete(session, archive, when=now)
            await audit_repository.create_operation_log(
                session,
                user_id=None,
                username=CLEANUP_USERNAME,
                module=LOG_MODULE,
                operation_type=CLEANUP_OPERATION,
                target_type=LOG_TARGET_TYPE,
                target_id=int(archive.id),
                target_name=f"{archive.archive_no} {archive.name}",
                detail={
                    "soft_delete": True,
                    "objects_retained": True,
                    "reason": plan.reason,
                    "would_be_series_key": plan.series_key,
                },
            )
        else:  # ACTION_BACKFILL
            for field, value in (compute_fix(archive) or {}).items():
                setattr(archive, field, value)
        await session.commit()
        return True, plan.action


async def run(*, mode: str, apply: bool) -> int:
    if apply:
        print("=" * 72)
        print("⚠️  --apply 会直接写生产库。执行前必须先 pg_dump 备份（本脚本不代跑）：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-backup-$(date +%Y%m%d%H%M%S).sql")
        print("=" * 72)

    factory = get_session_factory()
    async with factory() as session:
        plans = await build_plans(session, mode=mode)

    print(f"模式：{mode}    目标（MAINTENANCE + series_key IS NULL + 未删除）：{len(plans)} 条")
    if not plans:
        print("无待处置行 → **直接满足 §F.C 前置**（`series_key IS NULL` = 0）。")
        return 0

    refused = 0
    written = 0
    for plan in plans:
        print(f"  [{_TAG[plan.action]}] id={plan.archive_id} {plan.archive_no} {plan.name}")
        print(f"    would_be_series_key: {plan.series_key}")
        print(f"    原因: {plan.reason}")
        if plan.action == ACTION_SKIP:
            refused += 1
            continue
        if not apply:
            continue
        try:
            ok, note = await apply_plan(factory, plan)
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            print(f"    ✗ 写入失败（该行已回滚）：{type(exc).__name__}: {exc}")
            refused += 1
            continue
        if ok:
            written += 1
            print("    已写入")
        else:
            refused += 1
            print(f"    跳过：{note}")

    print()
    if apply:
        print(f"已写入：{written} 条；拒绝/跳过：{refused} 条")
    else:
        print(f"dry-run 结束（未写库）。将处置：{len(plans) - refused} 条；拒绝/跳过：{refused} 条")
        print("核对清单无误后加 --apply 执行。")
    if refused:
        print(f"⚠️ 仍有 {refused} 条未处置 → `series_key IS NULL` 尚未归零（§F.C 前置未满足）。")
    return 1 if refused else 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 92 §B：手动上传的存量维护档案处置（软删重复/空档案，或补 series_key）"
    )
    parser.add_argument(
        "--mode",
        choices=MODES,
        default=MODE_SOFT_DELETE,
        help="soft-delete（默认：软删空档案/重复异物，有材料则拒绝）| backfill（旧路线：补 series_key，撞键跳过）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正写库（默认 dry-run 只打印清单）；执行前必须先 pg_dump 备份",
    )
    args = parser.parse_args()
    return asyncio.run(run(mode=args.mode, apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
