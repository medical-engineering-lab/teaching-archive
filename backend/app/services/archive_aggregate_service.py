"""「汇总教研室档案 → 院系档案」（Phase 273）。

用户原话（院系管理员的 T84 教师奖惩制度材料清单）：

> 删除功能之前增加一个汇总，功能是将教研室填好的档案汇总至院系档案，减少工作量

（问「合并方式」→ 选 **追加到现有内容后面**）

**做什么**：把本院各教研室**同栏目、同学年**的档案内容与文件，合并进**系部级**这份档案：

- 内容：重复表 → 把各教研室的行**接在后面**（院系自己已填的不动）；
  单行表（composite/doc）→ 院系为空时用教研室的填上，非空不动；
- 文件：把各教研室材料上的附件按 `storage_path` 去重后挂到院系档案对应材料上；
- **幂等**：靠**内容去重** —— 源行与目标已有行按 JSON 全等比对（附件按存储路径），
  再点一次不会把同一批行插两遍。

**只合并"填过东西"的材料**：内容为空且没有附件的教研室材料直接跳过（返回 skipped 计数）。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import bad_request, ErrorCode
from app.core.logging import get_logger
from app.models.archive import Archive
from app.models.form import ArchiveFormAttachment, ArchiveFormData, ArchiveFormInstance
from app.models.maintenance import MaintenanceItem
from app.models.enums import ArchiveStatus

logger = get_logger(__name__)

#: 幂等靠**内容去重**，不落标记：
#: 追加前把源行与目标已有行按 JSON 全等比对，已经存在的不再插入；
#: 附件按 `storage_path` 去重。重复点「汇总」不会插两遍。
#: （先前想用 `archive.metadata_json` 记帐，但那个列属于 `archive_file`，`archive` 上是
#:  `config_json`（Phase 69 项目字段级配置），不能拿来做这件事。）


async def _items_of(session: AsyncSession, archive_id: int) -> list[MaintenanceItem]:
    return list(
        (
            await session.scalars(
                select(MaintenanceItem)
                .where(MaintenanceItem.archive_id == archive_id)
                .order_by(MaintenanceItem.id)
            )
        ).all()
    )


async def _content_row(session: AsyncSession, instance_id: int | None) -> ArchiveFormData | None:
    if not instance_id:
        return None
    return (
        await session.scalars(
            select(ArchiveFormData).where(ArchiveFormData.instance_id == int(instance_id))
        )
    ).first()


async def _attachments_of(session: AsyncSession, item_id: int) -> list[ArchiveFormAttachment]:
    return list(
        (
            await session.scalars(
                select(ArchiveFormAttachment).where(
                    ArchiveFormAttachment.maintenance_item_id == item_id,
                    ArchiveFormAttachment.deleted_at.is_(None),
                )
            )
        ).all()
    )


def _row_signature(row: dict) -> str:
    """一行的指纹：按键排序后的 JSON —— 用来判断"这行是不是已经并进来了"。"""
    return json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)


def _rows_of(content: dict | None) -> list[dict]:
    if not isinstance(content, dict):
        return []
    rows = content.get("rows")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


async def _merge_content(
    session: AsyncSession, *, dst: MaintenanceItem, src: MaintenanceItem
) -> int:
    """把源材料的填报内容并进目标材料；返回并入的**行数**（单行表成功并入算 1）。"""
    src_row = await _content_row(session, src.form_instance_id)
    if src_row is None or not isinstance(src_row.content, dict):
        return 0
    src_content = dict(src_row.content)
    src_rows = _rows_of(src_content)
    if not src_content:
        return 0

    dst_row = await _content_row(session, dst.form_instance_id)
    if dst_row is None:
        # 目标没有内容行（实例还没建数据）：直接整份复制
        if dst.form_instance_id:
            session.add(
                ArchiveFormData(
                    instance_id=int(dst.form_instance_id),
                    content=src_content,
                    updated_by=None,
                )
            )
            return max(1, len(src_rows))
        return 0

    dst_content = dict(dst_row.content) if isinstance(dst_row.content, dict) else {}
    if src_rows:
        # 重复表：把源行**去重后**接在后面（院系自己填的留在前面）
        existing = _rows_of(dst_content)
        seen = {_row_signature(row) for row in existing}
        fresh = [row for row in src_rows if _row_signature(row) not in seen]
        if not fresh:
            return 0
        merged = existing + fresh
        src_rows = fresh
        dst_content["rows"] = merged
        dst_row.content = dst_content  # type: ignore[assignment]
        session.add(dst_row)
        flag_modified(dst_row, "content")
        return len(src_rows)

    if dst_content:
        # 单行表且院系已经填过 → 不覆盖
        return 0
    dst_row.content = src_content  # type: ignore[assignment]
    flag_modified(dst_row, "content")
    session.add(dst_row)
    return 1


async def _merge_attachments(
    session: AsyncSession, *, dst: MaintenanceItem, src: MaintenanceItem, uploaded_by: int
) -> int:
    src_rows = await _attachments_of(session, int(src.id))
    if not src_rows:
        return 0
    existing = await _attachments_of(session, int(dst.id))
    seen = {row.storage_path for row in existing}
    copied = 0
    for row in src_rows:
        if row.storage_path in seen:
            continue
        seen.add(row.storage_path)
        session.add(
            ArchiveFormAttachment(
                instance_id=dst.form_instance_id,
                field_key=row.field_key,
                maintenance_item_id=int(dst.id),
                file_name=row.file_name,
                storage_path=row.storage_path,
                file_size=row.file_size,
                uploaded_by=uploaded_by,
            )
        )
        copied += 1
    return copied


async def _source_archives(session: AsyncSession, archive: Archive) -> list[Archive]:
    """本院同栏目、同学年、**其它教研室**的档案（未删除、未撤销）。"""
    rows = (
        await session.scalars(
            select(Archive).where(
                Archive.category_id == archive.category_id,
                Archive.year == archive.year,
                Archive.college_id == archive.college_id,
                Archive.id != archive.id,
                Archive.department_id != archive.department_id,
                Archive.deleted_at.is_(None),
            )
        )
    ).all()
    return [row for row in rows if str(getattr(row, "status", "")) != str(ArchiveStatus.VOID)]


async def aggregate_departments(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
) -> dict[str, Any]:
    """把各教研室同栏目档案汇总进这份院系档案（追加、幂等）。"""
    if int(archive.department_id or 0) != int(archive.college_id or 0):
        raise bad_request(
            "只有院系级档案（归属在学院节点）才能汇总教研室材料",
            ErrorCode.INVALID_PARAMETER,
        )
    if str(getattr(archive, "status", "")) in (
        str(ArchiveStatus.VOID),
        str(ArchiveStatus.ARCHIVED),
    ):
        raise bad_request("已归档 / 已撤销的档案不能再汇总", ErrorCode.INVALID_PARAMETER)

    sources = await _source_archives(session, archive)
    dst_items = await _items_of(session, int(archive.id))

    merged_rows = 0
    merged_files = 0
    merged_archives: list[int] = []
    skipped_archives: list[int] = []

    for source in sources:
        src_items = await _items_of(session, int(source.id))
        touched = False
        for dst in dst_items:
            src = next(
                (item for item in src_items if (item.form_id or None) == (dst.form_id or None)),
                None,
            )
            if src is None:
                continue
            rows = await _merge_content(session, dst=dst, src=src)
            files = await _merge_attachments(
                session, dst=dst, src=src, uploaded_by=int(principal.user_id)
            )
            if rows or files:
                touched = True
                merged_rows += rows
                merged_files += files
        if touched:
            merged_archives.append(int(source.id))
        else:
            skipped_archives.append(int(source.id))

    await session.flush()
    logger.info(
        "aggregate_departments",
        extra={
            "archive_id": int(archive.id),
            "sources": len(sources),
            "merged_archives": merged_archives,
            "rows": merged_rows,
            "files": merged_files,
        },
    )
    return {
        "source_count": len(sources),
        "merged_archives": merged_archives,
        "skipped_archives": skipped_archives,
        "merged_rows": merged_rows,
        "merged_files": merged_files,
    }
