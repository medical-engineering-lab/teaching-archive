"""档案文件与版本仓储：只做数据访问，不做权限与业务决策。"""

from __future__ import annotations

import datetime as dt
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.archive import Archive, ArchiveFile, ArchiveVersion


def _rowcount(result: Any) -> int:
    """DML 影响行数：把 AsyncSession.execute 的 Result 收窄为 CursorResult。"""
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def create_file(session: AsyncSession, **fields: Any) -> ArchiveFile:
    record = ArchiveFile(**fields)
    session.add(record)
    await session.flush()
    return record


async def create_version(session: AsyncSession, **fields: Any) -> ArchiveVersion:
    record = ArchiveVersion(**fields)
    session.add(record)
    await session.flush()
    return record


async def get_version(
    session: AsyncSession, version_id: int, *, include_deleted: bool = False
) -> ArchiveVersion | None:
    stmt = select(ArchiveVersion).where(ArchiveVersion.id == version_id)
    if not include_deleted:
        stmt = stmt.where(ArchiveVersion.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_file(
    session: AsyncSession, file_id: int, *, include_deleted: bool = True
) -> ArchiveFile | None:
    stmt = select(ArchiveFile).where(ArchiveFile.id == file_id)
    if not include_deleted:
        stmt = stmt.where(ArchiveFile.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def version_by_file(session: AsyncSession, file_id: int) -> ArchiveVersion | None:
    """找到引用该原始文件的版本（转换需要回写 `pdf_file_id`）。"""
    stmt = (
        select(ArchiveVersion)
        .where(ArchiveVersion.file_id == file_id, ArchiveVersion.deleted_at.is_(None))
        .order_by(ArchiveVersion.id.desc())
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def archive_id_for_file(session: AsyncSession, file_id: int) -> int | None:
    """由文件反查所属档案：既覆盖原始文件，也覆盖 PDF 派生文件。"""
    stmt = (
        select(ArchiveVersion.archive_id)
        .where(
            (ArchiveVersion.file_id == file_id) | (ArchiveVersion.pdf_file_id == file_id),
            ArchiveVersion.deleted_at.is_(None),
        )
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def find_successful_pdf(
    session: AsyncSession, source_file_id: int
) -> ArchiveFile | None:
    """同源已成功转换的 PDF；用于幂等键 `file_id + target_format + source_sha256`。"""
    stmt = (
        select(ArchiveFile)
        .where(
            ArchiveFile.source_file_id == source_file_id,
            ArchiveFile.file_kind == "pdf",
            ArchiveFile.conversion_status == "success",
            ArchiveFile.deleted_at.is_(None),
        )
        .order_by(ArchiveFile.id.desc())
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def list_dispatch_candidates(
    session: AsyncSession, *, limit: int = 200
) -> list[ArchiveFile]:
    """待投递/可重试的转换候选：`pending`，或达到重试条件前的 `failed`。"""
    stmt = (
        select(ArchiveFile)
        .where(
            ArchiveFile.deleted_at.is_(None),
            ArchiveFile.conversion_status.in_(("pending", "failed")),
            ArchiveFile.file_kind == "original",
        )
        .order_by(ArchiveFile.id.asc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_processing_files(session: AsyncSession, *, limit: int = 200) -> list[ArchiveFile]:
    """处于 `processing` 的文件，用于超时回收。"""
    stmt = (
        select(ArchiveFile)
        .where(ArchiveFile.conversion_status == "processing", ArchiveFile.deleted_at.is_(None))
        .order_by(ArchiveFile.id.asc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def list_versions(
    session: AsyncSession, archive_id: int, *, include_deleted: bool = False
) -> list[ArchiveVersion]:
    stmt = select(ArchiveVersion).where(ArchiveVersion.archive_id == archive_id)
    if not include_deleted:
        stmt = stmt.where(ArchiveVersion.deleted_at.is_(None))
    stmt = stmt.order_by(ArchiveVersion.version_no.desc())
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def max_version_no(session: AsyncSession, archive_id: int) -> int:
    stmt = select(func.max(ArchiveVersion.version_no)).where(
        ArchiveVersion.archive_id == archive_id
    )
    return int(await session.scalar(stmt) or 0)


async def files_by_ids(session: AsyncSession, file_ids: list[int]) -> dict[int, ArchiveFile]:
    valid = [fid for fid in file_ids if fid]
    if not valid:
        return {}
    stmt = select(ArchiveFile).where(ArchiveFile.id.in_(valid))
    result = await session.execute(stmt)
    return {record.id: record for record in result.scalars().all()}


async def conversion_status_by_archives(
    session: AsyncSession, archive_ids: list[int]
) -> dict[int, str | None]:
    """批量取「当前版本的转换状态」（Phase 23 A4）：一次查询，避免列表 N+1。

    通过 `archive.current_version_id → archive_file_version → archive_file` 装配；
    无当前版本或无文件记录的档案不出现在结果里（前端按 null 显示「—」）。
    """
    valid = [aid for aid in archive_ids if aid]
    if not valid:
        return {}
    stmt = (
        select(Archive.id, ArchiveFile.conversion_status)
        .join(ArchiveVersion, ArchiveVersion.id == Archive.current_version_id)
        .join(ArchiveFile, ArchiveFile.id == ArchiveVersion.file_id)
        .where(Archive.id.in_(valid))
    )
    result = await session.execute(stmt)
    return {int(row[0]): (str(row[1]) if row[1] is not None else None) for row in result.all()}


async def existing_storage_paths(session: AsyncSession, object_keys: list[str]) -> set[str]:
    """返回仍被任何 `archive_file` 记录引用（含已软删除记录）的对象键。

    孤儿清理用它做「保护集」：只要是某个文件记录引用过的对象就不删，
    避免把软删除档案仍在保留期的对象误判为孤儿。
    """
    if not object_keys:
        return set()
    stmt = select(ArchiveFile.storage_path).where(
        ArchiveFile.storage_path.in_(object_keys)
    )
    result = await session.execute(stmt)
    return {row[0] for row in result.all()}


async def find_duplicate_source(
    session: AsyncSession, sha256: str
) -> tuple[ArchiveFile, int, str] | None:
    """按 SHA-256 查既有未删除文件，返回 (文件记录, 档案 ID, 档案编号)。

    仅用于**去重提示**：首版不共享对象、不做引用计数，命中也不阻断上传。
    """
    from app.models.archive import Archive

    stmt = (
        select(ArchiveFile, Archive.id, Archive.archive_no)
        .join(ArchiveVersion, ArchiveVersion.file_id == ArchiveFile.id)
        .join(Archive, Archive.id == ArchiveVersion.archive_id)
        .where(
            ArchiveFile.sha256 == sha256,
            ArchiveFile.deleted_at.is_(None),
            ArchiveVersion.deleted_at.is_(None),
            Archive.deleted_at.is_(None),
        )
        .order_by(ArchiveFile.id.desc())
        .limit(1)
    )
    result = await session.execute(stmt)
    row = result.first()
    if row is None:
        return None
    return row[0], int(row[1]), str(row[2])


async def object_keys_for_archive(session: AsyncSession, archive_id: int) -> list[str]:
    """列出该档案全部版本引用的对象键（含 PDF 派生文件），用于永久删除清理。"""
    version_stmt = select(ArchiveVersion.file_id, ArchiveVersion.pdf_file_id).where(
        ArchiveVersion.archive_id == archive_id
    )
    rows = (await session.execute(version_stmt)).all()
    file_ids: list[int] = []
    for file_id, pdf_file_id in rows:
        file_ids.append(file_id)
        if pdf_file_id:
            file_ids.append(pdf_file_id)
    if not file_ids:
        return []
    stmt = select(ArchiveFile.storage_path).where(ArchiveFile.id.in_(sorted(set(file_ids))))
    result = await session.execute(stmt)
    return [row[0] for row in result.all()]


async def file_ids_for_archive(session: AsyncSession, archive_id: int) -> list[int]:
    version_stmt = select(ArchiveVersion.file_id, ArchiveVersion.pdf_file_id).where(
        ArchiveVersion.archive_id == archive_id
    )
    rows = (await session.execute(version_stmt)).all()
    ids: set[int] = set()
    for file_id, pdf_file_id in rows:
        ids.add(file_id)
        if pdf_file_id:
            ids.add(pdf_file_id)
    return sorted(ids)


async def current_file(session: AsyncSession, archive_id: int) -> ArchiveFile | None:
    """取档案当前版本对应的原始文件。"""
    from app.models.archive import Archive

    stmt = (
        select(ArchiveFile)
        .join(ArchiveVersion, ArchiveVersion.file_id == ArchiveFile.id)
        .join(Archive, Archive.current_version_id == ArchiveVersion.id)
        .where(Archive.id == archive_id)
        .limit(1)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def hard_delete_versions(session: AsyncSession, archive_id: int) -> int:
    result = await session.execute(
        delete(ArchiveVersion).where(ArchiveVersion.archive_id == archive_id)
    )
    await session.flush()
    return _rowcount(result)


async def hard_delete_files(session: AsyncSession, file_ids: list[int]) -> int:
    if not file_ids:
        return 0
    result = await session.execute(delete(ArchiveFile).where(ArchiveFile.id.in_(file_ids)))
    await session.flush()
    return _rowcount(result)


async def mark_files_deleted(
    session: AsyncSession, file_ids: list[int], *, when: dt.datetime
) -> int:
    if not file_ids:
        return 0
    result = await session.execute(
        update(ArchiveFile).where(ArchiveFile.id.in_(file_ids)).values(deleted_at=when)
    )
    await session.flush()
    return _rowcount(result)
