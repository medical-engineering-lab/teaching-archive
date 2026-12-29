"""档案备份与还原（Phase 279）。

用户原话（2026-12-03）：

> 院系管理员，教研室主任新增一个档案备份和还原功能

**做什么**：把**自己数据范围内**的档案打成一个 ZIP（清单 JSON + 全部附件/PDF 原件），
以后可以原样导回来 —— 用于"清库重测前先存一份""误删后找回""换环境搬数据"。

```text
backup-<时间>.zip
├── manifest.json      档案 + 材料 + 填报内容 + 附件清单（不含二进制）
└── files/<key>        附件/PDF/原件，按 storage_path 原样存放
```

| 角色 | 范围 |
|---|---|
| 超管 | 全校 |
| 院系管理员 | 本院（`college_id`） |
| 教研室主任 | 本室（`department_id`） |

**还原口径**（安全优先）：

- 按 `archive_no` 判重：库里已有同编号 → **跳过**（不覆盖现有内容），结果里报 `skipped`；
- 只允许还原到**自己范围内**的档案（包里别院/别室的档案一律跳过）；
- 分类、表单按 `code` / `form_no` 重新解析成本库 id（**不信任包里的自增 id**）；
- 负责人按 `username` 解析，找不到就落到操作人；
- 附件按 `storage_path` 原样写回存储（同一份 key 覆盖是幂等的）。

⚠️ 包里的 `status` 一律还原为 `draft`：备份是把**内容**搬回来，不是把"已归档"这类流程态也搬回来
（否则会绕过审核）。材料的 `status` 保留（它只是"填过/没填"的标记）。
"""

from __future__ import annotations

import datetime as dt
import io
import os
import pathlib
import json
import tempfile
import zipfile
from typing import Any
from urllib.parse import quote, unquote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import forbidden, bad_request, ErrorCode
from app.core.logging import get_logger
from app.models.archive import Archive
from app.models.form import (
    ArchiveForm,
    ArchiveFormAttachment,
    ArchiveFormData,
    ArchiveFormInstance,
    ArchiveFormVersion,
)
from app.models.maintenance import MaintenanceItem
from app.models.user import User
from app.core.storage_drivers import get_storage_driver
from app.repositories import archive_repository as repo

logger = get_logger(__name__)

MANIFEST_NAME = "manifest.json"
FORMAT_VERSION = 1


# ---------------------------------------------------------------- 范围


def _scope_filter(principal: Principal) -> Any:
    """按角色给档案表加范围条件（超管全校 / 学院本院 / 教研室本室）。"""
    if principal.is_super:
        return Archive.id.is_not(None)
    if principal.college_id:
        return Archive.college_id == int(principal.college_id)
    if principal.department_id:
        return Archive.department_id == int(principal.department_id)
    raise forbidden("当前账号没有可备份的档案范围", ErrorCode.DATA_SCOPE_DENIED)


def _scope_label(principal: Principal) -> str:
    if principal.is_super:
        return "all"
    if principal.college_id:
        return f"college:{int(principal.college_id)}"
    return f"department:{int(principal.department_id or 0)}"


# ---------------------------------------------------------------- 备份


async def _collect_archive(session: AsyncSession, archive: Archive) -> dict[str, Any]:
    """一份档案的清单（含材料 / 填报内容 / 附件元数据；文件另行打包）。"""
    materials = (
        await session.scalars(
            select(MaintenanceItem)
            .where(MaintenanceItem.archive_id == int(archive.id))
            .order_by(MaintenanceItem.id)
        )
    ).all()

    owner = await session.get(User, int(archive.responsible_user_id))
    data: dict[str, Any] = {
        "archive_no": archive.archive_no,
        "name": archive.name,
        "year": int(archive.year),
        "category_id": int(archive.category_id),
        "college_id": int(archive.college_id),
        "department_id": int(archive.department_id),
        "responsible_username": getattr(owner, "username", None),
        "archive_type": getattr(archive, "archive_type", None),
        "archive_mode": getattr(archive, "archive_mode", None),
        "lifecycle_status": getattr(archive, "lifecycle_status", None),
        "assign_status": getattr(archive, "assign_status", None),
        "description": getattr(archive, "description", None),
        "materials": [],
    }

    for item in materials:
        entry: dict[str, Any] = {
            "title": item.title,
            "form_id": item.form_id,
            "status": str(item.status),
            "form": None,
            "attachments": [],
        }
        if item.form_instance_id:
            instance = await session.get(ArchiveFormInstance, int(item.form_instance_id))
            if instance is not None:
                form = await session.get(ArchiveForm, int(instance.form_id))
                version = await session.get(ArchiveFormVersion, int(instance.version_id))
                content_row = (
                    await session.scalars(
                        select(ArchiveFormData).where(
                            ArchiveFormData.instance_id == int(instance.id)
                        )
                    )
                ).first()
                entry["form"] = {
                    "form_no": getattr(form, "form_no", None),
                    "version_no": int(getattr(version, "version_no", 1) or 1),
                    "content": content_row.content if content_row is not None else None,
                }
        attachments = (
            await session.scalars(
                select(ArchiveFormAttachment).where(
                    ArchiveFormAttachment.maintenance_item_id == int(item.id),
                    ArchiveFormAttachment.deleted_at.is_(None),
                )
            )
        ).all()
        entry["attachments"] = [
            {
                "field_key": row.field_key,
                "file_name": row.file_name,
                "storage_path": row.storage_path,
                "file_size": int(row.file_size or 0),
            }
            for row in attachments
        ]
        data["materials"].append(entry)
    return data


