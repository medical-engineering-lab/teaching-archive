# -*- coding: utf-8 -*-
"""表格「附件列」的文件通道（**Phase 241**）。

用户原话（截图是表81「发表科技论文、译文」的填报页）：

> 增加一列佐证内容为上传PDF文件

背景：`field_type='attachment'` 在枚举（`FormFieldType.ATTACHMENT`）与 DB 约束
（`ck_form_field_type`）里**一直存在**，但 Phase 154 把附件挂载整体下线后，它成了**空壳**：

- 前端 `FormRenderer` 把 attachment 字段从渲染列表里过滤掉（平铺区），重复表列则落到
  `v-else` 的文本框 —— 用户根本看不到上传入口；
- 后端 `validate_content` 的平铺分支直接 `continue`（值由附件表承载），但没有任何
  写入附件的通道。

本模块补上「重复表里一列 = 一格一份 PDF」这条链，口径（用户已确认）：

| 项 | 口径 |
|---|---|
| 每行几个 | **1 个** PDF（替换 = 软删旧行 + 新增一行） |
| 必填 | **否**（老师可以先填文字、后补 PDF） |
| 归档 PDF | 显示**文件名**（`form_pdf_service._plain` 读 `file_name`） |

数据形状：

- `archive_form_instance.content` 的行里：`"col8": {"attachment_id": 91, "file_name":
  "多模态检索.pdf", "file_size": 12345}`；未传时该键为 `null`；
- 文件本体落 `archive_form_attachment`（`instance_id` + `field_key`），软删可再生；
- 归档 PDF 单元格取 `file_name`。

**有意不做**：不产生材料维度的 `archive_revision`（那是「文件材料正文」的语义）、
不进历史版本快照链。附件按 `attachment_id` 引用，历史版本回退时 content 会带回旧的
`attachment_id`，只要该附件没被软删就仍可读 —— 对「佐证」这种从属文件足够了。
"""

from __future__ import annotations

import datetime as dt
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import ErrorCode, bad_request, conflict, not_found
from app.core.storage_drivers import get_storage_driver
from app.models.enums import FormFieldType, OperationType, ResultType
from app.models.form import ArchiveFormAttachment, ArchiveFormInstance
from app.repositories import audit_repository, task_repository
from app.services import form_attachment_service, form_service

MODULE = "form_field_attachment"
TARGET_TYPE = "archive_form_attachment"
#: 本通道**只收 PDF**（用户口径：佐证 = 论文原文 / 检索证明的 PDF）。
PDF_SUFFIX = ".pdf"
PDF_MAGIC = b"%PDF"


def _sanitize_name(name: str) -> str:
    """文件名净化（与 `archive_entry_service._sanitize_attachment_name` 同口径）。"""
    cleaned = "".join("_" if c in '\\/:*?"<>|\r\n' else c for c in (name or ""))
    return cleaned.strip() or "佐证.pdf"


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation: OperationType,
    *,
    target_id: int | None,
    target_name: str | None,
    detail: dict[str, Any],
    meta: dict[str, Any] | None = None,
) -> None:
    info = meta or {}
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=operation,
        target_type=TARGET_TYPE,
        target_id=target_id,
        target_name=target_name,
        result=ResultType.SUCCESS,
        detail=detail,
        request_ip=info.get("request_ip"),
        user_agent=info.get("user_agent"),
    )


async def _load_writable_instance(
    session: AsyncSession, *, principal: Principal, instance_id: int
) -> tuple[ArchiveFormInstance, int]:
    """实例 + 版本号，并把 `save_draft` 的**同一套写入闸门**跑一遍。

    复用而不是另写：`_assert_instance_visible(for_write=True)` 内部已经包含
    「审核中一律拒绝」「归档后管理员的直改豁免」「成员本人 / 超管」全部判据；
    任务项状态锁（submitted 等）在这里再补一刀。
    """
    instance, _form, version, item, _data = await form_service._load_instance(  # noqa: SLF001
        session, instance_id
    )
    task = None
    if item is not None:
        task = await task_repository.get_task_by_id(session, item.task_id)
        if task is None:
            raise not_found("任务不存在", ErrorCode.NOT_FOUND)
    await form_service._assert_instance_visible(  # noqa: SLF001
        session,
        principal=principal,
        instance=instance,
        for_write=True,
        item=item,
        task=task,
    )
    if item is not None and not form_service.is_editable(str(item.status)):
        raise conflict(
            f"当前任务项状态（{item.status}）不允许修改表单；已提交/审核中/已完成的内容已锁定",
            ErrorCode.CONFLICT,
        )
    return instance, int(version.id)


