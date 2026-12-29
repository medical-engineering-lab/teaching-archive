"""「复制上一年档案」（Phase 266）。

用户原话（截图是 T44 教学秩序检查制度的材料清单）：

> 在操作中增加一个复制上一年档案，功能是把上一年档案复制为当期档案，避免重复工作

（问「按整档还是单行」→ 选 **整档一次性复制**）

**目标**：把**上一年度同一栏目**的档案材料内容 / 文件，补进当前档案里**还空着**的材料，
让老师不必把去年填过的东西再填一遍。

匹配口径：

- 上一年度档案 = 同 `category_id` + 同 `department_id` + `year = 当前年 - 1`、未删除；
  多条时**优先同负责人**，再取最新；
- 材料按 `form_id` 配对（`None` 配 `None`，即上传类配上传类）；
- **只补空材料**：当前材料已有内容 / 已有附件 → 跳过（不覆盖，绝不拿旧数据冲掉新填的）；
- 上传类材料没有附件时，用上一年档案**最新版本的文件**补（引用同一份存储对象，不复制字节）。

写库只新增两样东西：`archive_form_data`（内容）与 `archive_form_attachment`（佐证 / 正文文件）。
不新建材料、不改材料状态、不碰 `archive_version`。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import not_found
from app.core.logging import get_logger
from app.models.archive import Archive, ArchiveFile, ArchiveVersion
from app.models.form import ArchiveFormAttachment, ArchiveFormData, ArchiveFormInstance
from app.models.maintenance import MaintenanceItem
from app.services.form_attachment_service import GENERAL_ATTACHMENT_KEY

logger = get_logger(__name__)


async def _previous_year_archive(session: AsyncSession, archive: Archive) -> Archive | None:
    """上一年度同一栏目 + 同一教研室的档案（优先同负责人，其次最新那条）。"""
    rows = (
        await session.scalars(
            select(Archive).where(
                Archive.category_id == archive.category_id,
                Archive.department_id == archive.department_id,
                Archive.year == int(archive.year) - 1,
                Archive.deleted_at.is_(None),
                Archive.id != archive.id,
            )
        )
    ).all()
    if not rows:
        return None
    rows.sort(
        key=lambda row: (
            int(getattr(row, "responsible_user_id", 0) or 0) == int(getattr(archive, "responsible_user_id", 0) or 0),
            int(row.id),
        ),
        reverse=True,
    )
    return rows[0]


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


async def _content_of(session: AsyncSession, instance_id: int | None) -> dict | None:
    if not instance_id:
        return None
    row = (
        await session.scalars(
            select(ArchiveFormData).where(ArchiveFormData.instance_id == int(instance_id))
        )
    ).first()
    return dict(row.content) if row is not None and isinstance(row.content, dict) else None


async def _item_has_data(session: AsyncSession, item: MaintenanceItem) -> bool:
    """这一份材料是不是"已经有东西了"（有内容或有附件）→ 有就跳过。"""
    if await _attachments_of(session, int(item.id)):
        return True
    content = await _content_of(session, item.form_instance_id)
    return bool(content)


async def _copy_content(
    session: AsyncSession, *, src: MaintenanceItem, dst: MaintenanceItem, principal: Principal
) -> bool:
    """把上一年的填报内容写进当前实例（只在当前没有内容时）。"""
    if not src.form_instance_id or not dst.form_instance_id:
        return False
    content = await _content_of(session, src.form_instance_id)
    if not content:
        return False
    instance = await session.get(ArchiveFormInstance, int(dst.form_instance_id))
    if instance is None:
        return False
    existing = (
        await session.scalars(
            select(ArchiveFormData).where(ArchiveFormData.instance_id == int(instance.id))
        )
    ).first()
    if existing is not None:
        if isinstance(existing.content, dict) and existing.content:
            return False
        existing.content = content  # type: ignore[assignment]
        existing.updated_by = principal.user_id
        session.add(existing)
        return True
    session.add(
        ArchiveFormData(instance_id=int(instance.id), content=content, updated_by=principal.user_id)
    )
    return True


async def _copy_attachments(
    session: AsyncSession, *, src: MaintenanceItem, dst: MaintenanceItem, principal: Principal
) -> int:
    """复制附件行（引用同一份存储对象，不复制字节）。"""
    rows = await _attachments_of(session, int(src.id))
    copied = 0
    for row in rows:
        session.add(
            ArchiveFormAttachment(
                instance_id=dst.form_instance_id,
                field_key=row.field_key,
                maintenance_item_id=int(dst.id),
                file_name=row.file_name,
                storage_path=row.storage_path,
                file_size=row.file_size,
                uploaded_by=principal.user_id,
            )
        )
        copied += 1
    return copied


async def _copy_version_file_to_upload_item(
    session: AsyncSession, *, prev: Archive, dst: MaintenanceItem, principal: Principal
) -> int:
    """上传类材料：用上一年档案**最新版本的文件**补一条附件。"""
    if dst.form_id is not None:
        return 0
    version = (
        await session.scalars(
            select(ArchiveVersion)
            .where(ArchiveVersion.archive_id == int(prev.id), ArchiveVersion.deleted_at.is_(None))
            .order_by(ArchiveVersion.version_no.desc())
            .limit(1)
        )
    ).first()
    if version is None:
        return 0
    file_row = await session.get(ArchiveFile, int(version.file_id))
    if file_row is None:
        return 0
    session.add(
        ArchiveFormAttachment(
            instance_id=None,
            # ⚠️ `field_key` 是 NOT NULL：上传类（无表）材料的正文用全站的通用键，
            # 传 None 会直接撞约束 → 前端只看到「数据约束冲突」（踩过）
            field_key=GENERAL_ATTACHMENT_KEY,
            maintenance_item_id=int(dst.id),
            file_name=version.file_name,
            storage_path=file_row.storage_path,
            file_size=int(version.file_size),
            uploaded_by=principal.user_id,
        )
    )
    return 1


async def copy_previous_year(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把上一年度同栏目档案的内容 / 文件补进当前档案（只补空材料）。"""
    prev = await _previous_year_archive(session, archive)
    if prev is None:
        raise not_found(
            f"没有找到 {int(archive.year) - 1} 学年同一栏目的档案，无法复制",
        )

    current_items = await _items_of(session, int(archive.id))
    prev_items = await _items_of(session, int(prev.id))
    used: set[int] = set()

    copied_items = 0
    copied_contents = 0
    copied_attachments = 0
    skipped = 0

    for dst in current_items:
        if await _item_has_data(session, dst):
            skipped += 1
            continue
        # 按 form_id 配对（None = 上传类）；同 form 只用一次
        src = next(
            (
                item
                for item in prev_items
                if int(item.id) not in used
                and (item.form_id or None) == (dst.form_id or None)
            ),
            None,
        )
        if src is None:
            # 上传类兜底：上一年档案本身有文件（archive_version）也能补
            added = await _copy_version_file_to_upload_item(
                session, prev=prev, dst=dst, principal=principal
            )
            if added:
                copied_items += 1
                copied_attachments += added
            else:
                skipped += 1
            continue
        used.add(int(src.id))
        content_copied = await _copy_content(session, src=src, dst=dst, principal=principal)
        attach_copied = await _copy_attachments(session, src=src, dst=dst, principal=principal)
        if not content_copied and not attach_copied:
            # 上一年的那份也是空的 → 补不到东西，按跳过算
            skipped += 1
            continue
        copied_items += 1
        copied_contents += 1 if content_copied else 0
        copied_attachments += attach_copied

    await session.flush()
    logger.info(
        "copy_previous_year",
        extra={
            "archive_id": int(archive.id),
            "source_archive_id": int(prev.id),
            "items": copied_items,
            "contents": copied_contents,
            "attachments": copied_attachments,
            "skipped": skipped,
        },
    )
    return {
        "source_archive_id": int(prev.id),
        "source_year": int(prev.year),
        "source_archive_no": prev.archive_no,
        "copied_items": copied_items,
        "copied_contents": copied_contents,
        "copied_attachments": copied_attachments,
        "skipped_items": skipped,
    }