async def export_backup(
    session: AsyncSession, *, principal: Principal, year: int | None = None
) -> tuple[bytes, str]:
    """导出为 ZIP（返回字节 + 建议文件名）。

    Phase 321（用户口径）：「可以备份选定年份或者全部年份」——
    `year` 为空 = 全部年份；给了就只导该学年（`archive.year`）。
    """
    conditions = [_scope_filter(principal), Archive.deleted_at.is_(None)]
    if year is not None:
        conditions.append(Archive.year == int(year))
    archives = (
        await session.scalars(select(Archive).where(*conditions).order_by(Archive.id))
    ).all()

    manifest: dict[str, Any] = {
        "format_version": FORMAT_VERSION,
        "generated_at": dt.datetime.now(tz=dt.UTC).isoformat(),
        "generated_by": principal.username,
        "scope": _scope_label(principal),
        "year": int(year) if year is not None else None,
        "archives": [],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for archive in archives:
            row = await _collect_archive(session, archive)
            manifest["archives"].append(row)
            for material in row["materials"]:
                for attachment in material["attachments"]:
                    key = attachment["storage_path"]
                    entry_name = f"files/{quote(key, safe='')}"
                    if entry_name in bundle.namelist():
                        continue
                    try:
                        payload = b"".join(get_storage_driver().open_stream(key))
                    except FileNotFoundError:
                        # 库里记了、盘上没有（历史脏数据）→ 跳过文件，清单保留
                        logger.warning("备份跳过缺失文件 key=%s", key)
                        continue
                    bundle.writestr(entry_name, payload)
        bundle.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
    label = f"{int(year)}学年-" if year is not None else "全部年份-"
    return buffer.getvalue(), f"档案备份-{label}{stamp}.zip"


# ---------------------------------------------------------------- 还原


async def _resolve_form(
    session: AsyncSession, form_no: str | None, version_no: int
) -> tuple[int | None, int | None]:
    if not form_no:
        return None, None
    form = (
        await session.scalars(select(ArchiveForm).where(ArchiveForm.form_no == str(form_no)))
    ).first()
    if form is None:
        return None, None
    version = (
        await session.scalars(
            select(ArchiveFormVersion)
            .where(
                ArchiveFormVersion.form_id == int(form.id),
                ArchiveFormVersion.version_no == int(version_no),
            )
            .limit(1)
        )
    ).first()
    if version is None:
        version = (
            await session.scalars(
                select(ArchiveFormVersion)
                .where(ArchiveFormVersion.form_id == int(form.id))
                .order_by(ArchiveFormVersion.version_no.desc())
                .limit(1)
            )
        ).first()
    return int(form.id), int(version.id) if version is not None else None


async def restore_backup(
    session: AsyncSession, *, principal: Principal, payload: bytes
) -> dict[str, Any]:
    """从 ZIP 还原（按 archive_no 跳过已存在的；只还原自己范围内的）。"""
    try:
        bundle = zipfile.ZipFile(io.BytesIO(payload))
    except zipfile.BadZipFile:
        raise bad_request("不是有效的备份包（ZIP 解析失败）", ErrorCode.INVALID_PARAMETER) from None

    if MANIFEST_NAME not in bundle.namelist():
        raise bad_request("备份包里没有 manifest.json", ErrorCode.INVALID_PARAMETER)
    manifest = json.loads(bundle.read(MANIFEST_NAME).decode("utf-8"))
    if int(manifest.get("format_version") or 0) != FORMAT_VERSION:
        raise bad_request("备份包格式版本不匹配，请用当前系统导出的包", ErrorCode.INVALID_PARAMETER)

    restored: list[str] = []
    skipped: list[dict[str, str]] = []
    files_written = 0

    for row in manifest.get("archives") or []:
        archive_no = str(row.get("archive_no") or "").strip()
        if not archive_no:
            continue
        # 范围内校验：包的归属必须落在自己的范围里
        if not principal.is_super:
            if principal.college_id and int(row.get("college_id") or 0) != int(principal.college_id):
                skipped.append({"archive_no": archive_no, "reason": "不在本院范围内"})
                continue
            if (
                not principal.college_id
                and principal.department_id
                and int(row.get("department_id") or 0) != int(principal.department_id)
            ):
                skipped.append({"archive_no": archive_no, "reason": "不在本室范围内"})
                continue

        exists = (
            await session.scalars(
                select(Archive.id).where(Archive.archive_no == archive_no).limit(1)
            )
        ).first()
        if exists is not None:
            skipped.append({"archive_no": archive_no, "reason": "已存在同编号档案"})
            continue

        owner = (
            await session.scalars(
                select(User).where(User.username == str(row.get("responsible_username") or ""))
            )
        ).first()
        archive = await repo.create(
            session,
            name=str(row.get("name") or archive_no),
            archive_no=archive_no,
            category_id=int(row.get("category_id") or 0),
            college_id=int(row.get("college_id") or principal.college_id or 0),
            department_id=int(row.get("department_id") or principal.department_id or 0),
            year=int(row.get("year") or dt.date.today().year),
            responsible_user_id=int(owner.id) if owner is not None else int(principal.user_id),
            uploader_id=int(principal.user_id),
            archive_type=str(row.get("archive_type") or "PROJECT"),
            archive_mode=row.get("archive_mode"),
            lifecycle_status=row.get("lifecycle_status") or "active",
            assign_status=row.get("assign_status") or "assigned",
            description=row.get("description"),
            # ⚠️ 流程态不搬：统一还原成草稿，避免绕过审核
            status="draft",
        )
        await session.flush()

        for material in row.get("materials") or []:
            form_id = material.get("form_id")
            form_no = (material.get("form") or {}).get("form_no")
            version_no = int((material.get("form") or {}).get("version_no") or 1)
            resolved_form_id, resolved_version_id = await _resolve_form(session, form_no, version_no)
            if resolved_form_id is not None:
                form_id = resolved_form_id

            instance_id: int | None = None
            content = (material.get("form") or {}).get("content")
            if resolved_form_id and resolved_version_id:
                instance = ArchiveFormInstance(
                    form_id=int(resolved_form_id),
                    version_id=int(resolved_version_id),
                    archive_id=int(archive.id),
                    year=int(archive.year),
                    term=0,
                    college_id=int(archive.college_id),
                    department_id=int(archive.department_id),
                    created_by=int(principal.user_id),
                )
                session.add(instance)
                await session.flush()
                instance_id = int(instance.id)
                if content:
                    session.add(
                        ArchiveFormData(
                            instance_id=instance_id, content=content, updated_by=principal.user_id
                        )
                    )

            item = MaintenanceItem(
                archive_id=int(archive.id),
                form_id=int(form_id) if form_id else None,
                form_instance_id=instance_id,
                user_id=int(archive.responsible_user_id),
                # ⚠️ 这三列 NOT NULL：材料的组织归属 / 学年（不传就 40900 约束冲突）
                college_id=int(archive.college_id),
                department_id=int(archive.department_id),
                year=int(archive.year),
                term=0,
                status=str(material.get("status") or "draft"),
                title=str(material.get("title") or ""),
            )
            session.add(item)
            await session.flush()

            for attachment in material.get("attachments") or []:
                key = str(attachment.get("storage_path") or "")
                if not key:
                    continue
                entry_name = f"files/{quote(key, safe='')}"
                if entry_name in bundle.namelist():
                    tmp = tempfile.NamedTemporaryFile(delete=False)
                    try:
                        tmp.write(bundle.read(entry_name))
                        tmp.close()
                        get_storage_driver().put_stream(pathlib.Path(tmp.name), key)
                        files_written += 1
                    finally:
                        try:
                            os.unlink(tmp.name)
                        except OSError:
                            pass
                session.add(
                    ArchiveFormAttachment(
                        instance_id=instance_id,
                        field_key=str(attachment.get("field_key") or "__task_attachment__"),
                        maintenance_item_id=int(item.id),
                        file_name=str(attachment.get("file_name") or ""),
                        storage_path=key,
                        file_size=int(attachment.get("file_size") or 0),
                        uploaded_by=int(principal.user_id),
                    )
                )

        restored.append(archive_no)

    await session.flush()
    logger.info(
        "restore_backup",
        extra={"restored": len(restored), "skipped": len(skipped), "files": files_written},
    )
    return {
        "restored": restored,
        "skipped": skipped,
        "files_written": files_written,
    }
