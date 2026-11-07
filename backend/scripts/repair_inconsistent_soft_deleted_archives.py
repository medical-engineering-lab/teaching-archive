"""修「已软删除的档案状态仍停在 `submitted`」—— 删除审核通过后没落删除前状态（Phase 204 §A）。

背景（线上档案 284，2026-10-23 审计）：

```text
status       = submitted     ← 错：审核已通过、档案已软删除
review_kind  = 空
deleted_at   = 非空
prev_status  = archived      ← 删除前状态一直留在库里
```

根因：`review_archive()` 的删除通过分支只清 `review_kind` / `review_submitter_id`，
随后直接 `soft_delete()`，`archive.status` 从未改回删除前状态。连带后果是
`_sync_project_items_status()` 按 `submitted` 把材料也同步成了 `submitted`。

服务层已修（Phase 204 §2.2：先落 `prev_status` 再软删）；本脚本修**存量数据**。

判据（写死，四个条件同时成立才修）：

```text
deleted_at   IS NOT NULL      # 确实已软删除
AND status   = 'submitted'    # 状态没落回删除前状态
AND review_kind IS NULL       # 不在审核中（还在审的交给审核流程，脚本不碰）
AND prev_status IS NOT NULL   # 有据可依，否则不猜
```

写入口径（写死）：

- **默认 dry-run**，只打印 `id / status / prev_status / deleted_at`；`--write` 才落库；
- `--write` 必须同时给 `--backup <路径>`，否则直接拒绝执行（退出码 2）；
- 只改 `archive.status`，**不动 `deleted_at`**（它本来就该是删除态）、**动 `prev_status`**
  会破坏「恢复」能力，所以也不清；
- 不改材料 / 文件 / 版本 / 维护配置 —— 材料状态漂移由后续同步或 Phase 203 的修数据覆盖；
- 逐行独立事务：一行失败只回滚该行；
- 每行写 `operation_log`（`soft_deleted_archive_status_repaired`，含 before/after 与 backup）。

用法：

```text
# 1) 先只读核对（建议先用 --archive-id 限定到已知那条）
python scripts/repair_inconsistent_soft_deleted_archives.py --dry-run --archive-id 284

# 2) 再落库（--backup 只登记路径，pg_dump 要自己先跑）
python scripts/repair_inconsistent_soft_deleted_archives.py --write \\
  --archive-id 284 --backup /root/tams-pre-phase204.dump
```

验收 SQL（必须为 0）：

```sql
SELECT count(*) FROM archive
WHERE deleted_at IS NOT NULL
  AND status = 'submitted'
  AND review_kind IS NULL
  AND prev_status IS NOT NULL;
```

退出码：dry-run 恒 `0`；`--write` 存在失败行 → `1`；缺 `--backup` → `2`。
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
from app.models.archive import Archive  # noqa: E402
from app.models.enums import ArchiveStatus  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

ACTION_REPAIR = "repair"
ACTION_SKIP = "skip"

STUCK_STATUS = str(ArchiveStatus.SUBMITTED)

REPAIR_OPERATION = "soft_deleted_archive_status_repaired"
REPAIR_USERNAME = "system:repair-soft-deleted-status"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "archive"

MANIFEST_DEFAULT_NAME = "repair_inconsistent_soft_deleted_archives.json"


# --------------------------------------------------------------------------- 纯函数


def decide(
    *,
    status: str,
    prev_status: str | None,
    review_kind: str | None,
    deleted_at: Any,
) -> tuple[str, str]:
    """纯函数：`(action, reason)`。四个条件全成立才 `repair`。"""
    if deleted_at is None:
        return ACTION_SKIP, "未删除（deleted_at 为空）"
    if str(status) != STUCK_STATUS:
        return ACTION_SKIP, f"状态是 {status}，不是 {STUCK_STATUS}"
    if review_kind:
        return ACTION_SKIP, f"仍在审核（review_kind={review_kind}），交给审核流程"
    if not prev_status:
        return ACTION_SKIP, "prev_status 为空，无据可依（不猜）"
    return ACTION_REPAIR, f"{status} → {prev_status}（deleted_at 保持非空）"


@dataclass
class Plan:
    archive_id: int
    archive_no: str
    status: str
    prev_status: str | None
    new_status: str
    action: str
    reason: str


def manifest_rows(plans: list[Plan]) -> list[dict[str, Any]]:
    return [
        {
            "archive_id": p.archive_id,
            "archive_no": p.archive_no,
            "status": p.status,
            "prev_status": p.prev_status,
            "new_status": p.new_status,
            "action": p.action,
            "reason": p.reason,
        }
        for p in plans
    ]


def write_manifest(plans: list[Plan], path: str | Path) -> str:
    target = Path(path)
    payload = {
        "stuck_status": STUCK_STATUS,
        "count": len(plans),
        "repair": len([p for p in plans if p.action == ACTION_REPAIR]),
        "skip": len([p for p in plans if p.action == ACTION_SKIP]),
        "rows": manifest_rows(plans),
    }
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return str(target)


def _base_where() -> list[Any]:
    return [
        Archive.deleted_at.is_not(None),
        Archive.status == STUCK_STATUS,
        Archive.review_kind.is_(None),
        Archive.prev_status.is_not(None),
    ]


# --------------------------------------------------------------------------- IO


async def build_plans(session: Any, archive_ids: list[int] | None = None) -> list[Plan]:  # noqa: ANN401
    """只读盘点：已软删除、却仍停在 `submitted`、且留有 `prev_status` 的档案。"""
    stmt = select(Archive).where(*_base_where())
    if archive_ids:
        stmt = stmt.where(Archive.id.in_([int(i) for i in archive_ids]))
    rows = list((await session.execute(stmt.order_by(Archive.id))).scalars().all())

    plans: list[Plan] = []
    for archive in rows:
        prev_status = getattr(archive, "prev_status", None)
        action, reason = decide(
            status=str(archive.status),
            prev_status=prev_status,
            review_kind=getattr(archive, "review_kind", None),
            deleted_at=getattr(archive, "deleted_at", None),
        )
        plans.append(
            Plan(
                archive_id=int(archive.id),
                archive_no=str(getattr(archive, "archive_no", "") or ""),
                status=str(archive.status),
                prev_status=str(prev_status) if prev_status else None,
                new_status=str(prev_status) if prev_status else str(archive.status),
                action=action,
                reason=reason,
            )
        )
    return plans


async def residual_count(session: Any) -> int:  # noqa: ANN401
    """验收 SQL 的等价计数（修完必须为 0）。"""
    return int(
        await session.scalar(select(func.count()).select_from(Archive).where(*_base_where()))
        or 0
    )


async def apply_plan(
    factory: Any,  # noqa: ANN401
    plan: Plan,
    *,
    backup: str,
) -> tuple[bool, str]:
    """**单行独立事务**：复查后只改 `status`，`deleted_at` / `prev_status` 一律不动。"""
    if plan.action != ACTION_REPAIR:
        return False, f"该行分类是 {plan.action}，不允许自动写入"
    async with factory() as session:
        archive = await session.get(Archive, plan.archive_id)
        if archive is None:
            return False, "行已不存在"
        # 复查（并发下别人可能已经修过 / 恢复了 / 又被提交了）
        if getattr(archive, "deleted_at", None) is None:
            return False, "档案已不是删除态（幂等跳过）"
        if str(archive.status) != STUCK_STATUS:
            return False, f"状态已为 {archive.status}（幂等跳过）"
        if getattr(archive, "review_kind", None):
            return False, f"文件又在审核中（review_kind={archive.review_kind}），跳过"
        prev_status = getattr(archive, "prev_status", None)
        if not prev_status:
            return False, "prev_status 已被清空，跳过"
        previous = str(archive.status)
        archive.status = str(prev_status)
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=REPAIR_USERNAME,
            module=LOG_MODULE,
            operation_type=REPAIR_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(archive.id),
            target_name=f"{getattr(archive, 'archive_no', '')} {getattr(archive, 'name', '')}".strip(),
            detail={
                "archive_id": int(archive.id),
                "archive_no": str(getattr(archive, "archive_no", "") or ""),
                "previous_status": previous,
                "new_status": str(prev_status),
                "deleted_at": str(getattr(archive, "deleted_at", "") or ""),
                "deleted_at_kept": True,
                "prev_status_kept": True,
                "backup": backup,
                "reason": plan.reason,
            },
        )
        await session.commit()
        return True, f"{previous} → {prev_status}"


async def run(  # noqa: ANN401
    *,
    apply: bool,
    backup: str | None = None,
    archive_ids: list[int] | None = None,
    factory: Any = None,
    manifest: str | None = None,
) -> int:
    if apply:
        print("=" * 72)
        print("⚠️  --write 会直接写库。请确认已完成备份：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-pre-phase204-$(date +%Y%m%d%H%M%S).dump")
        print(f"    本次登记的备份路径：{backup}")
        print("=" * 72)
    else:
        print("（dry-run：只打印，不写库）")

    factory = factory or get_session_factory()
    async with factory() as session:
        plans = await build_plans(session, archive_ids)
        before = await residual_count(session)
        await session.rollback()  # dry-run 绝不落库
    scope = f"限定 id={archive_ids}" if archive_ids else "全库"
    print(f"目标集（{scope}）：{len(plans)} 条")
    print(f"验收 SQL 当前计数：{before}")
    print(
        f"已导出清单：{write_manifest(plans, manifest or MANIFEST_DEFAULT_NAME)}（{len(plans)} 行）"
    )
    if not plans:
        print("无待修复行 → 目标集已归零。")
        return 0

    fixed = 0
    skipped = 0
    failed = 0
    for plan in plans:
        print(
            f"  [{plan.action}] archive={plan.archive_id}({plan.archive_no})"
            f" status={plan.status} prev_status={plan.prev_status}"
        )
        print(f"    原因: {plan.reason}")
        if plan.action != ACTION_REPAIR:
            skipped += 1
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
        print(f"已修复：{fixed} 条；跳过：{skipped} 条；失败：{failed} 条")
        async with factory() as session:
            after = await residual_count(session)
            await session.rollback()
        print(f"验收 SQL 修复后计数：{after}（目标 0）")
    else:
        print(f"dry-run 结束（未写库）。将修复：{fixed} 条；跳过：{skipped} 条。")
        print("核对清单无误后加 --write --backup <备份路径> 执行。")
    return 1 if failed else 0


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
        description="Phase 204 §A：修「已软删除却仍停在 submitted」的档案状态（默认 dry-run）"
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
        help="限定档案 id，可重复或逗号分隔（如 --archive-id 284）",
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
            manifest=args.manifest,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
