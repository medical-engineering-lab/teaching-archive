"""批量取消分配（Phase 268）。

用户原话（2026-12-03，档案中心勾选态截图）：

> 超级管理员、院系管理员、教研室主任 新增一个批量取消分配功能

**语义**：把勾选的档案**退回未分配池**（`assign_status='unassigned'`），之后院系 / 教研室可以重新分给别人
—— 是 `批量分配` 的反向操作。

⚠️ `archive.responsible_user_id` 是 **NOT NULL**（库里实测），所以"取消"不是置空，而是**退回该学院的院系管理员**
（找不到院系管理员时退回操作人）。这与"未分配池"的实际形态一致：院系级公共池里那些档案，
负责人一栏显示的就是发布/管理的院系管理员。

与批量分配同构：**逐条尽力而为**，每条一个 `SAVEPOINT`，失败只影响那一条，
最后回 `{unassigned, skipped, failed}`（failed 带原因，界面逐条回显）。

闸门（与 `_reassign_one` 对齐，另外多一条）：

| 情况 | 结果 |
|---|---|
| 本来就在未分配池 | `skipped`（幂等） |
| 无权编辑该档案 | `failed`：无权分配该档案 |
| 已删除 / 已作废 | `failed`：不能取消分配 |
| 提交中 / 审核中 | `failed`：档案正在审核中，不能取消分配 |
| **已有填报内容或附件** | `failed`：请先清空该档案的材料内容，避免把已填的东西悬空 |

成员行处理（`archive_member`）：责任人那一行**没挂附件就删掉**；挂过附件则降级为协作人
（`archive_member_attachment` 是 ON DELETE CASCADE，直接删会连附件一起没）。
`maintenance_item.user_id` 是 NOT NULL，保留不动（历史提交人），只清档案层的负责人。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode, bad_request, forbidden
from app.core.logging import get_logger
from app.models.archive import Archive, ArchiveMember, ArchiveMemberAttachment
from app.models.enums import ArchiveStatus
from app.models.form import ArchiveFormAttachment, ArchiveFormData, ArchiveFormInstance
from app.models.maintenance import MaintenanceItem
from app.models.user import Role, User, UserRole
from app.services import archive_service as archive_service_module

logger = get_logger(__name__)


async def _has_filled_content(session: AsyncSession, archive_id: int) -> bool:
    """档案下有没有**已经填/传了东西**的材料（有就不让取消分配，避免把成果悬空）。

    两个来源都要看：
    - 有表材料：`archive_form_data.content` 非空；
    - 上传类材料：`archive_form_attachment`（正文文件）非空 —— 只查 content 会漏掉
      "只传了文件"的那类，取消分配后就变成一份没人负责的材料。
    """
    filled = (
        await session.execute(
            select(ArchiveFormData.id)
            .join(ArchiveFormInstance, ArchiveFormInstance.id == ArchiveFormData.instance_id)
            .where(
                ArchiveFormInstance.archive_id == archive_id,
                ArchiveFormData.content.isnot(None),
            )
            .limit(1)
        )
    ).first()
    if filled is not None:
        return True
    attached = (
        await session.execute(
            select(ArchiveFormAttachment.id)
            .join(MaintenanceItem, MaintenanceItem.id == ArchiveFormAttachment.maintenance_item_id)
            .where(
                MaintenanceItem.archive_id == archive_id,
                ArchiveFormAttachment.deleted_at.is_(None),
            )
            .limit(1)
        )
    ).first()
    return attached is not None


async def _drop_owner_member(session: AsyncSession, archive: Archive, user_id: int) -> None:
    """责任人那一行成员：没附件就删，有附件降级为协作人（不连累附件）。"""
    row = (
        await session.execute(
            select(ArchiveMember).where(
                ArchiveMember.archive_id == int(archive.id),
                ArchiveMember.user_id == int(user_id),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return
    has_attachment = (
        await session.execute(
            select(ArchiveMemberAttachment.id)
            .where(ArchiveMemberAttachment.member_id == int(row.id))
            .limit(1)
        )
    ).first()
    if has_attachment is None:
        await session.execute(delete(ArchiveMember).where(ArchiveMember.id == int(row.id)))
    else:
        row.role = "CONTRIBUTOR"
        session.add(row)


async def unassign_one(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
) -> tuple[Archive, bool]:
    """单条取消分配：返回 `(档案, 是否真的改了)`；闸门不过就抛 BusinessError。"""
    archive = await archive_service_module._get_archive(session, archive_id)  # noqa: SLF001
    ctx = await archive_service_module._context_for(session, principal, archive)  # noqa: SLF001

    if str(getattr(archive, "assign_status", "assigned") or "assigned") == "unassigned":
        return archive, False
    if not archive_service_module._can_edit_metadata(principal, ctx):  # noqa: SLF001
        raise forbidden("无权分配该档案", ErrorCode.DATA_SCOPE_DENIED)
    if archive.deleted_at is not None:
        raise bad_request("档案已删除，不能取消分配", ErrorCode.INVALID_PARAMETER)
    status = str(getattr(archive.status, "value", archive.status))
    if status == str(ArchiveStatus.VOID):
        raise bad_request("档案已作废，不能取消分配", ErrorCode.INVALID_PARAMETER)
    if status in (str(ArchiveStatus.SUBMITTED), "reviewing"):
        raise bad_request("档案正在审核中，不能取消分配", ErrorCode.INVALID_PARAMETER)
    if await _has_filled_content(session, int(archive.id)):
        raise bad_request(
            "该档案已有填报内容，请先清空材料内容再取消分配", ErrorCode.INVALID_PARAMETER
        )

    previous_id = int(archive.responsible_user_id or 0)
    if not previous_id:
        return archive, False

    fallback = int(principal.user_id)
    admin_id = await _college_admin_id(session, int(archive.college_id or 0)) or fallback
    if admin_id == previous_id:
        # 已经是院系管理员在占位 → 只翻状态，幂等
        archive.assign_status = "unassigned"
        return archive, True

    archive.responsible_user_id = admin_id
    archive.assign_status = "unassigned"
    await _drop_owner_member(session, archive, previous_id)
    return archive, True


async def _college_admin_id(session: AsyncSession, college_id: int) -> int | None:
    """该学院的院系管理员（COLLEGE_ADMIN）—— 未分配池的占位负责人。"""
    if not college_id:
        return None
    row = (
        await session.execute(
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                Role.code == "COLLEGE_ADMIN",
                User.college_id == college_id,
                User.deleted_at.is_(None),
            )
            .order_by(User.id)
            .limit(1)
        )
    ).first()
    return int(row[0]) if row is not None else None


async def batch_unassign(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_ids: list[int],
) -> dict[str, Any]:
    """勾选多条 → 一次性退回未分配池（逐条 SAVEPOINT，单条失败不影响其它）。"""
    ids: list[int] = list(dict.fromkeys(int(item) for item in archive_ids))
    unassigned: list[int] = []
    skipped: list[int] = []
    failed: list[dict[str, Any]] = []

    for archive_id in ids:
        name = None
        try:
            name = await archive_service_module._archive_name_or_none(session, archive_id)  # noqa: SLF001
            async with session.begin_nested():
                _archive, changed = await unassign_one(
                    session, principal=principal, archive_id=archive_id
                )
        except BusinessError as exc:
            failed.append(
                {"archive_id": archive_id, "name": name, "reason": exc.message, "code": exc.code}
            )
        except Exception as exc:  # noqa: BLE001 - 单条失败不该拖垮整批
            logger.warning("批量取消分配失败 archive_id=%s: %s", archive_id, exc)
            failed.append(
                {
                    "archive_id": archive_id,
                    "name": name,
                    "reason": "内部错误，请联系管理员",
                    "code": ErrorCode.INTERNAL_ERROR,
                }
            )
        else:
            (unassigned if changed else skipped).append(archive_id)

    return {"unassigned": unassigned, "skipped": skipped, "failed": failed}
