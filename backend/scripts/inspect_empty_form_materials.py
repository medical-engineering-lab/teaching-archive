"""Phase 107 §五：**空表格材料**只读调查（不写任何数据）。

## 什么是「空表格材料」

`maintenance_item` 满足全部三条：

1. `form_id IS NOT NULL`（**表格材料**，不是仅附件型）；
2. **没有任何** `archive_revision`（`revision_count = 0` → 从未保存过内容）；
3. **没有任何**未软删的 `archive_form_attachment`（也没挂过附件）。

这类材料会**阻塞整档「提前提交」**：`maintenance_submit_precheck` 要求「每份表格材料
都 ≥1 条内容版本」，因此它们就是 `missing_revision_ids` 的来源
（Phase 107 起详情会下发 `submit_maintenance_blocked_reason` + `submit_maintenance_missing_entry_ids`）。

## 本脚本只读

- **不写库**：无 `--apply`、无 `INSERT` / `UPDATE` / `DELETE`，结束前显式 `rollback()`；
- **绝不把 ORM 实例带出会话**：`collect()` 在会话内就把行投影成**纯值字典**。
  `rollback()` 会**过期**所有实例，会话关闭后再读属性必然
  `DetachedInstanceError` —— 这正是本脚本初版崩掉的根因（假会话单测掩盖了它）；
- 按档案聚合打印，并区分 **active（真会阻塞）** 与 **cancelled（已作废，不参与前置）**；
- 支持 `--archive-id` 只看单个档案（例如生产档案 **518**）。

用法：

    # 全量报告
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/inspect_empty_form_materials.py
    # 只看某个档案（如 518 的材料 #769）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/inspect_empty_form_materials.py --archive-id 518

退出码：恒 `0`（纯报告）。清理**不在本脚本职责内** —— 如需清理，按 Phase 103
`retire_empty_series_material.py` 的范式（默认 dry-run / `--apply` 才写 / 只处理
`draft`·`rejected` / 不碰 `archived`·`void` / 必写审计）另开一轮。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive, ArchiveRevision  # noqa: E402
from app.models.form import ArchiveFormAttachment  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402

CANCELLED = "cancelled"


def empty_form_material_stmt(archive_id: int | None = None) -> Any:
    """**空表格材料**查询（只读）：表格材料 + 0 版本 + 0 未软删附件。"""
    stmt = select(MaintenanceItem).where(
        MaintenanceItem.form_id.is_not(None),
        ~select(ArchiveRevision.id)
        .where(ArchiveRevision.maintenance_item_id == MaintenanceItem.id)
        .exists(),
        ~select(ArchiveFormAttachment.id)
        .where(
            ArchiveFormAttachment.maintenance_item_id == MaintenanceItem.id,
            ArchiveFormAttachment.deleted_at.is_(None),
        )
        .exists(),
    )
    if archive_id is not None:
        stmt = stmt.where(MaintenanceItem.archive_id == int(archive_id))
    return stmt.order_by(MaintenanceItem.archive_id.asc(), MaintenanceItem.id.asc())


def item_view(item: Any) -> dict[str, Any]:
    """把 `MaintenanceItem` ORM 行投影成**纯值字典**（会话内调用）。

    投影后即可安全地在会话外读取：`rollback()` / `close()` 只影响 ORM 实例，
    与普通 `dict` 无关。
    """
    status = getattr(item, "status", None)
    archive_id = getattr(item, "archive_id", None)
    return {
        "id": int(item.id),
        "archive_id": int(archive_id) if archive_id is not None else None,
        "user_id": getattr(item, "user_id", None),
        "year": getattr(item, "year", None),
        "term": getattr(item, "term", None),
        "status": None if status is None else str(status),
        "title": getattr(item, "title", None),
        "entry_no": getattr(item, "entry_no", None),
        "created_at": getattr(item, "created_at", None),
    }


def archive_view(archive: Any) -> dict[str, Any]:
    """把 `Archive` ORM 行投影成**纯值字典**（会话内调用）。"""
    return {
        "archive_no": getattr(archive, "archive_no", None),
        "name": getattr(archive, "name", None),
        "archive_type": getattr(archive, "archive_type", None),
        "status": getattr(archive, "status", None),
    }


def split_by_status(
    items: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """按是否作废切分 —— `cancelled` 不参与提交前置，故单独报告。"""
    active = [i for i in items if i.get("status") != CANCELLED]
    retired = [i for i in items if i.get("status") == CANCELLED]
    return active, retired


async def collect(
    session: AsyncSession, *, archive_id: int | None
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    """读出空表格材料 + 其所属档案（**全部只读**）。

    ⚠️ 返回值是**纯值字典**而非 ORM 实例 —— 见模块 docstring：
    `run()` 会在会话内 `rollback()`（只读保证），过期实例一旦离开会话就不可读。
    """
    rows = (await session.scalars(empty_form_material_stmt(archive_id))).all()
    items = [item_view(row) for row in rows]
    archive_ids = sorted({i["archive_id"] for i in items if i["archive_id"] is not None})
    archives: dict[int, dict[str, Any]] = {}
    if archive_ids:
        arows = (await session.scalars(select(Archive).where(Archive.id.in_(archive_ids)))).all()
        archives = {int(a.id): archive_view(a) for a in arows}
    return items, archives


def _line(item: dict[str, Any], *, prefix: str) -> str:
    return (
        f"  - {prefix} #{item['id']}"
        f"  user_id={item.get('user_id')}"
        f"  year={item.get('year')} term={item.get('term')}"
        f"  status={item.get('status')}"
        f"  title={item.get('title')!r}"
        f"  entry_no={item.get('entry_no')!r}"
        f"  created_at={item.get('created_at')}"
    )


def render(
    items: list[dict[str, Any]],
    archives: dict[int, dict[str, Any]],
    *,
    archive_id: int | None,
) -> None:
    scope = f"archive #{archive_id}" if archive_id is not None else "全部档案"
    print("=" * 78)
    print("空表格材料调查（只读报告，不写任何数据）")
    print(f"范围：{scope}")
    print("=" * 78)
    active, retired = split_by_status(items)
    if not items:
        print("未发现空表格材料 —— 没有「表格材料 + 0 版本 + 0 附件」的行。")
        return

    by_archive: dict[int, list[dict[str, Any]]] = {}
    for item in items:
        by_archive.setdefault(int(item["archive_id"] or 0), []).append(item)

    for aid in sorted(by_archive):
        archive = archives.get(aid)
        if archive is not None:
            head = (
                f"archive {aid}（{archive.get('archive_no') or '—'} "
                f"{archive.get('name') or '—'} / {archive.get('archive_type') or '—'}"
                f" / {archive.get('status') or '—'}）"
            )
        else:
            head = f"archive {aid}（档案行缺失 / 已删除）"
        print(head)
        sub_active, sub_retired = split_by_status(by_archive[aid])
        for item in sub_active:
            print(_line(item, prefix="阻塞中(active)"))
        for item in sub_retired:
            print(_line(item, prefix="已作废(cancelled，不阻塞)"))
        if not sub_active and sub_retired:
            print("    （该档案下的空表格材料全部已作废，不影响整档提交）")

    print("-" * 78)
    print(f"合计：{len(items)} 份空表格材料 —— active {len(active)} 份 / cancelled {len(retired)} 份")
    print(
        "提示：active 的那些就是整档「提前提交」被拦的原因"
        "（详情会下发 submit_maintenance_blocked_reason）。"
    )
    print("本脚本**未写库**；如需清理请另开一轮（dry-run 先行 + 审计）。")


async def run(*, archive_id: int | None, factory: Any = None) -> int:
    factory = factory or get_session_factory()
    async with factory() as session:
        items, archives = await collect(session, archive_id=archive_id)
        # 显式回滚：本脚本只读，确保绝不落任何事务
        await session.rollback()
    render(items, archives, archive_id=archive_id)
    return 0


def main() -> int:  # noqa: ANN201
    parser = argparse.ArgumentParser(
        description="Phase 107：空表格材料只读调查（不写库；无 --apply）"
    )
    parser.add_argument(
        "--archive-id",
        type=int,
        default=None,
        help="只看某个档案（例如 518）；缺省 = 全量",
    )
    args = parser.parse_args()
    return asyncio.run(run(archive_id=args.archive_id))


if __name__ == "__main__":
    raise SystemExit(main())