"""回填维护档案的 series_key / 年度记录状态 / 初始内容版本（Phase 64 迁移方案 B）。

背景：Phase 64 把维护档案从「一个 maintenance_item 一条 archive」改造成
「一条长期逻辑档案（`series_key`）挂多个年度记录（`maintenance_item`），
每个年度挂多个内容版本（`archive_revision`）」。新代码只处理新数据，
**存量数据**需本脚本一次性对齐 —— 见 docs/phase64-maintenance-archive-rework.md §7 方案 B。

本脚本做四件事（幂等，可重复执行）：

1. **补 `series_key` / `lifecycle_status`**：维护档案且 `series_key IS NULL` →
   按 §2.1 口径（学院 + 教研室 + 负责人 + 栏目 + 表）生成键，`lifecycle_status='active'`；
2. **同系列合并（只软删）**：同一 `series_key` 命中多条 archive → 保留一条作主档，
   其余行的 `maintenance_item.archive_id` 改指主档，再把这些多余 archive **软删**
   （`uq_archive_series_key` 是部分唯一索引 `WHERE deleted_at IS NULL`，软删后主档才能拿到键）；
3. **状态归一**：主档下的年度记录：`pending/draft/rejected → draft`、
   `submitted/reviewing/completed/archived/ready → finalized`、`cancelled` 不动；
4. **补初始 revision**：年度记录已有 revision 则跳过；否则用该年度
   `archive_form_data.content` 生成 `v1`（`change_type='save'`，`note='历史数据回填'`）
   + 附件清单快照。**不生成 PDF**（`pdf_version_id` 留空；既有归档 PDF 由历史
   `archive_version` 承担，批量渲染既慢又易失败），后续再次「保存」时自然产生带 PDF 的 `v2`。

**维护档案判据** = `series_key` 非空（新模型）或 `maintenance_item_id` 非空（存量），
与 `archive_service._is_maintenance_series()` 一致；**刻意不用 `archive_type`**
（该列默认值就是 `MAINTENANCE`，会误伤手工上传）。
本脚本不碰项目档案（`archive_type='PROJECT'`）、不碰已软删的行、不物理删任何行与文件。

用法（容器内，先 dry-run 看统计，确认无误再 --apply）：

    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/backfill_archive_revisions.py
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/backfill_archive_revisions.py --apply
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import datetime as dt
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive, ArchiveRevision  # noqa: E402
from app.models.form import ArchiveFormAttachment, ArchiveFormData  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.services.archive_entry_service import build_series_key  # noqa: E402

BACKFILL_NOTE = "历史数据回填"

# 旧口径 → 维护档案新口径（与 archive_entry_service._STATUS_ALIASES 同规则）
_STATUS_NORMALIZE = {
    "pending": "draft",
    "rejected": "draft",
    "submitted": "finalized",
    "reviewing": "finalized",
    "ready": "finalized",
    "completed": "finalized",
    "archived": "finalized",
    # Phase 68：`locked` 已废（维护档案没有锁定）→ 归一为 `finalized`
    "locked": "finalized",
}
# 新口径已是这三个值，其余（历史/项目口径）需归一
_NEW_STATUSES = ("draft", "finalized", "cancelled")


def _is_maintenance_archive(archive: Archive) -> bool:
    """维护档案判据：`series_key` 非空（新）或 `maintenance_item_id` 非空（存量）。"""
    if getattr(archive, "series_key", None):
        return True
    return getattr(archive, "maintenance_item_id", None) is not None


async def _items_of(session: Any, archive: Archive) -> list[MaintenanceItem]:
    """取档案下的年度记录。

    存量数据两条链路都要看：新口径 `item.archive_id`，旧口径 `archive.maintenance_item_id`。
    """
    rows = list(
        (
            await session.scalars(
                select(MaintenanceItem).where(MaintenanceItem.archive_id == int(archive.id))
            )
        ).all()
    )
    if rows:
        return rows
    legacy_id = getattr(archive, "maintenance_item_id", None)
    if legacy_id is not None:
        item = await session.get(MaintenanceItem, int(legacy_id))
        if item is not None:
            return [item]
    return []


def _form_id_of(items: list[MaintenanceItem]) -> int | None:
    for item in items:
        if item.form_id is not None:
            return int(item.form_id)
    return None


def _series_key_for(archive: Archive, items: list[MaintenanceItem]) -> str:
    return build_series_key(
        college_id=int(archive.college_id),
        department_id=int(archive.department_id),
        owner_user_id=int(archive.responsible_user_id),
        category_id=int(archive.category_id or 0),
        form_id=_form_id_of(items),
        year=int(archive.year),
    )


def _normalize_status(raw: Any) -> str:
    value = str(raw or "")
    if value in _NEW_STATUSES:
        return value
    return _STATUS_NORMALIZE.get(value, value)


async def _attachment_manifest(session: Any, instance_id: int | None) -> list[dict[str, Any]]:
    if instance_id is None:
        return []
    rows = list(
        (
            await session.scalars(
                select(ArchiveFormAttachment)
                .where(ArchiveFormAttachment.instance_id == int(instance_id))
                .order_by(ArchiveFormAttachment.id.asc())
            )
        ).all()
    )
    return [
        {
            "attachment_id": int(row.id),
            "field_key": row.field_key,
            "file_name": row.file_name,
            "file_size": int(row.file_size or 0),
            # 不回读存储对象算 sha256（批量 IO 太慢），保留键以便后续补齐
            "sha256": None,
            "deleted": row.deleted_at is not None,
        }
        for row in rows
    ]


async def _current_content(session: Any, instance_id: int | None) -> dict[str, Any]:
    if instance_id is None:
        return {}
    row = (
        await session.execute(
            select(ArchiveFormData).where(ArchiveFormData.instance_id == int(instance_id))
        )
    ).scalar_one_or_none()
    if row is None or not isinstance(row.content, dict):
        return {}
    return copy.deepcopy(row.content)


async def ensure_initial_revision(session: Any, *, item: MaintenanceItem) -> int:
    """年度记录没有 revision 时补一条 v1；已有则跳过（幂等）。返回新建条数。"""
    exists = (
        await session.execute(
            select(ArchiveRevision.id)
            .where(ArchiveRevision.maintenance_item_id == int(item.id))
            .limit(1)
        )
    ).scalar_one_or_none()
    if exists is not None:
        return 0
    revision = ArchiveRevision(
        archive_id=int(item.archive_id),
        maintenance_item_id=int(item.id),
        revision_no=1,
        change_type="save",
        content_json=await _current_content(session, item.form_instance_id),
        attachment_manifest_json=await _attachment_manifest(session, item.form_instance_id),
        created_by=int(item.user_id),
        note=BACKFILL_NOTE,
        created_at=dt.datetime.now(tz=dt.UTC),
    )
    session.add(revision)
    await session.flush()
    return 1


async def backfill(apply: bool) -> dict[str, int]:
    stats = {
        "archives_scanned": 0,
        "series_key_filled": 0,
        "merged_archives_soft_deleted": 0,
        "items_repointed": 0,
        "status_normalized": 0,
        "revisions_created": 0,
        "skipped_no_item": 0,
    }
    factory = get_session_factory()
    async with factory() as session:
        archives = list(
            (
                await session.scalars(
                    select(Archive)
                    .where(Archive.deleted_at.is_(None))
                    .order_by(Archive.id.asc())
                )
            ).all()
        )
        maintenance = [a for a in archives if _is_maintenance_archive(a)]
        stats["archives_scanned"] = len(maintenance)

        # 1) 先按 series_key 分组（键取自现有 series_key，或按 §2.1 口径现算）
        archive_items: dict[int, list[MaintenanceItem]] = {}
        groups: dict[str, list[Archive]] = {}
        for archive in maintenance:
            items = await _items_of(session, archive)
            archive_items[int(archive.id)] = items
            if not items and not archive.series_key:
                # 无年度记录且无键：存量脏数据，不凭空造键，只补 lifecycle
                stats["skipped_no_item"] += 1
                if (archive.lifecycle_status or "") != "active":
                    archive.lifecycle_status = "active"
                continue
            key = archive.series_key or _series_key_for(archive, items)
            groups.setdefault(key, []).append(archive)

        for key, group in groups.items():
            # 主档优先取「已带该 series_key」的行（Phase 64 之后建的，可能已挂 revision），
            # 否则取 id 最小者（group 已按 id 升序）。
            main = next((a for a in group if a.series_key == key), group[0])
            extras = [a for a in group if int(a.id) != int(main.id)]

            combined: list[MaintenanceItem] = list(archive_items.get(int(main.id), []))
            for extra in extras:
                for item in archive_items.get(int(extra.id), []):
                    if int(item.archive_id or 0) != int(main.id):
                        item.archive_id = int(main.id)
                        stats["items_repointed"] += 1
                    combined.append(item)
                # 软删多余档案（不物理删）；先落库，主档才能拿到部分唯一键
                extra.deleted_at = dt.datetime.now(tz=dt.UTC)
                stats["merged_archives_soft_deleted"] += 1
            if extras:
                await session.flush()

            if main.series_key != key:
                main.series_key = key
                stats["series_key_filled"] += 1
            if (main.lifecycle_status or "") != "active":
                main.lifecycle_status = "active"
            await session.flush()

            # 2) 状态归一（主档下的全部年度记录，含刚改指的）
            # 3) 补初始 revision
            for item in combined:
                normalized = _normalize_status(item.status)
                if normalized != str(item.status):
                    item.status = normalized
                    stats["status_normalized"] += 1
            await session.flush()

            for item in combined:
                stats["revisions_created"] += await ensure_initial_revision(session, item=item)

        if apply:
            await session.commit()
        else:
            await session.rollback()
    return stats


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="回填维护档案 series_key / 年度记录状态 / 初始内容版本（Phase 64 方案 B）"
    )
    parser.add_argument("--apply", action="store_true", help="真正写库；缺省只 dry-run")
    args = parser.parse_args()
    stats = await backfill(apply=bool(args.apply))
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] " + ", ".join(f"{k}={v}" for k, v in stats.items()))


if __name__ == "__main__":
    asyncio.run(main())