async def _assert_attachment_field(
    session: AsyncSession, *, version_id: int, field_key: str
) -> None:
    """字段必须是本版本里 `field_type='attachment'` 的列（防越权往文本列塞文件）。"""
    fields = await form_service._fields_of(session, version_id)  # noqa: SLF001
    field = next((f for f in fields if str(f.key) == str(field_key)), None)
    if field is None:
        raise bad_request("该表没有这个字段", ErrorCode.INVALID_PARAMETER)
    if str(field.field_type) != str(FormFieldType.ATTACHMENT):
        raise bad_request("该字段不是附件列，不能上传文件", ErrorCode.INVALID_PARAMETER)


async def upload_pdf(
    session: AsyncSession,
    *,
    principal: Principal,
    instance_id: int,
    field_key: str,
    file_name: str,
    data: bytes,
    replace_attachment_id: int | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """**上传一格佐证 PDF**，返回可直接写进 content 的对象。

    `replace_attachment_id`：替换场景传入被换掉的那一行 —— 软删它，避免同一格
    反复换文件把 storage 撑大（前端「重新上传」时带当前 attachment_id）。
    """
    instance, version_id = await _load_writable_instance(
        session, principal=principal, instance_id=instance_id
    )
    await _assert_attachment_field(session, version_id=version_id, field_key=field_key)
    shared_ids = await _shared_attachment_ids(session, instance_id=int(instance.id))

    # ① 扩展名 / 大小 / 空文件：复用材料附件的同一套（白名单来自全局配置）
    allowed = await form_attachment_service.allowed_extensions_for_upload(session)
    message = form_attachment_service.validate_upload(file_name, len(data), allowed)
    if message:
        raise bad_request(message, ErrorCode.INVALID_PARAMETER)
    # ② 本通道另外只收 PDF（白名单里还有 docx 等，是给「文件材料」用的）
    if Path(file_name).suffix.lower() != PDF_SUFFIX:
        raise bad_request("佐证只接受 PDF 文件（请把材料另存为 .pdf 再上传）", ErrorCode.INVALID_PARAMETER)
    if not data.startswith(PDF_MAGIC):
        raise bad_request("文件内容不是有效的 PDF", ErrorCode.INVALID_PARAMETER)

    # ③ 落盘（与材料附件同一前缀，便于统一清理）
    driver = get_storage_driver()
    object_key = f"{form_attachment_service.ATTACHMENT_OBJECT_PREFIX}/{uuid.uuid4().hex}{PDF_SUFFIX}"
    with tempfile.TemporaryDirectory(prefix="tams-field-att-") as tmp:
        path = Path(tmp) / "upload"
        path.write_bytes(data)
        driver.put_stream(path, object_key)

    now = dt.datetime.now(tz=dt.UTC)
    # ④ 替换：软删旧行（必须属于本实例，防越权引用别人的附件）
    #    Phase 353：**仍被多行引用**（同人连续行共用合集）的附件不软删 ——
    #    否则软删会连带弄坏别的行的佐证：留旧行、只让前端把引用换成新上传的那份。
    if replace_attachment_id is not None:
        old = await session.get(ArchiveFormAttachment, int(replace_attachment_id))
        if old is None or int(old.instance_id or 0) != int(instance.id):
            raise not_found("要替换的附件不存在", ErrorCode.NOT_FOUND)
        if old.deleted_at is None and int(replace_attachment_id) not in shared_ids:
            old.deleted_at = now
            old.deleted_by = principal.user_id
            await session.flush()

    # ⑤ 落行
    attachment = ArchiveFormAttachment(
        instance_id=int(instance.id),
        # 附件列不挂材料：材料的单文件正文语义是「一份材料 = 一个文件」，
        # 与「一行一格佐证」是两回事，混用会让材料侧把它当正文。
        maintenance_item_id=None,
        field_key=str(field_key),
        file_name=_sanitize_name(file_name),
        storage_path=object_key,
        file_size=len(data),
        uploaded_by=principal.user_id,
        uploaded_at=now,
    )
    session.add(attachment)
    await session.flush()

    await _audit(
        session,
        principal,
        OperationType.UPLOAD,
        target_id=int(attachment.id),
        target_name=attachment.file_name,
        detail={
            "instance_id": int(instance.id),
            "field_key": str(field_key),
            "size": len(data),
            "replaced": replace_attachment_id,
        },
        meta=meta,
    )
    return {
        "attachment_id": int(attachment.id),
        "file_name": attachment.file_name,
        "file_size": int(attachment.file_size),
    }


async def delete_attachment(
    session: AsyncSession,
    *,
    principal: Principal,
    attachment_id: int,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """软删一格佐证（文件本体保留，与材料附件同一口径）。"""
    row = await session.get(ArchiveFormAttachment, int(attachment_id))
    if row is None or row.deleted_at is not None:
        raise not_found("附件不存在或已删除", ErrorCode.NOT_FOUND)
    if row.instance_id is None:
        raise bad_request("该附件不属于表格字段，不能在这里删除", ErrorCode.INVALID_PARAMETER)
    await _load_writable_instance(session, principal=principal, instance_id=int(row.instance_id))

    # Phase 353：仍被多行引用（同人连续行共用合集）→ 只清引用、不软删附件
    shared_ids = await _shared_attachment_ids(session, instance_id=int(row.instance_id))
    if int(row.id) in shared_ids:
        return {"attachment_id": int(row.id), "deleted": False, "shared": True}

    row.deleted_at = dt.datetime.now(tz=dt.UTC)
    row.deleted_by = principal.user_id
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_id=int(row.id),
        target_name=row.file_name,
        detail={"instance_id": int(row.instance_id), "field_key": row.field_key},
        meta=meta,
    )
    return {"attachment_id": int(row.id), "deleted": True}


async def resolve_for_read(
    session: AsyncSession, *, principal: Principal, attachment_id: int
) -> ArchiveFormAttachment:
    """读取前的可见性校验（预览 / 下载共用）。"""
    row = await session.get(ArchiveFormAttachment, int(attachment_id))
    if row is None or row.deleted_at is not None:
        raise not_found("附件不存在或已删除", ErrorCode.NOT_FOUND)
    if row.instance_id is None:
        raise bad_request("该附件不属于表格字段", ErrorCode.INVALID_PARAMETER)
    instance = await session.get(ArchiveFormInstance, int(row.instance_id))
    if instance is None:
        raise not_found("表单实例不存在", ErrorCode.NOT_FOUND)
    await form_service._assert_instance_visible(  # noqa: SLF001
        session, principal=principal, instance=instance, for_write=False
    )
    return row


async def _shared_attachment_ids(session: AsyncSession, *, instance_id: int) -> set[int]:
    """本实例 content 里**被多行 / 多处引用**的附件 id（Phase 353 共享合集）。

    共享的附件不能因为某一行「替换 / 删除」就被软删（会连带弄坏别的行的佐证）——
    调用方据此跳过软删。只扫一遍 content，行数规模很小。
    """
    from app.models.form import ArchiveFormData

    data = (
        await session.execute(
            select(ArchiveFormData).where(ArchiveFormData.instance_id == int(instance_id))
        )
    ).scalar_one_or_none()
    content = data.content if data is not None else None
    counts: dict[int, int] = {}

    def _tally(value: Any) -> None:
        if isinstance(value, dict):
            raw = value.get("attachment_id")
            if isinstance(raw, int) and raw > 0:
                counts[raw] = counts.get(raw, 0) + 1
            for item in value.values():
                if isinstance(item, (dict, list)):
                    _tally(item)
        elif isinstance(value, list):
            for item in value:
                _tally(item)

    _tally(content or {})
    return {aid for aid, n in counts.items() if n > 1}


def collect_attachment_ids(content: dict[str, Any] | None) -> set[int]:
    """content 里出现的全部 `attachment_id`（纯函数，保存时做归属校验用）。"""
    found: set[int] = set()

    def _scan(value: Any) -> None:
        if isinstance(value, dict):
            raw = value.get("attachment_id")
            if isinstance(raw, int) and raw > 0:
                found.add(raw)
            for item in value.values():
                if isinstance(item, (dict, list)):
                    _scan(item)
        elif isinstance(value, list):
            for item in value:
                _scan(item)

    _scan(content or {})
    return found


async def collect_owned_attachments(
    session: AsyncSession, *, instance_id: int, content: dict[str, Any] | None
) -> set[int]:
    """content 里**确实属于本实例且未软删**的 `attachment_id`。

    保存时用它做差集：`collect_attachment_ids(...) - collect_owned_attachments(...)`
    非空就说明有人在 content 里写了别人的 / 已删的附件 id。
    """
    found = collect_attachment_ids(content)
    if not found:
        return set()
    rows = (
        await session.execute(
            select(ArchiveFormAttachment.id).where(
                ArchiveFormAttachment.instance_id == int(instance_id),
                ArchiveFormAttachment.id.in_(sorted(found)),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
        )
    ).scalars().all()
    return {int(x) for x in rows}


__all__ = [
    "collect_attachment_ids",
    "collect_owned_attachments",
    "delete_attachment",
    "resolve_for_read",
    "upload_pdf",
]
