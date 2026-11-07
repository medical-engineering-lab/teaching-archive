"""Phase 101 §B 数据修复：`archive 277` 整档提前提交**绕过 amend 审核**回退。

背景（`docs/phase99-material-draft-delete-and-instance-repair.md` 追加节）：

  - 修复前 `can_submit_maintenance` 只挡 `archived` / `void`，**不挡 `review_kind` 与 `submitted`**；
  - `submit_maintenance_archive` 也只在 `status == archived` 时走幂等分支；
  - 于是「归档后修改中（`review_kind=ARCHIVE_AMEND`）」的档案被整档「提前提交」→
    逐条材料生成 submit 版本 + 归档 PDF，档案**直接被置回 `archived`**，
    绕过了 `amend_approve` / `amend_reject` 审核链 —— 事故档案 **id=277**。

代码闸门已在 Phase 101 §B 收紧（`can_submit_maintenance` / `submit_maintenance_archive`），
本脚本只把**已被绕过的 277** 恢复成「审核中」，让管理员重新走正常审核：

    archive.status            archived  →  submitted
    archive.review_kind       ARCHIVE_AMEND   （**保持不变**）
    archive.review_submitter_id 6             （**保持不变**）

**不改** item / revision / 归档 PDF / 附件 —— 绕过时生成的产物保留原样，
由后续审核（通过 / 退回）按既有链路处置。

安全约束（本脚本刻意做得极窄）：

  - **默认 dry-run**，只打印裁定，绝不写库；
  - `--apply` **只允许 `--archive-id 277`**（其它 id 直接退出码 2，拒绝执行）；
  - 执行前校验：`id == 277`、`status == archived`、`review_kind == ARCHIVE_AMEND`、
    `review_submitter_id == 6`、**无** `amend_approve` / `amend_reject` 审核记录；
  - 任一校验不过 → 拒绝（exit 1），不写库；
  - `status == submitted` → **幂等**（已修复），不重复执行；
  - 只改 `archive.status` 一个字段，并写一条 `operation_log`（`operation_type=repair_amend_bypass`）。

用法（`--apply` 前必须先 `pg_dump` 备份）：

    # dry-run（默认）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_amend_bypass_to_submitted.py
    # 备份后落库（仅 277 允许）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/repair_amend_bypass_to_submitted.py --archive-id 277 --apply

退出码：`0` 待修复/已修复；`1` 校验拒绝；`2` 参数不被允许（非 277 的 `--apply`）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.review import ReviewRecord  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

# --------------------------------------------------------------------------- 常量

TARGET_ARCHIVE_ID = 277
EXPECT_STATUS = "archived"
EXPECT_REVIEW_KIND = "ARCHIVE_AMEND"
EXPECT_SUBMITTER_ID = 6
FIXED_STATUS = "submitted"

# amend 审核的**终局**动作（一旦出现即说明已审过，禁止回退）
AMEND_DECISION_ACTIONS = ("amend_approve", "amend_reject")

ACTION_PENDING = "pending"
ACTION_ALREADY = "already"
ACTION_REFUSE = "refuse"

REPAIR_OPERATION = "repair_amend_bypass"
REPAIR_USERNAME = "system:repair"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "archive"


# --------------------------------------------------------------------------- 纯函数


def compute_changes(archive: Any) -> dict[str, Any]:
    """待写入字段 —— **只有** `status`（`review_kind` / `review_submitter_id` 一律不动）。"""
    return {"status": FIXED_STATUS}


def evaluate(
    archive: Any,
    *,
    has_amend_decision: bool,
    archive_id: int = TARGET_ARCHIVE_ID,
) -> tuple[str, list[str]]:
    """纯函数：裁定该档案的动作与原因。`action ∈ {pending, already, refuse}`。

    判定与写入分离，供单测覆盖 dry-run / apply 两态（脚本本体不做断言）。
    """
    if int(getattr(archive, "id", 0) or 0) != int(archive_id):
        return ACTION_REFUSE, [f"档案 id 必须是 {archive_id}（实际 {getattr(archive, 'id', None)}）"]
    status = str(getattr(archive, "status", ""))
    # 幂等：已经回到 submitted → 不再重复执行（review_kind 仍为 ARCHIVE_AMEND）
    if status == FIXED_STATUS:
        return ACTION_ALREADY, ["已是 submitted（幂等，不重复执行）"]
    if has_amend_decision:
        return ACTION_REFUSE, ["已存在 amend_approve / amend_reject 审核记录（已审过，禁止回退）"]
    if status != EXPECT_STATUS:
        return ACTION_REFUSE, [f"status 必须是 {EXPECT_STATUS}（实际 {status}）"]
    if str(getattr(archive, "review_kind", "") or "") != EXPECT_REVIEW_KIND:
        return ACTION_REFUSE, [
            f"review_kind 必须是 {EXPECT_REVIEW_KIND}（实际 {getattr(archive, 'review_kind', None)}）"
        ]
    if int(getattr(archive, "review_submitter_id", 0) or 0) != EXPECT_SUBMITTER_ID:
        return ACTION_REFUSE, [
            f"review_submitter_id 必须是 {EXPECT_SUBMITTER_ID}"
            f"（实际 {getattr(archive, 'review_submitter_id', None)}）"
        ]
    return ACTION_PENDING, [
        "校验通过 → archive.status=submitted"
        "（不动 review_kind / review_submitter_id / item / revision / PDF / 附件）"
    ]


# --------------------------------------------------------------------------- IO


async def load_target(session: AsyncSession, archive_id: int) -> tuple[Any, bool]:
    """读档案 + 是否存在 amend 终局审核记录（只读）。"""
    archive = await session.get(Archive, int(archive_id))
    if archive is None:
        return None, False
    decided = bool(
        await session.scalar(
            select(func.count())
            .select_from(ReviewRecord)
            .where(
                ReviewRecord.archive_id == int(archive_id),
                ReviewRecord.action.in_(AMEND_DECISION_ACTIONS),
            )
        )
        or 0
    )
    return archive, decided


async def apply_repair(factory: Any, archive_id: int) -> tuple[bool, str]:
    """**单事务**执行修复：校验 → 改 `status` → 写 `operation_log` → commit。"""
    async with factory() as session:
        archive, decided = await load_target(session, archive_id)
        if archive is None:
            return False, f"档案 #{archive_id} 不存在"
        action, notes = evaluate(archive, has_amend_decision=decided, archive_id=archive_id)
        if action != ACTION_PENDING:
            return False, "; ".join(notes)
        before = str(getattr(archive, "status", ""))
        for field, value in compute_changes(archive).items():
            setattr(archive, field, value)
        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=REPAIR_USERNAME,
            module=LOG_MODULE,
            operation_type=REPAIR_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=int(archive_id),
            target_name=f"{getattr(archive, 'archive_no', None)} {getattr(archive, 'name', None)}",
            detail={
                "action": "repair_amend_bypass",
                "from_status": before,
                "to_status": FIXED_STATUS,
                "review_kind": getattr(archive, "review_kind", None),
                "review_submitter_id": getattr(archive, "review_submitter_id", None),
                "untouched": ["maintenance_item", "archive_revision", "archive_file", "attachment"],
            },
        )
        await session.commit()
        return True, "已回退到 submitted（审核链恢复）"


async def run(*, archive_id: int, apply: bool, factory: Any = None) -> int:
    if apply and int(archive_id) != TARGET_ARCHIVE_ID:
        print("=" * 72)
        print(f"✗ --apply 只允许 --archive-id {TARGET_ARCHIVE_ID}（收到 {archive_id}）→ 拒绝执行。")
        print("=" * 72)
        return 2

    if apply:
        print("=" * 72)
        print("⚠️  --apply 会直接写生产库。执行前必须先 pg_dump 备份（本脚本不代跑）：")
        print("    docker compose -f docker-compose.prod.yml exec -T db \\")
        print("      pg_dump -U tams -d tams > tams-backup-$(date +%Y%m%d%H%M%S).sql")
        print("=" * 72)

    factory = factory or get_session_factory()
    async with factory() as session:
        archive, decided = await load_target(session, archive_id)

    if archive is None:
        print(f"✗ 档案 #{archive_id} 不存在 → 无可修复。")
        return 1

    action, notes = evaluate(archive, has_amend_decision=decided, archive_id=archive_id)
    print(f"目标档案：#{archive_id} {getattr(archive, 'archive_no', None)} {getattr(archive, 'name', None)}")
    print(f"  当前 status={getattr(archive, 'status', None)}")
    print(f"  review_kind={getattr(archive, 'review_kind', None)}")
    print(f"  review_submitter_id={getattr(archive, 'review_submitter_id', None)}")
    print(f"  has_amend_decision={decided}")
    print(f"  裁定：{action}")
    for note in notes:
        print(f"    - {note}")

    if action == ACTION_REFUSE:
        print("✗ 校验未通过 → **不写库**。")
        return 1
    if action == ACTION_ALREADY:
        print("✓ 已是目标状态 → 幂等返回，未执行任何写操作。")
        return 0

    if not apply:
        print("dry-run 结束（未写库）。核对无误后加 --apply 执行。")
        return 0

    ok, message = await apply_repair(factory, archive_id)
    print(("✓ " if ok else "✗ ") + message)
    return 0 if ok else 1


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description=(
            "Phase 101 §B：把被整档提前提交绕过的 archive 277 回退到 submitted "
            "（review_kind 保持 ARCHIVE_AMEND）；默认 dry-run，仅 --apply 且 --archive-id 277 才写库"
        )
    )
    parser.add_argument(
        "--archive-id",
        type=int,
        default=TARGET_ARCHIVE_ID,
        help=f"目标档案 id（默认 {TARGET_ARCHIVE_ID}；--apply 只允许该值）",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="真正写库（默认 dry-run 只打印裁定）；执行前必须先 pg_dump 备份",
    )
    args = parser.parse_args()
    return asyncio.run(run(archive_id=args.archive_id, apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
