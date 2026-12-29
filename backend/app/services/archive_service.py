"""档案服务：可见性、所有权、生命周期与档案级授权。

访问判定拆成「纯函数（可脱离数据库单测）」与「异步编排（查库 + 事务 + 审计）」两层：

- `visibility_clauses` 产出可见性子句描述，仓储翻译为 SQL；列表查询因此与单条判定
  使用同一套规则，避免「查得出来但打不开」或反向的漂移。
- `can_view/can_edit/can_delete/can_restore/can_purge/can_download` 对单条档案判定，
  与子句语义一一对应。

任何影响任务项的变更（新建、软删除、恢复、作废、永久删除）都会立即重算所属任务。
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from sqlalchemy import Select, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import (
    BusinessError,
    ErrorCode,
    bad_request,
    conflict,
    forbidden,
    not_found,
    safe_failure_text,
)
from app.core.events import queue_event
from app.core.logging import get_logger
from app.models.archive import (
    Archive,
    ArchiveFile,
    ArchiveMember,
    ArchiveMemberAttachment,
    ArchiveRevision,
    ArchiveVersion,
)
from app.models.maintenance import MaintenanceItem
from app.models.enums import (
    AccessLevel,
    ArchiveMemberRole,
    ArchiveMemberStatus,
    ArchiveStatus,
    ArchiveType,
    ConversionStatus,
    DataScope,
    DepartmentType,
    OperationType,
)
from app.models.form import ArchiveFormAttachment, ArchiveFormInstance, ArchiveFormPdf
from app.models.review import ReviewRecord
from app.repositories import (
    academic_year_repository,
    archive_file_repository,
    archive_grant_repository,
    archive_repository,
    audit_repository,
    category_repository,
    organization_repository,
    system_config_repository,
    task_repository,
    user_repository,
)
from app.repositories.archive_repository import VisibilityClause
from app.schemas.archives import (
    ArchiveAmendSubmitResult,
    ArchiveCreated,
    ArchiveCreate,
    ArchiveDiscardResult,
    ArchiveDetail,
    ArchiveNoCheck,
    ArchiveRead,
    ArchiveTimelineEntry,
    ArchiveUpdate,
    DuplicateHint,
    GrantItem,
    GrantRead,
    GrantsReplace,
    PurgeResult,
    ResponsibilityResult,
    ResponsibilityRow,
    TaskItemBrief,
    VersionBrief,
)
from app.schemas.versions import (
    VersionCreated,
    VersionDetail,
    VersionListResult,
    VersionRead,
)
from app.services import category_template_service, conversion_service, file_service

MODULE = "archive"
TARGET_TYPE = "archive"


def _amend_version_for_review_record(
    versions: list[ArchiveVersion], review_record_id: int
) -> ArchiveVersion | None:
    """Return only the version explicitly linked to this amendment request."""
    for version in versions:
        source_ref = version.source_ref
        if not isinstance(source_ref, dict):
            continue
        try:
            linked_id = int(source_ref.get("amend_review_record_id", 0))
        except (TypeError, ValueError):
            continue
        if linked_id == review_record_id:
            return version
    return None

# 授权级别 -> 允许的动作集合
GRANT_ACTIONS: dict[str, frozenset[str]] = {
    str(AccessLevel.VIEW): frozenset({"view"}),
    str(AccessLevel.EDIT): frozenset({"view", "edit"}),
    str(AccessLevel.DOWNLOAD): frozenset({"view", "download"}),
}

# 需要「学院及以上」数据范围才能标记的状态
ELEVATED_STATUSES = frozenset({str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID)})
# Phase 23 阶段三：只能经「提交/审核流程」到达的状态，禁止由 update_archive 直改
_REVIEW_GATED_STATUSES = frozenset({str(ArchiveStatus.SUBMITTED), str(ArchiveStatus.ARCHIVED)})
# 可提交（进入审核）的起始状态：**只有草稿**。
# Phase 200：`rejected` 不再作为业务状态写入（首次提交退回落到 `draft`），故从集合移除；
# 存量 `rejected` 生产库为 0 条。
ARCHIVE_SUBMITTABLE_STATUSES = frozenset({str(ArchiveStatus.DRAFT)})
REVIEW_KIND_SUBMIT = "ARCHIVE_SUBMIT"
REVIEW_KIND_EDIT = "ARCHIVE_EDIT"
# 2026-10-01：档案删除审核（删除不再即时生效，需上级审核通过）
REVIEW_KIND_DELETE = "ARCHIVE_DELETE"
# Phase 37：教研室管理员对**已归档档案**发起的「修改申请」，由学院审核
REVIEW_KIND_AMEND = "ARCHIVE_AMEND"
# Phase 45：「修改中」——申请后档案仍 archived，只打这个标记；点「提交审核」才转 ARCHIVE_AMEND
REVIEW_KIND_AMEND_DRAFT = "ARCHIVE_AMEND_DRAFT"
CONFIG_KEYS = {
    "max_file_size": "upload.max_file_size",
    "allowed_extensions": "upload.allowed_extensions",
    "max_filename_length": "upload.max_filename_length",
    "archive_no_pattern": "archive.archive_no_pattern",
    "archive_no_max_length": "archive.archive_no_max_length",
    "archive_no_duplicate_scope": "archive.archive_no_duplicate_scope",
}

logger = get_logger(__name__)

REASON_EMPTY = "EMPTY"
REASON_TOO_LONG = "TOO_LONG"
REASON_INVALID_FORMAT = "INVALID_FORMAT"
REASON_DUPLICATE = "DUPLICATE"

EXPORT_HEADERS = [
    "档案编号",
    "档案名称",
    "栏目",
    "学院",
    "教研室",
    "学年",
    "负责人",
    "上传人",
    "状态",
    "版本数",
    "创建时间",
    "更新时间",
]


@dataclass(frozen=True)
class ArchiveAccessContext:
    """单条档案的访问判定上下文（已查库装配，不含 SQL）。"""

    college_id: int
    department_id: int
    uploader_id: int
    responsible_user_id: int
    status: str
    grant_level: str | None = None
    item_responsible_id: int | None = None
    # Phase 70：项目档案成员（负责人 / 协作人）user_id 集合，用于「协作档案可见」。
    member_user_ids: frozenset[int] = frozenset()
    # 2026-11-17：分配状态（`unassigned` = 院系级公共池）。默认 assigned，兼容既有调用方。
    assign_status: str = "assigned"


# --------------------------------------------------------------------------- #
# 纯函数：可见性、所有权与状态规则
# --------------------------------------------------------------------------- #
def default_archive_mode_for_category(category: Any) -> str:
    """栏目填报名 → 建档模式（2026-11-19）。

    - `UPLOAD`（文件上传）：只能传附件 → `ATTACHMENT_ONLY`；
    - `FORM` / `AUTO`，以及取不到类型：`FORM_AND_ATTACHMENT`（在线填表 + 附件，存量语义）。

    只影响「没显式传 `archive_mode`」的建档；显式传值一律以调用方为准。
    """
    mode = str(getattr(category, "entry_mode", "") or "").upper()
    if mode == "UPLOAD":
        return "ATTACHMENT_ONLY"
    return "FORM_AND_ATTACHMENT"


def visibility_clauses(principal: Principal) -> tuple[VisibilityClause, ...]:
    """把主体翻译为可见性子句：组织范围或身份条款，任一命中即可见。"""
    if principal.data_scope == DataScope.ALL:
        return (VisibilityClause("all"),)

    own = (
        VisibilityClause("uploader", principal.user_id),
        VisibilityClause("responsible", principal.user_id),
        VisibilityClause("grant", principal.user_id),
        VisibilityClause("task_item_responsible", principal.user_id),
        # Phase 70：项目档案协作人（archive_member）也能看到自己协作的档案。
        VisibilityClause("member", principal.user_id),
    )
    scope_clauses: list[VisibilityClause] = []
    if principal.data_scope == DataScope.COLLEGE and principal.college_id:
        scope_clauses.append(VisibilityClause("college", principal.college_id))
    elif principal.data_scope == DataScope.DEPARTMENT and principal.department_id:
        scope_clauses.append(VisibilityClause("department", principal.department_id))
        # 2026-11-17：院系级「未分配」公共池 —— 本院尚未下发教研室的档案，本院教研室主任
        # 都能看到并认领；别院的公共池不可见（档案按组织分级保存、彼此独立）。
        if principal.college_id:
            scope_clauses.append(
                VisibilityClause("unassigned_pool", principal.college_id)
            )
    # 4.4 数据范围例外：每个例外节点一条子句（学院或教研室命中即可见）。
    for org_id in principal.scope_exception_org_ids:
        scope_clauses.append(VisibilityClause("exception_org", org_id))
    return tuple(scope_clauses) + own


def grant_level_allows(level: str | None, action: str) -> bool:
    """授权级别是否允许该动作；无授权一律不放行。"""
    if not level:
        return False
    return action in GRANT_ACTIONS.get(level, frozenset())


def _in_org_range(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    if principal.data_scope == DataScope.ALL:
        return True
    if (
        principal.data_scope == DataScope.COLLEGE
        and principal.college_id is not None
        and ctx.college_id == principal.college_id
    ):
        return True
    if (
        principal.data_scope == DataScope.DEPARTMENT
        and principal.department_id is not None
        and ctx.department_id == principal.department_id
    ):
        return True
    # 4.4 数据范围例外：命中例外节点（学院或教研室）即可见。
    return ctx.college_id in principal.scope_exception_org_ids or (
        ctx.department_id in principal.scope_exception_org_ids
    )


def in_unassigned_pool(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """2026-11-17：档案是否落在**本院院系级公共池**（`assign_status='unassigned'`）。

    档案按组织分级保存：院系保存院系的档案（尚未下发教研室）、教研室保存本室档案，
    彼此独立。公共池对本院教研室主任**只读可见**，写入仍限本室（`_in_org_range`）。
    """
    if str(getattr(ctx, "assign_status", "") or "") != "unassigned":
        return False
    if principal.data_scope not in (DataScope.COLLEGE, DataScope.DEPARTMENT):
        return False
    return principal.college_id is not None and ctx.college_id == principal.college_id


def can_view(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """可见性：组织范围、本人上传/负责、有效授权、或关联任务项负责人。"""
    if _in_org_range(principal, ctx):
        return True
    # 2026-11-17：院系级「未分配」公共池对本院教研室主任**只读可见**（可认领）。
    if in_unassigned_pool(principal, ctx):
        return True
    if ctx.uploader_id == principal.user_id or ctx.responsible_user_id == principal.user_id:
        return True
    if ctx.grant_level:
        return True
    if principal.user_id in ctx.member_user_ids:
        return True
    return ctx.item_responsible_id == principal.user_id


def _in_default_org_range(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """**默认**数据范围（不含「数据扩充」节点）。

    2026-10-01：数据扩充是**只读**的查看范围，不能用于编辑/删除/恢复/永久删除。
    写操作一律只看默认范围（超管=全校、学院管理员=本院、教研室管理员=本教研室）。
    """
    if principal.data_scope == DataScope.ALL:
        return True
    if (
        principal.data_scope == DataScope.COLLEGE
        and principal.college_id is not None
        and ctx.college_id == principal.college_id
    ):
        return True
    return (
        principal.data_scope == DataScope.DEPARTMENT
        and principal.department_id is not None
        and ctx.department_id == principal.department_id
    )


def can_edit(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """编辑权限与可见范围一致：本人/授权人可编辑，同级管理范围内上级也可编辑。"""
    if principal.is_super:
        return True
    # 2026-10-03：已作废档案任何人都不可再编辑（超管除外，见函数首行）。
    if ctx.status == str(ArchiveStatus.VOID):
        return False
    if ctx.uploader_id == principal.user_id or ctx.responsible_user_id == principal.user_id:
        return True
    if grant_level_allows(ctx.grant_level, "edit"):
        return True
    # 2026-10-01：管理分支只看默认范围（数据扩充来的档案只读）
    if principal.has_permission("archive:update") and _in_default_org_range(principal, ctx):
        return True
    return False


def _can_edit_metadata(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """档案**元数据**编辑权（2026-10-17 用户裁决 B2：**只给管理员 / 被授权人**）。

    - 超管 → True；已作废 → False（超管除外）；
    - `grant_level_allows(ctx.grant_level, "edit")` → True（被授予的编辑权）；
    - `archive:update` **且** 落在**默认**数据范围（学院=本院 / 教研=本室）→ True；
    - ⚠️ **不再包含「本人（uploader / responsible）」** —— 教师对自己负责的档也**只读**
      （裁决 B2：元数据属管理动作，教师只维护内容）。

    与 `can_edit` 的关系：`can_edit` 仍是**内容 / 材料**编辑的唯一口径（本人可编辑），
    本函数只收窄**档案元数据**（名称 / 编号 / 学年 / 负责人 / 说明）——
    能力位 `can_edit_metadata` 与 `update_archive` 的服务层闸门**都调这里**（两道闸门同源）。
    """
    if principal.is_super:
        return True
    if ctx.status == str(ArchiveStatus.VOID):
        return False
    if grant_level_allows(ctx.grant_level, "edit"):
        return True
    return bool(
        principal.has_permission("archive:update")
        and _in_default_org_range(principal, ctx)
    )


def can_delete(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """软删除：本人草稿；或管理范围在内。学院管理员可删除本院归档档案。

    2026-10-03：已作废（void）档案非超管一律不可删除（docs/rbac.md「非超级管理员不能修改
    void 或已永久删除状态档案」）。该判断必须早于 COLLEGE 范围放行，否则对学院管理员是死代码。
    """
    if principal.is_super:
        return True
    # 2026-10-05（需求）：已作废档案也允许删除（原「非超管不可删 void」规则取消）。
    # 2026-10-01：删除只允许默认范围（数据扩充来的档案只读，不能删）
    in_range = _in_default_org_range(principal, ctx)
    if in_range and principal.data_scope == DataScope.COLLEGE:
        return True
    if ctx.status != str(ArchiveStatus.DRAFT):
        return (
            principal.has_permission("task:manage")
            and in_range
            and ctx.status not in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID))
        )
    return (
        ctx.uploader_id == principal.user_id
        or ctx.responsible_user_id == principal.user_id
        or (principal.has_permission("task:manage") and in_range)
    )


def can_delete_archived_archive(
    principal: Principal, archive: Any, ctx: ArchiveAccessContext
) -> bool:
    """档案中心删除的唯一口径：仅未删除的已归档档案，且通过原 can_delete 权限闸。"""
    status = str(getattr(archive.status, "value", archive.status))
    return (
        status == str(ArchiveStatus.ARCHIVED)
        and getattr(archive, "deleted_at", None) is None
        and can_delete(principal, ctx)
    )

def archived_delete_mode(
    principal: Principal, archive: Any, ctx: ArchiveAccessContext
) -> str:
    """已归档档案删除：学院/超管 direct，本组织教研 review，其余 deny。"""
    status = str(getattr(archive.status, "value", archive.status))
    if status != str(ArchiveStatus.ARCHIVED) or getattr(archive, "deleted_at", None) is not None:
        return "deny"
    if can_delete_archived_archive(principal, archive, ctx):
        return "direct"
    if (
        principal.data_scope == DataScope.DEPARTMENT
        and principal.has_permission("archive:delete")
        and _in_default_org_range(principal, ctx)
    ):
        return "review"
    return "deny"

def can_request_delete(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """能否**申请**删除档案（2026-10-01）。

    删除已改为「申请 → 上级审核」，因此申请门槛比直接删除宽：
    - 原本就能直接删的（超管/学院范围/本人草稿…）自然可以申请；
    - 本人上传或负责的档案可以申请；
    - 数据范围内的管理者（学院 / 教研室管理员）可以申请——即使档案已归档。
    最终能否删除由审核人决定，不再由申请人单方决定。
    """
    if can_delete(principal, ctx):
        return True
    if principal.is_super:
        return True
    if ctx.uploader_id == principal.user_id or ctx.responsible_user_id == principal.user_id:
        return True
    return principal.has_permission("archive:delete") and _in_org_range(principal, ctx)


def can_revoke_archive(principal: Principal, archive: Any, ctx: ArchiveAccessContext) -> bool:
    """Phase 207：档案页 / 详情页不再提供整档撤销能力。

    撤销只在维护档案配置 / 项目配置中由管理范围内的管理员执行；教师本人、
    负责人、协作人与超管即使能看档案，也不在档案页获得撤销按钮。
    后端内部配置入口另有独立权限闸门，不复用本能力位。
    """
    _ = (principal, archive, ctx)
    return False


def revoke_blocked_reason(principal: Principal, archive: Any, ctx: ArchiveAccessContext) -> str | None:
    """撤销按钮的阻塞原因；None = 可撤销。"""
    status = str(getattr(archive.status, "value", archive.status))
    if status in (str(ArchiveStatus.ARCHIVED),):
        return "已归档档案不能直接撤销"
    if status in (str(ArchiveStatus.SUBMITTED), "reviewing") or getattr(archive, "review_kind", None):
        return "档案正在审核中，不能直接撤销"
    if status == str(ArchiveStatus.VOID):
        return "档案已撤销"
    if status not in (str(ArchiveStatus.DRAFT), str(ArchiveStatus.REJECTED)):
        return "当前状态不能撤销"
    if not can_revoke_archive(principal, archive, ctx):
        return "撤销只能在维护配置中由管理员操作"
    return None


def can_reopen_archive(principal: Principal, archive: Any, ctx: ArchiveAccessContext) -> bool:
    """2026-11-17：能否把**已归档**档案退回草稿重新编辑（不走版本链审核）。

    口径（服务层闸门与前端能力位 `can_reopen` 同一真源）：

    已归档 ∧ 未删除 ∧ 不在「修改中」（`review_kind` 为空）∧ 维护档案须 `lifecycle_status=active`
    ∧（超管 ∨ 持 `archive:reopen` 且落在**默认**数据范围）。

    与「申请修改」（`archive:amend`）的区别：那条路保留版本链与学院审核；本动作直接把状态
    退回 `draft`，改完仍需重新提交审核归档 —— 适合"归档件填错了、整份退回重填"的场景。
    """
    if archive is None:
        return False
    if getattr(archive, "deleted_at", None) is not None:
        return False
    if str(getattr(archive.status, "value", archive.status)) != str(ArchiveStatus.ARCHIVED):
        return False
    if getattr(archive, "review_kind", None):
        return False
    if str(getattr(archive, "archive_type", "") or "") == str(ArchiveType.MAINTENANCE) and (
        str(getattr(archive, "lifecycle_status", "") or "active") != "active"
    ):
        return False
    if principal.is_super:
        return True
    return principal.has_permission("archive:reopen") and _in_default_org_range(principal, ctx)


def reopen_blocked_reason(
    principal: Principal, archive: Any, ctx: ArchiveAccessContext
) -> str | None:
    """「重新打开」按钮的阻塞原因；None = 可操作。文案直接展示给用户，按原因分流。"""
    if can_reopen_archive(principal, archive, ctx):
        return None
    if getattr(archive, "deleted_at", None) is not None:
        return "已删除档案不能重新打开，请先恢复"
    status = str(getattr(archive.status, "value", archive.status))
    if status == str(ArchiveStatus.VOID):
        return "已作废档案不能重新打开"
    if status != str(ArchiveStatus.ARCHIVED):
        return "只有已归档档案可以重新打开"
    if getattr(archive, "review_kind", None):
        return "档案处于「修改中」，请先提交或废弃本轮修改"
    if str(getattr(archive, "archive_type", "") or "") == str(ArchiveType.MAINTENANCE) and (
        str(getattr(archive, "lifecycle_status", "") or "active") != "active"
    ):
        return "该维护档案已结束维护，不能重新打开"
    return "无权重开该档案（仅超管与本院学院管理员可操作）"


async def reopen_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    reason: str | None,
    meta: dict[str, Any],
) -> ArchiveDetail:
    """把已归档档案退回**草稿**（`archived → draft`），保留版本链与归档产物。

    与原「申请修改」的区别：不生成新版本、不产生审核单；档案重新变成可编辑的草稿，
    改完须重新提交 → 审核 → 归档。动作落操作日志（`UPDATE` + `detail.action=reopen`），
    并推实时刷新信号。

    `archived_at` 清空；`prev_status` / `review_*` 复位，避免残留上一轮审核痕迹。
    """
    archive = await _get_archive(session, archive_id, include_deleted=True)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法操作该档案", ErrorCode.DATA_SCOPE_DENIED)
    if not can_reopen_archive(principal, archive, ctx):
        raise forbidden(
            reopen_blocked_reason(principal, archive, ctx) or "当前档案不能重新打开",
            ErrorCode.FORBIDDEN,
        )
    previous_status = str(getattr(archive.status, "value", archive.status))
    archive.status = str(ArchiveStatus.DRAFT)
    archive.archived_at = None
    archive.review_kind = None
    archive.review_submitter_id = None
    archive.prev_status = None
    archive.edit_pdf_dirty = False
    await session.flush()
    # 退回草稿后任务项完成率会回落，与删除/撤销同样重算。
    await _recalc_for_task_item(session, archive.task_item_id)
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={"action": "reopen", "from_status": previous_status, "to_status": "draft",
                "reason": reason or ""},
        meta=meta,
    )
    await _emit_archives(session, archive, action="updated")
    return await _to_detail(session, archive)


def can_claim_archive(principal: Principal, archive: Any, ctx: ArchiveAccessContext) -> bool:
    """2026-11-17：教研室主任能否把**院系级未分配**档案认领到本室。

    口径：档案 `assign_status='unassigned'` ∧ 未删除 ∧ 与操作人同学院
    ∧ 操作人是**教研室范围**（`DEPARTMENT` + 有 `department_id`）。

    认领 = 把 `department_id` 改成本室、`assign_status` 置 `assigned`；
    档案随之进入本室（此后只有本室能写，别室看不到）。
    """
    if archive is None or getattr(archive, "deleted_at", None) is not None:
        return False
    if str(getattr(archive, "assign_status", "assigned") or "assigned") != "unassigned":
        return False
    if principal.data_scope != DataScope.DEPARTMENT or principal.department_id is None:
        return False
    return principal.college_id is not None and ctx.college_id == principal.college_id


def claim_blocked_reason(
    principal: Principal, archive: Any, ctx: ArchiveAccessContext
) -> str | None:
    """「认领到本室」按钮的阻塞原因；None = 可认领。"""
    if can_claim_archive(principal, archive, ctx):
        return None
    if archive is None:
        return "档案不存在"
    if getattr(archive, "deleted_at", None) is not None:
        return "已删除档案不能认领"
    if str(getattr(archive, "assign_status", "assigned") or "assigned") != "unassigned":
        return "该档案已分配到教研室，无需认领"
    if principal.data_scope != DataScope.DEPARTMENT or principal.department_id is None:
        return "只有教研室管理员可以认领院系级档案"
    if principal.college_id != ctx.college_id:
        return "不能认领其他院系的档案"
    return "当前不可认领"


async def claim_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    meta: dict[str, Any],
) -> ArchiveDetail:
    """把院系级未分配档案**认领到本室**（`unassigned → assigned`，归属改成本室）。

    2026-11-17：档案按组织分级保存 —— 院系保存院系的档案、教研室保存本室的档案，
    彼此独立。院系级档案先落在公共池（`assign_status='unassigned'`），由教研室主任认领。
    """
    archive = await _get_archive(session, archive_id, include_deleted=True)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法操作该档案", ErrorCode.DATA_SCOPE_DENIED)
    if not can_claim_archive(principal, archive, ctx):
        raise forbidden(
            claim_blocked_reason(principal, archive, ctx) or "当前档案不能认领",
            ErrorCode.FORBIDDEN,
        )
    previous_department = int(archive.department_id)
    archive.department_id = int(principal.department_id or 0)
    archive.assign_status = "assigned"
    archive.updated_at = dt.datetime.now(tz=dt.UTC)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "action": "claim",
            "from_department_id": previous_department,
            "to_department_id": archive.department_id,
        },
        meta=meta,
    )
    await _emit_archives(session, archive, action="updated")
    return await _to_detail(session, archive)


def can_restore(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """恢复：学院及以上范围；更窄范围不放行（路由层已限定恢复权限码）。"""
    if principal.is_super:
        return True
    return principal.data_scope == DataScope.COLLEGE and (
        principal.college_id is not None and ctx.college_id == principal.college_id
    )


def can_purge(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """永久删除：超管；或学院管理员删除本院内档案。"""
    if principal.is_super:
        return True
    return principal.data_scope == DataScope.COLLEGE and (
        principal.college_id is not None and ctx.college_id == principal.college_id
    )


def can_purge_deleted(principal: Principal, archive: Any, ctx: ArchiveAccessContext) -> bool:
    """已删除档案的永久删除能力位：权限码 + 删除态 + 数据范围三层同源。"""
    return (
        principal.has_permission("archive:purge")
        and getattr(archive, "deleted_at", None) is not None
        and can_purge(principal, ctx)
    )


def can_download(principal: Principal, ctx: ArchiveAccessContext) -> bool:
    """下载：先可见，再按组织范围/本人/协作成员/任务项负责人/`DOWNLOAD` 授权放行。

    Phase 70：项目档案**协作人**（`archive_member`）能看就能下载 —— 否则「已归档」
    页签的「下载」按钮对协作人恒 403，与「自己协作的档案也能看」自相矛盾。
    """
    if not can_view(principal, ctx):
        return False
    if _in_org_range(principal, ctx):
        return True
    if ctx.uploader_id == principal.user_id or ctx.responsible_user_id == principal.user_id:
        return True
    if principal.user_id in ctx.member_user_ids:
        return True
    if ctx.item_responsible_id == principal.user_id:
        return True
    return grant_level_allows(ctx.grant_level, "download")


# Phase 100 §4：**整档下载**（当前版本 / 整档 ZIP / 批量）被禁止的档案状态。
# 「填报中」（draft）的材料还在改 —— 整档基线不稳定，禁止整档下载；
# 提交（submitted）/ 归档（archived）/ 作废（void）放行，再由 `can_download()` 判数据范围。
# Phase 200：`rejected` 不再写入，挡板只剩 `draft`（存量 `rejected` 生产库为 0）。
_DOWNLOAD_BLOCKED_STATUSES = (str(ArchiveStatus.DRAFT),)


@dataclass(frozen=True)
class RejectPlan:
    """一次「退回」的档案终态与连带动作（Phase 200 §6）。

    `kind` 只用于日志 / 断言可读性，不落库。
    """

    status: str
    reset_members: bool
    kind: str


def plan_reject_outcome(
    *, review_kind: str | None, prev_status: str | None
) -> RejectPlan:
    """退回后的档案终态（**纯函数**，可脱离数据库直测）。

    ```text
    删除申请 ARCHIVE_DELETE  → prev_status（通常 archived），**不动项目协作人**
    首次提交 / 编辑 / 无标记   → draft，项目协作人回 returned
    ```

    `ARCHIVE_AMEND`（归档后修改）**不在本表** —— 它由 `_review_amend()` 单独处理
    （退回 = 取消本轮修改、档案保持 `archived`），在 `review_archive()` 里已提前分流。

    Phase 200 之前的口径是「退回 → `rejected`」，导致一个**长期业务状态**被用来
    表示一次**瞬时动作**：项目档案退回后再也回不到草稿，`ARCHIVE_SUBMITTABLE_STATUSES`
    还得把 `rejected` 也当成可提交态。现在 `rejected` 只留在 `review_record` 里。
    """
    if review_kind == REVIEW_KIND_DELETE:
        return RejectPlan(
            status=str(prev_status or ArchiveStatus.ARCHIVED),
            reset_members=False,
            kind="delete",
        )
    return RejectPlan(
        status=str(ArchiveStatus.DRAFT),
        reset_members=True,
        kind="submit",
    )

# Phase 168：整档下载被状态挡住时的**统一文案** —— 接口 403 与列表卡片 tooltip
# 必须是同一句（否则「列表说 A、点了报 B」）。
DOWNLOAD_BLOCKED_MESSAGE = "档案处于填报中，暂不可整档下载；请等提交归档后再下载"

# Phase 168：**可删状态集合**从 `delete_or_request()` 的局部变量提到模块级 ——
# 列表的 `delete_mode` 与删除接口共用这一份（改口径时只改一处）。
_DELETABLE_STATUSES = frozenset(
    {
        str(ArchiveStatus.ARCHIVED),
        str(ArchiveStatus.DRAFT),
        str(ArchiveStatus.REJECTED),
        str(ArchiveStatus.VOID),
        str(ArchiveStatus.SUBMITTED),
    }
)


def download_blocked_reason(archive: Any) -> str | None:
    """整档下载是否被**状态**挡住（Phase 100 §4）：被挡返回原因码，放行返回 `None`。"""
    if archive is None:
        return "archive_not_found"
    status = str(getattr(archive.status, "value", archive.status))
    if status in _DOWNLOAD_BLOCKED_STATUSES:
        return "download_while_filling"
    return None


async def can_download_archive(
    session: AsyncSession, *, principal: Principal, archive: Any
) -> tuple[bool, str | None]:
    """**整档下载**的唯一裁决（Phase 100 §4）：`(可否, 阻止原因中文)`。

    `GET /archives/{id}/download`、`POST /archives/batch-download`、
    `GET /archives/{id}/bundle-download` 三处第 1 关**同源**：
    状态闸（`draft` / `rejected` → 拒绝）+ `can_download()` 数据范围闸。

    ⚠️ 与**逐材料**的预览 / 下载（`_entry_reads.can_download`）是两码事 ——
    协作人未归档时仍可下载**自己**的材料；被禁的只有「把整档打包带走」。

    Phase 168：判定本体抽到 `decide_download_archive()`，列表卡片的能力位
    （`ArchiveRead.can_download`）复用同一份 —— 前端不再自己拼 `draft/rejected`。

    ⚠️ **前置判定（不存在 / 已删除 / 填报中）必须在建上下文之前**：这三条不看数据范围，
    旧实现也是先判状态再查库。Phase 100 的
    `test_can_download_archive_rejects_filling_status_without_query` 就钉着这条 ——
    「填报中不下载」不该为了一次拒绝去查授权 / 任务项 / 成员。
    """
    pre = download_precheck(archive)
    if pre is not None:
        return pre
    ctx = await _context_for(session, principal, archive)
    return decide_download_archive(principal, archive, ctx)


def download_precheck(archive: Any) -> tuple[bool, str | None] | None:
    """整档下载**不需要查询**的前置判定（Phase 168）。

    `None` = 继续判数据范围；否则直接返回 `(可否, 原因)`。
    放在这里是为了让接口与列表能力位共用同一段前置（顺序也一致）。
    """
    if archive is None:
        return False, "档案不存在"
    # 已软删的档案拿不到整档（接口侧 `_get_archive()` 本就不含已删除 → 404；
    # 列表侧把这条显式化，免得卡片上留一个点了必然失败的「下载」）
    if getattr(archive, "deleted_at", None) is not None:
        return False, "档案已删除，不可下载"
    if download_blocked_reason(archive) is not None:
        return False, DOWNLOAD_BLOCKED_MESSAGE
    return None


def decide_download_archive(
    principal: Principal,
    archive: Any,
    ctx: ArchiveAccessContext,
) -> tuple[bool, str | None]:
    """整档下载的**纯判定**（Phase 168）：接口与列表能力位**同一真源**。

    顺序与 `can_download_archive()` 完全一致，只把「装配上下文」留给调用方
    （列表页一次批量装配 `ctx`，避免每行查一次授权 / 任务项 / 成员）。
    """
    pre = download_precheck(archive)
    if pre is not None:
        return pre
    if not can_download(principal, ctx):
        return False, "无权下载该档案"
    return True, None


def decide_delete_archive(
    principal: Principal,
    archive: Any,
    ctx: ArchiveAccessContext,
    *,
    reviewer_count: int | None = None,
) -> tuple[str, str | None]:
    """档案删除的**模式判定**（Phase 168）：`(direct|review|deny, 阻止原因)`。

    与 `delete_or_request()` 的闸门**逐条同源**（顺序也一致）：

    ```text
    1. 状态不在可删集合 → deny（「当前状态的档案不能删除」）
    2. 连「申请」资格都没有 → deny（「无权删除该档案」）
    3. 审核中 → deny（delete_or_request 抛 409「请先完成当前审核」）
    4. can_delete() → direct（超管 / 学院本院 / 本人草稿…）
    5. 其余 → review；但**没有审核人**时 delete_or_request 会 400
       （「未配置审核人，不能申请删除」）→ 这里提前 deny，避免「按钮能点一点就报错」
    ```

    `reviewer_count` 由调用方批量解析后传入（列表页按
    `(submitter, college, department)` 缓存一次）；传 `None` 表示「尚未解析」，
    此时按「有审核人」保守处理 —— 只用在不需要精确模式的场景。
    """
    if archive is None:
        return "deny", "档案不存在"
    if getattr(archive, "deleted_at", None) is not None:
        return "deny", "档案已删除"
    status = str(getattr(archive.status, "value", archive.status))
    if status not in _DELETABLE_STATUSES:
        return "deny", "当前状态的档案不能删除"
    if not can_request_delete(principal, ctx):
        return "deny", "无权删除该档案"
    # delete_or_request() 对「审核中」直接 409（含删除审核自身在跑的情况）
    if status == str(ArchiveStatus.SUBMITTED):
        return "deny", "该档案正在审核流程中，请先完成当前审核"
    if can_delete(principal, ctx):
        return "direct", None
    if reviewer_count == 0:
        return "deny", "未配置审核人，不能申请删除"
    return "review", None


def status_marker_allowed(principal: Principal, target_status: str) -> bool:
    """标记 `archived`/`void`（影响统计口径）需要学院及以上数据范围。"""
    if target_status not in ELEVATED_STATUSES:
        return True
    return principal.is_super or principal.data_scope in (DataScope.ALL, DataScope.COLLEGE)


def check_archive_no_format(
    value: str, *, pattern: str | None = None, max_length: int = 100
) -> str | None:
    """编号格式校验，返回不通过原因；通过返回 None。"""
    if not value or not value.strip():
        return REASON_EMPTY
    if value != value.strip():
        return REASON_INVALID_FORMAT
    if len(value) > max_length:
        return REASON_TOO_LONG
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return REASON_INVALID_FORMAT
    if pattern and not re.fullmatch(pattern, value):
        return REASON_INVALID_FORMAT
    return None


def _is_college_scoped(duplicate_scope: Any) -> bool:
    return str(duplicate_scope or "GLOBAL").upper() == "COLLEGE"


# --------------------------------------------------------------------------- #
# 装配与装配辅助
# --------------------------------------------------------------------------- #
async def _get_archive(
    session: AsyncSession, archive_id: int, *, include_deleted: bool = False
) -> Archive:
    archive = await archive_repository.get_by_id(
        session, archive_id, include_deleted=include_deleted
    )
    if archive is None:
        raise not_found("档案不存在", ErrorCode.ARCHIVE_NOT_FOUND)
    return archive


async def _contexts_for(
    session: AsyncSession, principal: Principal, archives: list[Archive]
) -> dict[int, ArchiveAccessContext]:
    """批量装配访问上下文：授权与任务项负责人各查一次，避免 N+1。"""
    if not archives:
        return {}
    ids = [a.id for a in archives]
    levels = await archive_grant_repository.valid_levels_for_user(
        session, principal.user_id, ids
    )
    item_ids = sorted({a.task_item_id for a in archives if a.task_item_id})
    item_responsible: dict[int, int] = {}
    if item_ids:
        items = await task_repository.items_by_ids(session, item_ids)
        item_responsible = {item.id: item.responsible_user_id for item in items}
    # Phase 70：一次性查这批档案的成员 user_id，装配「协作可见」上下文（避免 N+1）。
    member_map: dict[int, set[int]] = {}
    member_rows = (
        await session.execute(
            select(ArchiveMember.archive_id, ArchiveMember.user_id).where(
                ArchiveMember.archive_id.in_(ids)
            )
        )
    ).all()
    for archive_id, user_id in member_rows:
        member_map.setdefault(int(archive_id), set()).add(int(user_id))
    return {
        a.id: ArchiveAccessContext(
            college_id=a.college_id,
            department_id=a.department_id,
            uploader_id=a.uploader_id,
            responsible_user_id=a.responsible_user_id,
            status=a.status,
            grant_level=levels.get(a.id),
            item_responsible_id=item_responsible.get(a.task_item_id or 0),
            member_user_ids=frozenset(member_map.get(int(a.id), set())),
            assign_status=str(getattr(a, "assign_status", "assigned") or "assigned"),
        )
        for a in archives
    }


async def _context_for(
    session: AsyncSession, principal: Principal, archive: Archive
) -> ArchiveAccessContext:
    return (await _contexts_for(session, principal, [archive]))[archive.id]


async def batch_archive_capabilities(
    session: AsyncSession,
    *,
    principal: Principal,
    archives: list[Any],
    need_delete_mode: bool = True,
) -> dict[int, dict[str, Any]]:
    """批量装配列表卡片能力位：下载 + 已归档删除，无 N+1。

    Phase 195 起普通删除只允许“未删除的已归档档案”，不再使用删除申请 / 审核
    模式；`need_delete_mode` 仅保留参数兼容。
    """
    _ = need_delete_mode
    if not archives:
        return {}
    ctxs = await _contexts_for(session, principal, archives)
    result: dict[int, dict[str, Any]] = {}
    for archive in archives:
        ctx = ctxs[int(archive.id)]
        download_ok, download_reason = decide_download_archive(principal, archive, ctx)
        delete_mode = archived_delete_mode(principal, archive, ctx)
        delete_ok = delete_mode != "deny"
        status = str(getattr(archive.status, "value", archive.status))
        if delete_ok:
            delete_reason = None
        elif getattr(archive, "deleted_at", None) is not None:
            delete_reason = "档案已删除"
        elif status != str(ArchiveStatus.ARCHIVED):
            delete_reason = "仅已归档档案可删除"
        else:
            delete_reason = "无权删除该档案"
        result[int(archive.id)] = {
            "can_delete": delete_ok,
            "delete_mode": delete_mode,
            "delete_blocked_reason": delete_reason,
            "can_purge": can_purge_deleted(principal, archive, ctx),
            "can_revoke_archive": can_revoke_archive(principal, archive, ctx),
            "revoke_blocked_reason": revoke_blocked_reason(principal, archive, ctx),
            "can_download": download_ok,
            "download_blocked_reason": download_reason,
        }
    return result

async def _ensure_purge_ready(
    session: AsyncSession,
    principal: Principal,
    archive: Archive,
    *,
    allow_admin_scope: bool = False,
) -> None:
    # 2026-10-05：项目模块「删除记录」允许受控的学院/教研管理员永久删除
    # （组织范围由调用方 _load_project_for_admin 强制，这里只校验项目写权限）。
    if allow_admin_scope:
        if principal.is_super or set(
            {"maintenance:project:dispatch", "maintenance:project:config", "maintenance:override"}
        ) & set(principal.permissions):
            return
        raise forbidden("无权删除该项目记录", ErrorCode.DATA_SCOPE_DENIED)
    ctx = await _context_for(session, principal, archive)
    if not can_purge(principal, ctx):
        raise forbidden("仅超级管理员可永久删除档案", ErrorCode.DATA_SCOPE_DENIED)


def _primary_role_code(roles: list[Any]) -> str | None:
    order = {"SUPER_ADMIN": 4, "COLLEGE_ADMIN": 3, "DEPARTMENT_ADMIN": 2, "TEACHER": 1}
    if not roles:
        return None
    return max((str(role.code) for role in roles), key=lambda code: order.get(code, 0))


# Phase 54：档案生成来源**唯一口径**（前后端与导出共用）。
#
# ```text
# maintenance  维护生成  由维护档案配置生成（maintenance_item_id 非空）
# project      项目生成  由项目档案流程生成（project_id 非空）
# manual       手工上传  用户自己主动上传（上面两者皆空）
# ```
# 历史年度任务链路（仅 task_item_id）已淘汰，统一归入「维护生成」，不再出现第四种来源名。
#
# Phase 198：SQL 筛选（`archive_repository._apply_filters` 的 source 分支）与本文件
# `archive_source()` **逐项等价、严格互斥**。改判据必须同时改两处，否则会出现
# 「页面显示维护生成、筛选却按手工上传命中」这类分叉。
SOURCE_MANUAL = "manual"
SOURCE_MAINTENANCE = "maintenance"
SOURCE_PROJECT = "project"

# 搜索／导出接口共用的 `source` 查询参数白名单（Phase 198）。
# 两处 `Query(pattern=...)` 一律引用本常量，禁止各写一份字面量 —— 历史上正是两份
# `^(annual|adhoc|task|manual)$` 与展示口径分叉，导致「选手工上传却返回 164 条维护档案」。
SOURCE_FILTER_PATTERN = "^(manual|maintenance|project)$"


def archive_source(archive: Any) -> str:
    """档案来源（三选一）：维护生成 / 项目生成 / 手工上传。

    Phase 64：维护档案的主判据改为 **`series_key` 非空**（新模型的稳定分组键）。
    刻意**不**用 `archive_type == MAINTENANCE`（该列默认值就是 MAINTENANCE，
    手工上传的档案也取默认值 → 会把手工上传误判成维护生成）。
    """
    if getattr(archive, "series_key", None):
        return SOURCE_MAINTENANCE
    if getattr(archive, "maintenance_item_id", None) is not None:
        return SOURCE_MAINTENANCE
    if getattr(archive, "project_id", None) is not None:
        return SOURCE_PROJECT
    if getattr(archive, "task_item_id", None) is not None:
        # 旧任务链路遗留数据：任务性质等同维护归档，不再单列「任务生成」
        return SOURCE_MAINTENANCE
    return SOURCE_MANUAL


def _is_maintenance_series(archive: Any) -> bool:
    """**真维护档案**判定：`series_key` 非空（Phase 64 新模型）或 `maintenance_item_id` 非空（存量）。

    刻意**不**包含：
    - `archive_type == MAINTENANCE` —— 该列默认值就是 MAINTENANCE，手工上传也取默认值；
    - 旧任务链路 `task_item_id` —— 那是历史任务档案，本次只隔离维护档案，不动其审核行为。

    注意：**来源判定** `archive_source()` 把 `task_item_id` 归「维护生成」，与本函数是两套
    语义（一个答「算不算真维护档案」，一个答「页面上算什么来源」），不要合并。
    """
    if getattr(archive, "series_key", None):
        return True
    return getattr(archive, "maintenance_item_id", None) is not None


def _reject_maintenance_review(archive: Any) -> None:
    """Phase 64：维护档案**不走审核流程** → 提交/审核/修改申请入口一律 400。

    Phase 73 §5.2 放宽：**已归档**维护档案放行 amend 两段式（归档后教研/学院
    管理员修改必须走审核——`request_amend` → 修改中 → `submit_amend` → 学院审核）。
    未归档维护档案的正确修改路径仍是「填报页直接保存」→ 每次保存新增一条
    `archive_revision`（见 `archive_entry_service`）。项目档案与手工上传档案不受影响。

    Phase 83 §1.1（**纠错记录**）：本函数**不是**「提交修改」403 的根因 ——
    amend 三兄弟（`request_amend` / `submit_amend` / `_review_amend`）全部落在下面
    两个提前 `return` 里（`status=archived`、`review_kind ∈ {AMEND_DRAFT, AMEND}`），
    本链路根本不触发；且即使触发它抛的是 **400**（`bad_request`）而不是 403。
    真正的 403 是路由依赖 `_amend_submit_checker`（缺权限码）与 `submit_amend` 的
    **申请人本人**校验 —— 两者的修法是「登记资格用能力位下发」（见 `can_submit_amend`），
    **不要**改本函数的放行范围。
    """
    if not _is_maintenance_series(archive):
        return
    status = str(getattr(archive.status, "value", archive.status))
    if status == str(ArchiveStatus.ARCHIVED):
        return  # Phase 73：已归档维护档案允许走修改审核
    # Phase 78 §2.4：归档修改两段式的**审核中**态（`submit_amend` 置
    # `review_kind=ARCHIVE_AMEND` / `ARCHIVE_AMEND_DRAFT`、`status=submitted`）也放行 ——
    # 否则学院审核时会被这里 400 挡死（`review_archive` / `_review_amend` 都会调本函数）。
    kind = str(getattr(archive, "review_kind", None) or "")
    if kind in (REVIEW_KIND_AMEND_DRAFT, REVIEW_KIND_AMEND):
        return
    raise bad_request(
        "维护档案不走审核流程；请在填报页直接保存，每次保存生成一个新版本",
        ErrorCode.INVALID_PARAMETER,
    )


def can_submit_amend(principal: Principal, archive: Any) -> bool:
    """Phase 83：「归档后修改」的**提交资格**（能力位与服务层闸门的**单一真源**）。

    与 `submit_amend()` 的前置校验**逐字同源**：

      1. 档案处于「修改中」（`review_kind == ARCHIVE_AMEND_DRAFT`）；
      2. `review_submitter_id`（进「修改中」的那个人）**就是当前人**。

    刻意**不给超管开后门** —— `submit_amend` 现有口径是「只有申请本人能提交」，
    超管若非申请人一样 403；能力位必须与之一致，否则前端就是「按钮能点、一点 403」
    （Phase 81 §5 的教训）。

    同步纯函数、零额外查询：`_archive_capabilities()`（档案详情）与
    `form_service._instance_read()`（填报页）两处装配共用它。
    """
    if archive is None:
        return False
    if str(getattr(archive, "review_kind", None) or "") != REVIEW_KIND_AMEND_DRAFT:
        return False
    applicant = getattr(archive, "review_submitter_id", None)
    return applicant is not None and int(applicant) == int(principal.user_id)


def has_pending_amend(archive: Any) -> bool:
    """Phase 102 §4.2：档案是否处于「归档后修改草稿」态（`review_kind=ARCHIVE_AMEND_DRAFT`）。

    纯**档案状态位**（与登录人无关）—— 详情主按钮「提交修改 / 提交修改并审核」的
    第一道显隐依据；「是不是本人」再由 `can_submit_amend()` 判一次。
    """
    if archive is None:
        return False
    return str(getattr(archive, "review_kind", None) or "") == REVIEW_KIND_AMEND_DRAFT


def can_discard_amend(principal: Principal, archive: Any) -> bool:
    """Phase 102 §4.2：能否**废弃**本轮「归档后修改」（恢复修改前内容 + 清 review 状态）。

    与 `can_submit_amend()` **同口径**（同一状态 + 同一人）：能提交的人才能废弃；
    刻意**不给超管开后门** —— 超管若非申请人一样 403，避免「超管能废弃别人的修改中草稿」。
    """
    return can_submit_amend(principal, archive)


def _submitter_id(archive: Archive) -> int:
    """实际提交人：优先 `review_submitter_id`（提交审核时落库），否则回退 `uploader_id`。"""
    submitter: int | None = getattr(archive, "review_submitter_id", None)
    return int(submitter) if submitter else int(archive.uploader_id)


def _to_read(
    archive: Archive,
    *,
    category_names: dict[int, str],
    category_codes: dict[int, str],
    dept_names: dict[int, str],
    labels: dict[int, tuple[str, str]],
    roles_map: dict[int, list[Any]],
    version_counts: dict[int, int],
    task_kinds: dict[int, str] | None = None,
    conversion_status: dict[int, str | None] | None = None,
    template_codes: set[str] | None = None,
) -> ArchiveRead:
    category_code = category_codes.get(archive.category_id)
    return ArchiveRead(
        id=archive.id,
        name=archive.name,
        archive_no=archive.archive_no,
        # Phase 34：维护档案 / 项目档案（历史档案无类型时为 None）
        archive_type=archive.archive_type,
        category_id=archive.category_id,
        category_name=category_names.get(archive.category_id),
        # Phase 222：栏目编码 + 是否有 word 空白表模板 —— 前端「材料清单」据此给
        # 「下载空白表模板」入口（文件上传类档案没有在线表格，模板就是唯一的填报载体）。
        category_code=category_code,
        has_template=bool(category_code and category_code in (template_codes or set())),
        college_id=archive.college_id,
        college_name=dept_names.get(archive.college_id),
        department_id=archive.department_id,
        department_name=dept_names.get(archive.department_id),
        year=archive.year,
        responsible_user_id=archive.responsible_user_id,
        responsible_name=labels.get(archive.responsible_user_id, (None, None))[1],
        responsible_role=_primary_role_code(roles_map.get(archive.responsible_user_id, [])),
        uploader_id=archive.uploader_id,
        uploader_name=labels.get(archive.uploader_id, (None, None))[1],
        uploader_role=_primary_role_code(roles_map.get(archive.uploader_id, [])),
        # 2026-11-17：分配状态（unassigned = 院系级公共池，列表显示「未分配」）
        assign_status=str(getattr(archive, "assign_status", "assigned") or "assigned"),
        # 提交人：审核链申请人；没有申请记录的旧数据回退到上传人
        submitter_id=_submitter_id(archive),
        submitter_name=(labels.get(_submitter_id(archive)) or (None, None))[1],
        submitter_role=_primary_role_code(roles_map.get(_submitter_id(archive), [])),
        task_item_id=archive.task_item_id,
        # 2026-09-30：来源细分——年度任务/临时任务由所属任务的 kind 决定
        task_kind=(task_kinds or {}).get(archive.task_item_id) if archive.task_item_id else None,
        # Phase 54：统一的生成来源（手工上传 / 维护生成 / 项目生成）
        source=archive_source(archive),
        review_kind=getattr(archive, "review_kind", None),
        status=ArchiveStatus(archive.status),
        description=archive.description,
        current_version_id=archive.current_version_id,
        version_count=version_counts.get(archive.id, 0),
        current_version_status=(conversion_status or {}).get(archive.id),
        created_at=archive.created_at,
        updated_at=archive.updated_at,
        deleted_at=archive.deleted_at,
    )


async def _to_reads(session: AsyncSession, archives: list[Archive]) -> list[ArchiveRead]:
    if not archives:
        return []
    # 2026-09-30 修复（P0）：先刷新**属性已过期**的实例。
    # 写路径（confirm_archive / submit / review / update …）改字段后 `flush()`，
    # server_default / onupdate 列（updated_at 等）会被标记为过期；随后构造
    # ArchiveRead 时读这些属性会在**同步**上下文触发懒加载 IO →
    # sqlalchemy.exc.MissingGreenlet → 接口 500（实测「确认归档」必现）。
    from sqlalchemy import inspect as sa_inspect

    for _a in archives:
        if sa_inspect(_a).expired_attributes:
            await session.refresh(_a)
    ids = [a.id for a in archives]
    task_kinds = await task_repository.kinds_for_items(
        session, [a.task_item_id for a in archives if a.task_item_id is not None]
    )
    # Phase 222：一次查出「栏目名 + 栏目编码」，编码供前端下载该条目的 word 空白表模板
    category_meta = await category_repository.get_names_and_codes(
        session, [a.category_id for a in archives]
    )
    category_names = {cid: meta[0] for cid, meta in category_meta.items()}
    category_codes = {cid: meta[1] for cid, meta in category_meta.items()}
    # 模板是磁盘文件，一批只列一次目录（81 个 code）
    template_codes = category_template_service.available_codes()
    dept_names = await user_repository.names_for_departments(
        session, [i for a in archives for i in (a.college_id, a.department_id)]
    )
    user_ids = [
        i
        for a in archives
        for i in (a.responsible_user_id, a.uploader_id, _submitter_id(a))
        if i is not None
    ]
    labels = await user_repository.user_labels(session, user_ids)
    roles_map = await user_repository.roles_for_users(session, user_ids)
    version_counts = await archive_repository.count_versions(session, ids)
    # Phase 23 A4：一次查询装配全部行的转换状态（不再依赖前端拿不到的 current_version）
    conversion_status = await archive_file_repository.conversion_status_by_archives(session, ids)
    return [
        _to_read(
            a,
            category_names=category_names,
            category_codes=category_codes,
            dept_names=dept_names,
            labels=labels,
            roles_map=roles_map,
            version_counts=version_counts,
            task_kinds=task_kinds,
            conversion_status=conversion_status,
            template_codes=template_codes,
        )
        for a in archives
    ]


def _archive_has_form(
    archive: Archive, *, has_online_form: bool, batch_has_form: bool = False
) -> bool:
    """该档案**是否「有表」**（决定「材料清单」页签显隐）。

    - **项目档案**：沿用 `has_online_form`（有在线表格通道）—— 不按「已有材料」判，
      否则仅附件型项目档案的「上传即建材料」通道（Phase 88 §2.1）会失效；
    - **维护档案**：只看 `series_key` 的 `:form=N`（**唯一判据**，Phase 76 §2.3 真源不变）：
      a. `:form=N`（N>0）→ 有表；
      b. `:form=0`（仅附件型，**刻意配置**）→ 无表；
      c. 无 `:form=` 段 → 无表（Phase 92 §F.C 起**不再**回退「已有材料」）。

    Phase 92 §F.C：原「无 `:form=` 段 + 已有 `maintenance_item` → 有表」的兜底**已删除** ——
    它服务的是手动上传建出的维护档案（`series_key IS NULL`）；经 §F.B 软删归零 +
    §F.A 关闭「手动建维护档案」入口后，该分支成为**死路径**（生产库实测
    `archive_type='MAINTENANCE' AND series_key IS NULL AND deleted_at IS NULL` = 0）。
    随之函数由 async 改回 **sync**：唯一的一处查库（`archive_has_entries`）随兜底一起移除。

    ⚠️ **保留** PROJECT 的 `batch_has_form`：那是 §3.3 的**学院下发批次**修复
    （`task_batch.form_ids`，与 `series_key` / 本节前置**无关**）；删了会退回
    「有表项目档案被判成仅附件型」的老 bug。

    抽成独立纯函数以便直测 —— 装配点（`_to_detail`）本身要打库，不适合单测。
    """
    from app.services import archive_entry_service

    if not archive_entry_service.is_maintenance_archive(archive):
        # Phase 92 §3.3 修订（紧急修）：项目档案的"配置表"可能**只存在于学院下发的批次**里
        # （`task_batch.form_ids`），此时档案还没有任何表单实例 → 只看 has_online_form 会误判成
        # "仅附件型"，前端就给「上传文件」而不是「+ 新增材料」。batch_has_form 由装配点算好传进来。
        return bool(has_online_form or batch_has_form)
    series_key = getattr(archive, "series_key", None)
    return archive_entry_service.parse_series_form_id(series_key) is not None


async def _to_detail(session: AsyncSession, archive: Archive) -> ArchiveDetail:
    base = (await _to_reads(session, [archive]))[0]
    current_version: VersionBrief | None = None
    if archive.current_version_id:
        version = await archive_file_repository.get_version(
            session, archive.current_version_id, include_deleted=True
        )
        if version is not None:
            files = await archive_file_repository.files_by_ids(session, [version.file_id])
            file_record = files.get(version.file_id)
            labels = await user_repository.user_labels(session, [version.uploader_id])
            current_version = VersionBrief(
                id=version.id,
                version_no=version.version_no,
                file_name=version.file_name,
                file_size=version.file_size,
                file_type=version.file_type,
                uploader_id=version.uploader_id,
                uploader_name=labels.get(version.uploader_id, (None, None))[1],
                file_id=version.file_id,
                conversion_status=(
                    file_record.conversion_status if file_record is not None else None
                ),
                conversion_error=(
                    file_record.conversion_error if file_record is not None else None
                ),
                form_instance_id=(
                    (getattr(version, "source_ref", None) or {}).get(
                        "form_instance_id"
                    )
                    or None
                ),
                created_at=version.created_at,
            )

    task_item: TaskItemBrief | None = None
    if archive.task_item_id:
        items = await task_repository.items_by_ids(session, [archive.task_item_id])
        if items:
            item = items[0]
            labels = await user_repository.user_labels(session, [item.responsible_user_id])
            item_roles = await user_repository.roles_for_users(
                session, [item.responsible_user_id]
            )
            task_item = TaskItemBrief(
                id=item.id,
                item_no=item.item_no,
                title=item.title,
                responsible_user_id=item.responsible_user_id,
                responsible_name=labels.get(item.responsible_user_id, (None, None))[1],
                responsible_role=_primary_role_code(
                    item_roles.get(item.responsible_user_id, [])
                ),
                status=item.status,
            )

    # Phase 23 A4：版本链（版本号倒序）；转换状态经 file_id 批量装配
    versions: list[VersionBrief] = []
    version_rows = await archive_file_repository.list_versions(session, archive.id)
    if version_rows:
        file_map = await archive_file_repository.files_by_ids(
            session, [v.file_id for v in version_rows if v.file_id]
        )
        uploader_labels = await user_repository.user_labels(
            session, [v.uploader_id for v in version_rows]
        )
        uploader_roles = await user_repository.roles_for_users(
            session, [v.uploader_id for v in version_rows]
        )
        for version in version_rows:
            file_record = file_map.get(version.file_id)
            versions.append(
                VersionBrief(
                    id=version.id,
                    version_no=version.version_no,
                    file_name=version.file_name,
                    file_size=version.file_size,
                    file_type=version.file_type,
                    uploader_id=version.uploader_id,
                    uploader_name=uploader_labels.get(version.uploader_id, (None, None))[1],
                    uploader_role=_primary_role_code(
                        uploader_roles.get(version.uploader_id, [])
                    ),
                    file_id=version.file_id,
                    conversion_status=(
                        file_record.conversion_status if file_record is not None else None
                    ),
                    conversion_error=(
                        file_record.conversion_error if file_record is not None else None
                    ),
                    form_instance_id=(
                        (getattr(version, "source_ref", None) or {}).get(
                            "form_instance_id"
                        )
                        or None
                    ),
                    created_at=version.created_at,
                )
            )
    instance_condition = (
        ArchiveFormInstance.task_item_id == archive.task_item_id
        if archive.task_item_id is not None
        else ArchiveFormInstance.archive_id == archive.id
    )
    has_online_form = (
        await session.execute(
            select(ArchiveFormInstance.id).where(instance_condition).limit(1)
        )
    ).scalar_one_or_none() is not None
    # Phase 74 §3.1：维护档案的**截止日期** = 该档案下全部材料 `max(deadline)`
    # （无材料 / 全部未设 → None → 前端「未设截止」）；项目档案恒 None。
    # 懒导入与本文件既有做法一致（见下方 `archive_entry_service` 的另一处懒导入）。
    deadline: dt.date | None = None
    from app.services import archive_entry_service

    is_maintenance = archive_entry_service.is_maintenance_archive(archive)
    if is_maintenance:
        deadline = await archive_entry_service.max_item_deadline(session, int(archive.id))
    # Phase 76 §2.3：`has_form` 口径收敛到 `_archive_has_form`。
    # Phase 92 §F.C：已改回**同步纯函数** —— 维护档案的「已有材料」兜底删除后不再需要查库。
    # Phase 92 §3.3 修订（紧急修）：项目档案「有表」= 有在线实例 **或** 学院下发的批次里有表。
    # 与 archive_entry_service._resolve_archive_form_id **同源** —— 杜绝"后端认得表、前端说没表"。
    batch_has_form = False
    if str(getattr(archive, "archive_type", "") or "") == str(ArchiveType.PROJECT):
        from app.services import archive_entry_service as _aes_form

        batch_has_form = await _aes_form._resolve_archive_form_id(session, archive) is not None
    has_form = _archive_has_form(
        archive, has_online_form=has_online_form, batch_has_form=batch_has_form
    )
    return ArchiveDetail(
        **base.model_dump(),
        current_version=current_version,
        versions=versions,
        task_item=task_item,
        has_online_form=has_online_form,
        has_form=has_form,
        deadline=deadline,
    )


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation_type: OperationType,
    *,
    target_id: int | None,
    target_name: str | None,
    detail: dict[str, Any] | None,
    meta: dict[str, Any],
) -> None:
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=operation_type,
        target_type=TARGET_TYPE,
        target_id=target_id,
        target_name=target_name,
        detail=detail,
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


async def _emit_archives(session: AsyncSession, archive: Any, *, action: str) -> None:
    """档案实时刷新信号（Phase 60 / P1-1，Phase 61 追加修纳入协作人）。

    只推「变更信号」：范围 = **档案组织**（学院/教研室，播给对应管理员）
    + **点名负责人与全部协作人**（`archive_member`），不带姓名、文件名、正文
    （越权风险全在服务端 `event_visible_to` 拦掉）。
    具体数据仍由前端按自己的权限重新拉接口；行不存在时静默跳过。

    action 取值：`created / updated / submitted / reviewed / rejected / deleted / purged /
    restored / version_added / attachment_added / attachment_deleted /
    amend_requested / amend_submitted / amend_reviewed / amend_rejected`。
    """
    if archive is None:
        return
    user_ids: set[int] = set()
    responsible = getattr(archive, "responsible_user_id", None)
    if responsible:
        user_ids.add(int(responsible))
    archive_id = getattr(archive, "id", None)
    if archive_id is not None:
        # 协作人要在「我维护的档案」里干活 → 一并点名。**纯点名扩展**：
        # 不把组织广播铺开，`event_visible_to` 一行都不用改，越权面不增。
        try:
            members = (
                (
                    await session.execute(
                        select(ArchiveMember.user_id).where(
                            ArchiveMember.archive_id == int(archive_id)
                        )
                    )
                )
                .scalars()
                .all()
            )
            user_ids.update(int(uid) for uid in members if uid is not None)
        except Exception:  # noqa: BLE001 - 埋点失败不影响业务
            pass
    queue_event(
        session,
        topic="archives",
        action=action,
        entity="archive",
        entity_id=archive_id,
        college_id=getattr(archive, "college_id", None),
        department_id=getattr(archive, "department_id", None),
        user_ids=frozenset(user_ids),
    )


async def emit_archive_changed(session: AsyncSession, *, archive_id: int, action: str) -> None:
    """按 `archive_id` 推档案变更信号（附件等其它模块的复用入口）。

    查不到档案（不存在 / 已永久删除）时静默跳过：**实时通道绝不阻断业务**。
    """
    try:
        archive = await _get_archive(session, archive_id, include_deleted=True)
    except Exception:  # noqa: BLE001 - 埋点失败不影响业务
        return
    await _emit_archives(session, archive, action=action)


async def _recalc_for_task_item(session: AsyncSession, task_item_id: int | None) -> bool:
    """档案变更后刷新所属任务汇总；返回是否触发重算。"""
    if not task_item_id:
        return False
    item = await task_repository.get_item(session, task_item_id)
    if item is None:
        return False
    task = await task_repository.get_task_by_id(session, item.task_id)
    if task is None:
        return False
    from app.services.task_service import recalculate_task

    await recalculate_task(session, task)
    return True


async def _duplicate_hint(session: AsyncSession, sha256: str) -> DuplicateHint | None:
    """按 SHA-256 查询既有文件用于提示；必须在写入新记录之前调用。"""
    found = await archive_file_repository.find_duplicate_source(session, sha256)
    if found is None:
        return None
    file_record, archive_id, archive_no = found
    return DuplicateHint(
        file_id=file_record.id,
        archive_id=archive_id,
        archive_no=archive_no,
        sha256=sha256,
    )


# --------------------------------------------------------------------------- #
# 业务校验
# --------------------------------------------------------------------------- #
async def _config(session: AsyncSession) -> dict[str, Any]:
    return await system_config_repository.get_many(session, list(CONFIG_KEYS.values()))


def _ensure_org_in_scope(
    principal: Principal, college_id: int, department_id: int | None
) -> None:
    """组织范围校验。

    Phase 54：`department_id` 允许为 None（学院管理员不选教研室） —— 此时只按学院判定；
    教研室 / 教师范围必须落在自己的教研室上，None 一律拒绝（不允许越级建学院级档案）。
    """
    if principal.data_scope == DataScope.ALL:
        return
    if (
        principal.data_scope == DataScope.COLLEGE
        and principal.college_id is not None
        and college_id == principal.college_id
    ):
        return
    if (
        principal.data_scope == DataScope.DEPARTMENT
        and principal.department_id is not None
        and department_id is not None
        and department_id == principal.department_id
    ):
        return
    # Phase 23 A1：SELF（教师）此前无分支 → 100% 被拒，实际本意是"本人所属组织可建"。
    # 组织必须与本人所属一致；负责人只能选本人的约束由 _resolve_create_scope 的自校验把关。
    if principal.data_scope == DataScope.SELF:
        college_ok = (
            principal.college_id is None
            or college_id is None
            or college_id == principal.college_id
        )
        department_ok = (
            principal.department_id is None
            or department_id is None
            or department_id == principal.department_id
        )
        if college_ok and department_ok:
            return
    raise forbidden("超出数据范围，无法在该组织下操作档案", ErrorCode.DATA_SCOPE_DENIED)


async def _resolve_department(
    principal: Principal, *, college_id: int, department_id: int | None
) -> tuple[int, bool]:
    """解析档案归属教研室；返回 `(department_id, 是否学院级兜底)`。

    Phase 54（学院管理员可以不选教研室）：

    - 显式选了教研室 → 原样使用；
    - 未选且操作人是**学院及以上范围** → 归到**学院节点本身**（`department_id = college_id`），
      不报「教研室必填」；
    - 未选且操作人是**教研室 / 教师范围** → 退回本人所属教研室；确实没有则明确报错。
    """
    if department_id is not None:
        return int(department_id), False
    if principal.data_scope in (DataScope.ALL, DataScope.COLLEGE) or principal.is_super:
        return int(college_id), True
    own = getattr(principal, "department_id", None)
    if own is not None:
        return int(own), False
    raise bad_request("请填写所属教研室", ErrorCode.INVALID_PARAMETER)


async def _validate_org_pair(
    session: AsyncSession,
    *,
    college_id: int,
    department_id: int | None,
    college_level: bool = False,
) -> None:
    """校验学院为 COLLEGE、教研室为 ROOM 且属于该学院，并且都处于启用状态。

    Phase 54：`college_level=True`（未选教研室、归到学院节点）时跳过教研室校验。
    """
    college = await organization_repository.get_by_id(session, college_id)
    if college is None or college.deleted_at is not None:
        raise bad_request("学院不存在", ErrorCode.NOT_FOUND)
    if college.type != str(DepartmentType.COLLEGE):
        raise bad_request("所选组织不是学院", ErrorCode.INVALID_PARAMETER)
    if college.status != 1:
        raise bad_request("学院已被禁用", ErrorCode.RESOURCE_DISABLED)
    # 学院级档案的 department_id 就是学院节点本身 —— 一律按「未选教研室」处理
    college_level = college_level or department_id is None or department_id == college_id
    if college_level:
        return
    assert department_id is not None  # 上方已排除 None

    room = await organization_repository.get_by_id(session, department_id)
    if room is None or room.deleted_at is not None:
        raise bad_request("教研室不存在", ErrorCode.NOT_FOUND)
    if room.type != str(DepartmentType.ROOM):
        raise bad_request("所选组织不是教研室", ErrorCode.INVALID_PARAMETER)
    if room.parent_id != college_id:
        raise bad_request("教研室不属于所选学院", ErrorCode.INVALID_PARAMETER)
    if room.status != 1:
        raise bad_request("教研室已被禁用", ErrorCode.RESOURCE_DISABLED)


async def resolve_category_for_form(session: AsyncSession, form_id: int | None) -> int:
    """Phase 54：在线填表建档的栏目由**所选表格**自动带出。

    解析不出来时给明确业务错误（400），绝不静默落 0 / None 让数据库抛 500。
    """
    from app.models.form import ArchiveForm

    if form_id is None:
        raise bad_request("请选择档案栏目", ErrorCode.INVALID_PARAMETER)
    form = await session.get(ArchiveForm, int(form_id))
    if form is None:
        raise bad_request("所选在线表格不存在", ErrorCode.NOT_FOUND)
    if form.category_id is None:
        raise bad_request(
            f"表「{form.name}」未绑定档案栏目，无法自动带出栏目，请先给该表绑定栏目",
            ErrorCode.INVALID_PARAMETER,
        )
    return int(form.category_id)


async def _validate_category(session: AsyncSession, category_id: int) -> Any:
    category = await category_repository.get_by_id(session, category_id)
    if category is None or category.deleted_at is not None:
        raise bad_request("栏目不存在", ErrorCode.CATEGORY_NOT_FOUND)
    if category.status != 1:
        raise bad_request("栏目已被禁用", ErrorCode.RESOURCE_DISABLED)
    return category


async def _validate_year(session: AsyncSession, year: int) -> None:
    record = await academic_year_repository.get_by_start_year(session, year)
    if record is None or record.deleted_at is not None:
        raise bad_request("学年不存在，请先创建学年", ErrorCode.ACADEMIC_YEAR_NOT_FOUND)


async def _validate_responsible(
    session: AsyncSession,
    principal: Principal,
    *,
    user_id: int,
    department_id: int | None,
    college_id: int | None = None,
    college_level: bool = False,
) -> Any:
    """负责人校验：属于所选组织 + 落在操作者数据范围内。

    Phase 54：未选教研室（学院级建档，含「学院管理员选自己」）时按**学院**归属校验，
    不再拿「是否属于某教研室」卡人。
    """
    user = await user_repository.get_by_id(session, user_id)
    if user is None or user.deleted_at is not None:
        raise bad_request("负责人不存在", ErrorCode.USER_NOT_FOUND)
    if user.status != 1:
        raise bad_request("负责人已被禁用", ErrorCode.RESOURCE_DISABLED)
    if user_id != principal.user_id:
        if college_level or (department_id is not None and college_id == department_id):
            if college_id is not None and user.college_id != college_id:
                raise bad_request("负责人不属于所选学院", ErrorCode.INVALID_PARAMETER)
        elif department_id is not None and user.department_id != department_id:
            raise bad_request("负责人不属于所选教研室", ErrorCode.INVALID_PARAMETER)
    if principal.data_scope == DataScope.ALL:
        return user
    if (
        principal.data_scope == DataScope.COLLEGE
        and principal.college_id is not None
        and user.college_id == principal.college_id
    ):
        return user
    if (
        principal.data_scope == DataScope.DEPARTMENT
        and principal.department_id is not None
        and user.department_id == principal.department_id
    ):
        return user
    if principal.data_scope == DataScope.SELF and user.id == principal.user_id:
        return user
    raise forbidden("负责人超出数据范围", ErrorCode.DATA_SCOPE_DENIED)


async def _validate_task_item(
    session: AsyncSession,
    principal: Principal,
    *,
    task_item_id: int,
    year: int,
    college_id: int,
    department_id: int,
    category_id: int,
) -> None:
    """任务项必须存在、属于同一学年/组织/栏目，且其负责人落在操作者范围内。"""
    items = await task_repository.items_by_ids(session, [task_item_id])
    if not items:
        raise bad_request("任务项不存在", ErrorCode.NOT_FOUND)
    item = items[0]
    task = await task_repository.get_task_by_id(session, item.task_id)
    if task is None:
        raise bad_request("任务项所属任务不存在", ErrorCode.NOT_FOUND)
    if (
        task.year != year
        or task.college_id != college_id
        or task.department_id != department_id
        or task.category_id != category_id
    ):
        raise bad_request("任务项与档案的学年/组织/栏目不一致", ErrorCode.INVALID_PARAMETER)
    await _validate_responsible(
        session, principal, user_id=item.responsible_user_id, department_id=department_id
    )


async def _ensure_archive_no_available(
    session: AsyncSession,
    *,
    archive_no: str,
    college_id: int,
    duplicate_scope: Any,
    exclude_archive_id: int | None = None,
    action_hint: str = "",
) -> None:
    """编号唯一性校验（只在未删除范围内）。

    Phase 61 / P0-1：**建档、恢复、改编号都必须先过这里**。此前只有 create 侧调用，
    restore 漏了 → 直接 `deleted_at=None` 撞 DB 部分唯一索引 `uq_archive_no`（500）。
    报错文案带上占用者，方便用户自己处理（作废 / 删除 / 换编号）。
    """
    college_scoped = _is_college_scoped(duplicate_scope)
    existing = await archive_repository.find_active_by_archive_no(
        session,
        archive_no,
        college_id=college_id,
        college_scoped=college_scoped,
        exclude_archive_id=exclude_archive_id,
    )
    if existing is not None:
        message = f"档案编号 {archive_no} 已被「{existing.name}」占用（#{existing.id}）"
        if action_hint:
            message = f"{message}；{action_hint}"
        else:
            message = f"{message}，请改用其它编号"
        raise conflict(message, ErrorCode.DUPLICATE_KEY)


async def _resolve_create_scope(
    session: AsyncSession,
    principal: Principal,
    *,
    payload: ArchiveCreate,
    config: dict[str, Any],
    college_level: bool = False,
) -> tuple[Any, set[str]]:
    """创建前的组织、负责人与编号校验，返回 (栏目, 允许扩展名集合)。"""
    await _validate_year(session, payload.year)
    if payload.category_id is None:
        raise bad_request("请选择档案栏目", ErrorCode.INVALID_PARAMETER)
    category = await _validate_category(session, payload.category_id)
    _ensure_org_in_scope(principal, payload.college_id, payload.department_id)
    await _validate_org_pair(
        session,
        college_id=payload.college_id,
        department_id=payload.department_id,
        college_level=college_level,
    )
    await _validate_responsible(
        session,
        principal,
        user_id=payload.responsible_user_id,
        department_id=payload.department_id,
        college_id=payload.college_id,
        college_level=college_level,
    )
    if principal.data_scope == DataScope.SELF and payload.responsible_user_id != principal.user_id:
        raise forbidden("教师只能创建本人负责的档案", ErrorCode.DATA_SCOPE_DENIED)
    if payload.task_item_id:
        await _validate_task_item(
            session,
            principal,
            task_item_id=payload.task_item_id,
            year=payload.year,
            college_id=payload.college_id,
            department_id=payload.department_id or payload.college_id,
            category_id=payload.category_id,
        )

    pattern = config.get(CONFIG_KEYS["archive_no_pattern"]) or None
    max_length = int(config.get(CONFIG_KEYS["archive_no_max_length"]) or 100)
    # Phase 37：编号可空 → 上游 create_archive 已按规则生成；到这里必定有值。
    archive_no = (payload.archive_no or "").strip()
    if not archive_no:
        raise bad_request("档案编号缺失", ErrorCode.INVALID_PARAMETER)
    reason = check_archive_no_format(archive_no, pattern=pattern, max_length=max_length)
    if reason == REASON_TOO_LONG:
        raise bad_request("档案编号过长", ErrorCode.INVALID_PARAMETER)
    if reason is not None:
        raise bad_request("档案编号格式不合法", ErrorCode.INVALID_PARAMETER)
    await _ensure_archive_no_available(
        session,
        archive_no=archive_no,
        college_id=payload.college_id,
        duplicate_scope=config.get(CONFIG_KEYS["archive_no_duplicate_scope"]),
    )

    allowed = file_service.resolve_allowed_extensions(
        global_extensions=config.get(CONFIG_KEYS["allowed_extensions"]),
        category_extensions=category.allowed_extensions,
    )
    return category, allowed


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
def build_search_filters(
    *,
    keyword: str | None,
    name: str | None,
    archive_no: str | None,
    college_id: int | None,
    department_id: int | None,
    category_id: int | None,
    year: int | None,
    responsible_user_id: int | None,
    uploader_id: int | None,
    file_type: str | None,
    status: str | None,
    task_item_id: int | None,
    source: str | None,
    conversion_status: str | None,
    created_from: dt.datetime | None,
    created_to: dt.datetime | None,
    archive_type: str | None = None,
    assign_status: str | None = None,
    scope_kind: str | None = None,
    check_level: str | None = None,
    include_inactive_category: bool = False,
) -> dict[str, Any]:
    return {
        "include_inactive_category": include_inactive_category,
        "keyword": keyword,
        "name": name,
        "archive_no": archive_no,
        "college_id": college_id,
        "department_id": department_id,
        "category_id": category_id,
        "year": year,
        "responsible_user_id": responsible_user_id,
        "uploader_id": uploader_id,
        "file_type": file_type,
        "status": status,
        "assign_status": assign_status,
        "task_item_id": task_item_id,
        "source": source,
        "archive_type": archive_type,
        "scope_kind": scope_kind,
        "check_level": check_level,
        "conversion_status": conversion_status,
        "created_from": created_from,
        "created_to": created_to,
    }


def _deleted_visibility_allowed(principal: Principal, include_deleted: bool) -> bool:
    """仅学院及以上范围可查看已软删除档案。"""
    if not include_deleted:
        return False
    return principal.is_super or principal.data_scope in (DataScope.ALL, DataScope.COLLEGE)


def _ensure_deleted_visibility(principal: Principal, include_deleted: bool) -> None:
    """8.16 修复：无权限却请求含已删除档案 → 显式 403（此前静默降级为 False，掩盖误用）。"""
    if include_deleted and not _deleted_visibility_allowed(principal, True):
        raise forbidden("查看已删除档案需要学院及以上数据范围", ErrorCode.DATA_SCOPE_DENIED)


async def search_archives(
    session: AsyncSession,
    *,
    principal: Principal,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    include_deleted: bool = False,
    include_inactive_category: bool = False,
    **filters: Any,
) -> tuple[list[ArchiveRead], int]:
    filters = dict(filters)
    if filters.get("status") == "deleted":
        include_deleted = True
    _ensure_deleted_visibility(principal, include_deleted)
    archives, total = await archive_repository.search(
        session,
        spec_clauses=visibility_clauses(principal),
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
        include_deleted=_deleted_visibility_allowed(principal, include_deleted),
        include_inactive_category=include_inactive_category,
        **filters,
    )
    reads = await _to_reads(session, archives)
    # Phase 102 §2.2：列表行下发「直接删除」能力位 —— 与 `delete_or_request` 的直删闸
    # `can_delete(principal, ctx)` **同一真源**（超管 ∪ 学院本院 ∪ 本人草稿等），
    # 前端删除按钮文案据此分流（「删除」/「申请删除」），不再拼 isSuper / hasReviewer。
    # Phase 168：补「整档下载」能力位（`decide_download_archive()`，与三个下载接口同源）；
    # 管理端不消费 `delete_mode`，故 `need_delete_mode=False`（省掉审核人解析）。
    if reads:
        caps = await batch_archive_capabilities(
            session, principal=principal, archives=archives, need_delete_mode=False
        )
        for row_archive, row_read in zip(archives, reads):
            cap = caps.get(int(row_archive.id)) or {}
            row_read.can_delete = bool(
                cap.get("can_delete", False)
                and str(getattr(row_archive.status, "value", row_archive.status))
                == str(ArchiveStatus.ARCHIVED)
            )
            row_read.can_revoke_archive = bool(cap.get("can_revoke_archive", False))
            row_read.revoke_blocked_reason = cap.get("revoke_blocked_reason")
            row_read.can_download = bool(cap.get("can_download", False))
            row_read.download_blocked_reason = cap.get("download_blocked_reason")
            row_read.can_purge = bool(cap.get("can_purge", False))
    return reads, total


# Phase 154 第 2 批：`list_archive_attachments()`（档案级附件聚合）已下线 ——
# 附件概念移除，材料只有「在线表格 / 单文件」两类。


async def ensure_can_view_archive(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> Archive:
    """档案查看专用校验（含删除态可见性规则）。"""
    archive = await _get_archive(session, archive_id, include_deleted=True)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法查看该档案", ErrorCode.DATA_SCOPE_DENIED)
    if archive.deleted_at is not None and not _deleted_visibility_allowed(principal, True):
        raise forbidden("已删除档案仅学院及以上范围可查看", ErrorCode.DATA_SCOPE_DENIED)
    return archive


async def ensure_can_edit_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    task_item_id: int | None = None,
) -> Archive:
    """档案编辑专用校验：可编辑范围内允许编辑在线表格内容。"""
    archive = await _get_archive(session, archive_id, include_deleted=True)
    if task_item_id is not None and archive.task_item_id != task_item_id:
        raise bad_request("档案与任务项不匹配", ErrorCode.INVALID_PARAMETER)
    ctx = await _context_for(session, principal, archive)
    if not can_edit(principal, ctx):
        raise forbidden("无权编辑该档案", ErrorCode.DATA_SCOPE_DENIED)
    # Phase 71：维护档案的 `archived` 是**登记态**不是归档锁（建档即 archived、
    # 到期自动归档也写 archived）—— 编辑能力由年度记录状态（draft/finalized 可编辑、
    # cancelled 不可）与 `lifecycle_status`（closed 结束维护）判定，不再读
    # `archive.status`，也不再依赖 `series_key`（线上可能全 NULL）。
    from app.services import archive_entry_service

    if archive_entry_service.is_maintenance_archive(archive):
        if str(getattr(archive, "lifecycle_status", "") or "active") == "closed":
            raise forbidden("该长期档案已结束维护，不能再修改", ErrorCode.FORBIDDEN)
        if await archive_entry_service.archive_has_entries(session, int(archive.id)):
            return archive
        # 手工上传等没有年度记录的档案：保持「已归档不可直接改」，落到下方归档锁
    # Phase 37：归档档案**教师不能直接修改**（后端强制，不是 UI 隐藏）。
    # 教研室管理员也不走这里——只能经「修改申请 → 学院审核」的正规通道。
    status = str(getattr(archive.status, "value", archive.status))
    if status in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID)):
        # Phase 45 两段式：处于「修改中」且**本人是申请人**时允许编辑（先修改、再提交审核）。
        kind = str(getattr(archive.review_kind, "value", archive.review_kind) or "")
        applicant_id = getattr(archive, "review_submitter_id", None)
        being_amended_by_me = kind == REVIEW_KIND_AMEND_DRAFT and applicant_id is not None and int(
            applicant_id
        ) == int(principal.user_id)
        if not being_amended_by_me and not (
            principal.is_super
            or set({"maintenance:override", "maintenance:configure"}) & set(principal.permissions)
        ):
            raise forbidden(
                "档案已归档，不能直接修改；如需变更请先发起修改申请（申请后即可编辑，改完再提交审核）",
                ErrorCode.FORBIDDEN,
            )
    return archive



async def ensure_can_review_archive(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> Archive:
    """根据审核授权校验当前用户可否审核该档案。"""
    if not principal.has_permission("archive:review"):
        raise forbidden("需要审核权限（archive:review）", ErrorCode.PERMISSION_DENIED)
    archive = await _get_archive(session, archive_id)
    ctx = await _context_for(session, principal, archive)
    if not _in_org_range(principal, ctx):
        raise forbidden("档案超出数据范围，不可审核", ErrorCode.DATA_SCOPE_DENIED)
    submitter_id = getattr(archive, "review_submitter_id", None)
    self_submitted = principal.user_id == submitter_id or (
        submitter_id is None and principal.user_id == archive.uploader_id
    )
    # Phase 236：教研室主任审自己提交的本室档案是**允许**的（见 `_principal_room_lead_self_review`）。
    if self_submitted and not _principal_room_lead_self_review(principal, archive):
        raise forbidden("不能审核本人提交的档案", ErrorCode.PERMISSION_DENIED)
    if archive.status != str(ArchiveStatus.SUBMITTED):
        raise bad_request("仅已提交的档案可审核", ErrorCode.INVALID_PARAMETER)
    reviewers = await _archive_reviewers(session, archive)
    if principal.user_id not in reviewers:
        raise forbidden("不在该档案的审核人范围内", ErrorCode.PERMISSION_DENIED)
    return archive


async def _archive_capabilities(
    session: AsyncSession,
    *,
    principal: Principal,
    ctx: ArchiveAccessContext,
    archive: Archive,
) -> dict[str, Any]:
    """Phase 67 档案级**能力位**（`GET /archives/{id}` 返回体里的 `can_*`）。

    口径见 `docs/phase67-archive-detail-ia-v2.md` §6.1：

    - `can_edit_metadata`：可编辑档案元数据（名称 / 编号 / 学年 / 负责人 / 说明）。
      **2026-10-17 裁决 B2 起收窄**：只有超管 / 被授权（grant=edit）/ `archive:update`
      且落在默认数据范围的人可改；**教师（含本人上传 / 本人负责的档）一律只读**。
      口径唯一真源 = `_can_edit_metadata()`，`update_archive()` 的闸门同源
      （再叠一层「已归档 / 已作废只有超管能改」）。
    - `can_submit_project`：项目档案可提交（草稿提交 / 修改中提交）。
      与 `submit_archive` 的前置一致（`can_edit`）；超管免审，故不给入口。
    - `can_manage_archive`：可执行档案级**状态管理**动作（作废 / 恢复正常 / 恢复）。
      本轮前端无消费方（作废入口已移出档案详情），先落契约供后续管理端使用。
    - `can_review_archive`：可审核该档案。审核资格由**审核授权**决定
      （2026-10-01 起与权限码 / 数据范围解耦），因此复用 `_archive_reviewers`；
      为控制成本，**仅 `status == submitted`** 时才真正查库，其余状态恒 False。
    - `can_add_entry`：能否给该档案新增材料（Phase 74 §3.2）。**与 `POST /archives/{id}/entries`
      的服务层校验、以及 `ensure` 返回的档案级能力位走同一个函数** —— 三处只判一次口径。
    - `can_attempt_submit_maintenance`：能否**尝试**整档「提交」（Phase 76 §2.1）。
      只看**状态 + 身份**（维护档案 + 未归档 + 本人负责 / 管理员），
      **不设截止闸门、不做三布尔前置** —— 三布尔前置留在 `submit_maintenance_archive`
      提交时校验（不满足返回 400，**按钮不消失**）。同步、零额外查询；
      语义即 `archive_entry_service.can_submit_maintenance()`。
      取代 Phase 75 那个**从未装配**的 `can_submit_maintenance`（`ArchiveDetail` 上已不留该位）。
    """
    status = str(getattr(archive.status, "value", archive.status))
    # Phase 154 §1.1：审核中（submitted / reviewing）—— 档案级写类能力位全关。
    _in_review = status in (str(ArchiveStatus.SUBMITTED), "reviewing")
    archived_or_void = status in (str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.VOID))
    # Phase 71：维护档案 `archived` 是登记态不是归档锁，元数据可编辑性只看
    # `lifecycle_status`（active 可编辑 / closed 结束维护）。
    if str(getattr(archive, "archive_type", "") or "") == str(ArchiveType.MAINTENANCE):
        archived_or_void = str(getattr(archive, "lifecycle_status", "") or "active") != "active"
    is_project = str(getattr(archive, "archive_type", "") or "") == str(
        ArchiveType.PROJECT
    ) and not _is_maintenance_series(archive)

    can_review = False
    if status == str(ArchiveStatus.SUBMITTED) and principal.has_permission("archive:review"):
        submitter_id = getattr(archive, "review_submitter_id", None)
        self_submitted = principal.user_id == submitter_id or (
            submitter_id is None and principal.user_id == archive.uploader_id
        )
        # Phase 236：教研室主任可审自己提交的本室档案（豁免判定与提交/审核闸门同源）。
        self_review_ok = self_submitted and _principal_room_lead_self_review(principal, archive)
        if (not self_submitted or self_review_ok) and _in_org_range(principal, ctx):
            reviewers = await _archive_reviewers(session, archive)
            can_review = principal.user_id in reviewers

    from app.services import archive_entry_service

    can_add_entry = await archive_entry_service.can_add_entry(session, principal, archive)
    # Phase 99 §5：项目档案「删版本」能力位 —— **独立于材料删除**：超管直删；学院（本院）直删；
    # 教研仅「已归档」走审核；教师 / 负责人 / 草稿态恒 False。维护 / 手工档案恒 False。
    can_delete_version = False
    # Phase 99 §5：档案级**版本**删除裁决（`direct` / `review` / `deny`）—— 前端删除按钮的
    # **唯一**依据，与 `delete_version()` 的服务层闸门同源（`version_delete_mode`）。
    # ⚠️ **不要**改回 `material_delete_mode`：那个函数在草稿态会给 `draft_direct`。
    detail_delete_mode = "deny"
    if is_project:
        owner_user_id = await session.scalar(
            select(ArchiveMember.user_id)
            .where(
                ArchiveMember.archive_id == int(archive.id),
                ArchiveMember.role == str(ArchiveMemberRole.OWNER),
            )
            .limit(1)
        )
        can_delete_version = archive_entry_service.can_delete_project_version(
            principal,
            archive,
            owner_user_id=int(owner_user_id) if owner_user_id is not None else None,
        )
        detail_delete_mode = archive_entry_service.version_delete_mode(principal, archive)
    # Phase 91b 5：协作人「确认」能力位（详情抽屉右上角主操作）。
    # 与 mark_member_ready() 的前置校验**同口径**：仅 CONTRIBUTOR 且本人尚未 ready 时给入口；
    # 负责人恒 False（负责人是「提交项目」，不确认）。member_id 由后端下发，前端禁止拼。
    confirm_member_id: int | None = None
    confirm_blocked_reason: str | None = None
    # 只在项目档案上查（维护档案没有 archive_member；手工建档自 Phase 136 起是真
    # PROJECT 且有 OWNER 行，会走本分支 —— 这些档案的 `_archive_capabilities`
    # 调用方可能是轻量 session，不查就不引入额外依赖）。
    if is_project:
        confirm_member_id = await session.scalar(
            select(ArchiveMember.id)
            .where(
                ArchiveMember.archive_id == int(archive.id),
                ArchiveMember.user_id == int(principal.user_id),
                ArchiveMember.role == "CONTRIBUTOR",
                ArchiveMember.status != "ready",
            )
            .limit(1)
        )
        # Phase 91b 6：能力位必须与 mark_member_ready() 的前置校验**同口径**，
        # 否则就是「按钮能点、一点就 400」（用户实测：附件模式下没传附件也显示「确认」）。
        # 这里补上那条判据：**没有分配到表格（附件模式）时，必须先有附件**。
        if confirm_member_id is not None:
            from app.services import maintenance_chain_service as _mcs

            # 用 scalar 取 assigned_scope（而不是 session.get）——保持与既有
            # 轻量假 session（只实现 scalar）的测试兼容。
            _has_scope = bool(
                await session.scalar(
                    select(ArchiveMember.assigned_scope).where(
                        ArchiveMember.id == int(confirm_member_id)
                    )
                )
            )
            if not _has_scope:
                _counts = await _mcs._member_file_material_counts(
                    session,
                    archive_id=int(archive.id),
                    member_ids=[int(confirm_member_id)],
                )
                if not _counts.get(int(confirm_member_id)):
                    # 方案（乙）：入口**照常显示**，但把原因下发 —— 前端 disabled + tooltip，
                    # 不再出现「点了才 400」。
                    confirm_blocked_reason = "请先上传文件材料再确认"
            else:
                # Phase 92 §3（新增一档）：成员**已被分配到表格**，但名下材料尚未生成可填写实例
                # （`form_id` 非空、`form_instance_id` 为空）→ 填报页进不去，「确认」也就没有意义。
                # 与 `mark_member_ready()` 的新闸**同口径**（含同一句文案），避免
                # 「按钮能点、一点 400」。
                from app.models.maintenance import MaintenanceItem

                _broken_instances = int(
                    await session.scalar(
                        select(func.count())
                        .select_from(MaintenanceItem)
                        .join(
                            ArchiveMember,
                            ArchiveMember.user_id == MaintenanceItem.user_id,
                        )
                        .where(
                            ArchiveMember.id == int(confirm_member_id),
                            MaintenanceItem.archive_id == int(archive.id),
                            MaintenanceItem.form_id.is_not(None),
                            MaintenanceItem.form_instance_id.is_(None),
                            MaintenanceItem.status != "cancelled",
                        )
                    )
                    or 0
                )
                if _broken_instances:
                    confirm_blocked_reason = (
                        "该材料尚未生成可填写的表格，请刷新页面重试，必要时联系管理员"
                    )

    # Phase 100 §1：协作人「**取消确认**」能力位 —— 与 `unconfirm_project_member()`
    # 的前置校验**同口径**：项目档案 + 本人是 CONTRIBUTOR + 成员已 `ready`
    # + 档案 `draft` / `rejected`。`unconfirm_blocked_reason` 只在「状态不允许」时下发
    # （前端据此 disabled + tooltip）；负责人恒 False（负责人是「提交项目」，不参与确认）。
    unconfirm_member_id: int | None = None
    unconfirm_blocked_reason: str | None = None
    # ⚠️ 用 `session.scalar`（**不是** `session.execute`）—— 与上面 `confirm_member_id`
    # 同款，保持与既有「只实现 scalar」的轻量假 session 的测试兼容。
    if is_project:
        _unconfirm_ready = await session.scalar(
            select(ArchiveMember.id)
            .where(
                ArchiveMember.archive_id == int(archive.id),
                ArchiveMember.user_id == int(principal.user_id),
                ArchiveMember.role == "CONTRIBUTOR",
                ArchiveMember.status == "ready",
            )
            .limit(1)
        )
        if _unconfirm_ready is not None:
            if str(getattr(archive.status, "value", archive.status)) in (
                str(ArchiveStatus.DRAFT),
                str(ArchiveStatus.REJECTED),
            ):
                unconfirm_member_id = int(_unconfirm_ready)
            else:
                unconfirm_blocked_reason = "当前档案状态不允许取消确认"

    # Phase 100 §4：整档下载裁决（`draft` / `rejected` 禁止）—— 前端据此置灰「整档下载」。
    # ⚠️ **复用已装配的上下文** `ctx`（不再 `_context_for()` 二次查库）——
    # `_archive_capabilities` 被大量轻量假 session 直测（那些 session 的 `execute`
    # 刻意抛错），多查一次库会把「能力位」单测全部打挂。
    _download_block = (
        "档案处于填报中，暂不可整档下载；请等提交归档后再下载"
        if download_blocked_reason(archive) is not None
        else (None if can_download(principal, ctx) else "无权下载该档案")
    )
    _download_ok = _download_block is None

    return {
        # 2026-10-17 裁决 B2：元数据编辑权收窄到「管理员 / 被授权人」，
        # 与 `update_archive` 的服务层闸门同源（`_can_edit_metadata`）。
        "can_edit_metadata": bool(
            _can_edit_metadata(principal, ctx)
            and not _in_review
            and (not archived_or_void or principal.is_super)
        ),
        "can_submit_project": bool(
            is_project
            and not _in_review
            and can_submit_project_archive(principal, archive)
        ),
        "can_purge": can_purge_deleted(principal, archive, ctx),
        "can_revoke_archive": can_revoke_archive(principal, archive, ctx),
        "revoke_blocked_reason": revoke_blocked_reason(principal, archive, ctx),
        # 2026-11-17：「已归档 → 草稿」的重新打开（详情抽屉右上角动作）。
        # 与服务层 `reopen_archive()` 闸门同源（`can_reopen_archive`）。
        "can_reopen": bool(can_reopen_archive(principal, archive, ctx)),
        "reopen_blocked_reason": (
            None
            if can_reopen_archive(principal, archive, ctx)
            else reopen_blocked_reason(principal, archive, ctx)
        ),
        # 2026-11-17：「认领到本室」—— 教研室主任对院系级未分配档案的动作（纯函数，不查库）。
        "can_claim": bool(can_claim_archive(principal, archive, ctx)),
        "claim_blocked_reason": (
            None
            if can_claim_archive(principal, archive, ctx)
            else claim_blocked_reason(principal, archive, ctx)
        ),
        "can_manage_archive": bool(
            principal.is_super
            or (
                principal.has_permission("archive:delete")
                and _in_default_org_range(principal, ctx)
            )
        ),
        "can_review_archive": can_review,
        "can_add_entry": can_add_entry,
        # Phase 82 §1.1/§2.4：项目档案「删版本」（未归档 → 负责人 / 管理员；
        # 已归档 → 教研 / 学院 / 超管 + 「修改中」）。逐行 `can_edit_form` 见 `versions[]`。
        "can_delete_version": bool(can_delete_version),
        # Phase 97 §3.1：删除裁决下发（前端只读；`deny` → 不渲染删除按钮）
        "delete_mode": detail_delete_mode,
        # Phase 91b 5：协作人「确认」入口（唯一入口 = 详情抽屉右上角）
        "can_confirm_member": confirm_member_id is not None,
        "member_id": int(confirm_member_id) if confirm_member_id is not None else None,
        "confirm_blocked_reason": confirm_blocked_reason,
        # Phase 100 §1：协作人「取消确认」入口（与 unconfirm 服务层校验同源）
        "can_unconfirm_member": unconfirm_member_id is not None,
        "unconfirm_member_id": unconfirm_member_id,
        "unconfirm_blocked_reason": unconfirm_blocked_reason,
        # Phase 100 §4：整档（当前版本）下载能力位 + 阻止原因
        "can_download": bool(_download_ok),
        "download_blocked_reason": _download_block,
        # Phase 76 §2.1：档案级「可尝试提交」—— 决定「提交」按钮**显不显示**。
        "can_attempt_submit_maintenance": bool(
            archive_entry_service.can_submit_maintenance(principal, archive)
        ),
        # Phase 83 §2.1：归档后修改的**提交资格**（「修改中」+ 本人是申请人）——
        # 与 `can_submit_amend()`（服务层闸门）同源；填报页按钮据此显隐，
        # 杜绝「非申请人看到按钮、一点 403」。
        "can_submit_amend": bool(can_submit_amend(principal, archive)),
        # Phase 102 §4.2：是否处于「归档后修改草稿」（档案状态位，与登录人无关）+
        # 能否**废弃**本轮修改（与提交口径同源：只有申请人本人）。
        "has_pending_amend": bool(has_pending_amend(archive)),
        "can_discard_amend": bool(can_discard_amend(principal, archive)),
        # Phase 96 §4.7：能否「丢弃」这份从未提交过的草稿（决定详情关闭时是否弹确认框）。
        # 与 `discard_draft_archive()` 的闸门**同源**（`_can_discard_draft`）。
        "can_discard_draft": bool(await _can_discard_draft(session, principal, archive)),
    }


async def get_archive(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> ArchiveDetail:
    archive = await _get_archive(session, archive_id, include_deleted=True)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法查看该档案", ErrorCode.DATA_SCOPE_DENIED)
    if archive.deleted_at is not None and not _deleted_visibility_allowed(principal, True):
        raise forbidden("已删除档案仅学院及以上范围可查看", ErrorCode.DATA_SCOPE_DENIED)
    detail = await _to_detail(session, archive)
    capabilities = await _archive_capabilities(
        session, principal=principal, ctx=ctx, archive=archive
    )
    # Phase 99 §4：档案级审核链读模型 —— 前端「提交审核 / 提交并归档」文案的**唯一**依据。
    # 放在这里（而非 `_archive_capabilities`）是因为它**必须**查审核授权，
    # 而 `_archive_capabilities` 的既有调用方（含单测桩）不保证有查询会话。
    capabilities.update(await archive_review_state(session, archive, principal=principal))
    # Phase 107：维护档案「提交」的**阻塞原因 / 未填写材料** —— 只对**有提交资格**的人装配。
    # 放在这里（而非 `_archive_capabilities`）是因为它**必须**查库（`maintenance_submit_precheck`），
    # 而 `_archive_capabilities` 的既有调用方（含只实现 `scalar` 的轻量单测桩）不保证有查询会话
    # —— 同 Phase 99 `archive_review_state` 的处置。
    from app.services import archive_entry_service as _aes_submit

    if _aes_submit.can_submit_maintenance(principal, archive):
        _precheck = await _aes_submit.maintenance_submit_precheck(session, archive=archive)
        _blocked = _aes_submit.submit_maintenance_blocked_reason(_precheck)
        capabilities["submit_maintenance_blocked_reason"] = _blocked
        capabilities["submit_maintenance_missing_entry_ids"] = (
            list(_precheck["missing_revision_ids"]) if _blocked else []
        )
    detail = detail.model_copy(update=capabilities)
    # Phase 82 §2.1/§2.4：项目档案「表格清单」逐行 `can_edit_form` + 档案级 `can_edit_form`。
    # 前端只读这些能力位显隐「修改」，不拼角色；维护 / 手工档案不进入本分支。
    if str(getattr(archive, "archive_type", "") or "") == str(ArchiveType.PROJECT):
        from app.services import form_service

        row_caps = await form_service.project_version_capabilities(
            session, principal=principal, archive=archive, versions=detail.versions
        )
        if row_caps:
            detail = detail.model_copy(
                update={
                    "versions": [
                        item.model_copy(
                            update={
                                "can_edit_form": bool(
                                    row_caps.get(int(item.form_instance_id or 0), False)
                                )
                            }
                        )
                        for item in detail.versions
                    ]
                }
            )
        any_editable = any(row_caps.values()) or await form_service.project_can_edit_any_form(
            session, principal=principal, archive=archive
        )
        detail = detail.model_copy(update={"can_edit_form": bool(any_editable)})
    return detail


async def check_archive_no(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_no: str,
    college_id: int | None = None,
    exclude_archive_id: int | None = None,
) -> ArchiveNoCheck:
    config = await _config(session)
    pattern = config.get(CONFIG_KEYS["archive_no_pattern"]) or None
    max_length = int(config.get(CONFIG_KEYS["archive_no_max_length"]) or 100)
    reason = check_archive_no_format(archive_no, pattern=pattern, max_length=max_length)
    if reason is not None:
        return ArchiveNoCheck(available=False, reason=reason, message=_reason_message(reason))

    college_scoped = _is_college_scoped(config.get(CONFIG_KEYS["archive_no_duplicate_scope"]))
    target_college = college_id or principal.college_id
    if college_scoped and target_college is None:
        raise bad_request("按学院唯一时需提供 college_id", ErrorCode.INVALID_PARAMETER)
    existing = await archive_repository.find_active_by_archive_no(
        session,
        archive_no,
        college_id=target_college,
        college_scoped=college_scoped,
        exclude_archive_id=exclude_archive_id,
    )
    if existing is not None:
        return ArchiveNoCheck(
            available=False, reason=REASON_DUPLICATE, message=_reason_message(REASON_DUPLICATE)
        )
    return ArchiveNoCheck(available=True)


def _reason_message(reason: str) -> str:
    return {
        REASON_EMPTY: "档案编号不能为空",
        REASON_TOO_LONG: "档案编号超过允许长度",
        REASON_INVALID_FORMAT: "档案编号格式不符合配置的正则",
        REASON_DUPLICATE: "档案编号已存在",
    }.get(reason, "档案编号不可用")


# --------------------------------------------------------------------------- #
# 生命周期
# --------------------------------------------------------------------------- #
async def create_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: ArchiveCreate,
    file: file_service.AsyncByteReader | None,
    meta: dict[str, Any],
    form_id: int | None = None,
    term: int = 0,
    allow_plain: bool = False,
    code_kind: str | None = None,
    archive_mode: str | None = None,
    member_user_id: int | None = None,
) -> ArchiveCreated:
    """新建档案（2026-10-02 在线填表建档：**文件可省，改传 `form_id`**）。

    - 传文件：与旧行为完全一致（建档案 + 首个文件版本）；
    - 传 `form_id`：建草稿档案 + 开一张在线表格实例（`archive_id` 直接挂档，无任务项），
      返回 `instance_id` 供前端跳转填报。二者可同时传（文件版本 + 在线表）。
    - `allow_plain=True`：项目档案纯登记型建档（项目档案创建后用
      `POST /maintenance/projects/{id}/config` 再挂表挂人）。Phase 92 §A 起该参数仅影响
      编号前缀（kind 的回落值），「两者都缺」对**所有**建档通道一律放行（见下）。

    Phase 92 §A / §G（手动上传改造）：

    - **§G「只登记」**：手动通道**必须选表** —— `file is None and form_id is None`
      → 400「请选择表格」（§A 的「空档案起步」随 §G 下线）；建档后**不跳**填报页 / 详情，
      回列表；填写走详情 →「材料清单」→「+ 新增材料」（自动绑建档那张表）→「修改」→ 保存；
    - **`allow_plain=True` 内部通道**：**仅**服务学院下发项目
      （`maintenance_chain_service.create_project_archive`：建档时文件与表皆缺，
      表与人在 `configure_project` 阶段再挂）—— 该缺口不放行前端手工建档；
    - **`payload.archive_type="MAINTENANCE"` → 400**：维护档案只由维护链生成
      （`get_or_create_archive_series`），手动建档传维护类型直接拒绝（防绕过前端）。
      「手工档案」= 不传 `archive_type`（落库默认值，按「手工通道」判据
      `_is_manual_archive`——无任务项、无维护项——识别，与存量口径一致）。

    Phase 54：

    - **教研室可空**：学院管理员不选教研室时归到学院节点本身（不再报「教研室必填」）；
    - **栏目可空**：在线填表建档时栏目由所选表格自动带出，解析不出来给明确业务错误（不抛 500）。
    """
    # Phase 92 §A：维护档案只能由维护链生成——手动建档显式携带 MAINTENANCE 直接拒绝
    if str(getattr(payload, "archive_type", None) or "").strip().upper() == "MAINTENANCE":
        raise bad_request("维护档案请通过维护流程创建", ErrorCode.INVALID_PARAMETER)
    # Phase 96 §0-2：档案模式（三态）在**入口处**先归一 —— 放行判据与后面的落库共用同一份。
    requested_mode = str(archive_mode or "").strip().upper()
    if requested_mode not in ("FORM_ONLY", "ATTACHMENT_ONLY", "FORM_AND_ATTACHMENT"):
        requested_mode = ""
    # Phase 92 §G：手动通道**强制选表** —— 「文件与 form_id 都缺」不再放行
    # （§A 的「空档案起步」随 §G 下线）。`allow_plain=True` 只服务**学院下发项目**的
    # 内部通道（`maintenance_chain_service.create_project_archive`：建档时文件与表都缺，
    # 表与人都等 `configure_project` 再挂）；前端手工建档（`allow_plain=False`）不得触发它。
    # Phase 96 §0-2：「不要表格」建档（`archive_mode=ATTACHMENT_ONLY`）是**第二条合法
    # 无表路径** —— 栏目由建档弹窗的「栏目」下拉提供 `category_id`，与 §G「必须选表」不冲突；
    # 无表项目档案的材料由详情页「上传文件」补建（`POST /archives/{id}/entries/upload`）。
    attachment_only = requested_mode == "ATTACHMENT_ONLY"
    if file is None and form_id is None and not allow_plain and not attachment_only:
        raise bad_request("请选择表格", ErrorCode.INVALID_PARAMETER)
    department_id, college_level = await _resolve_department(
        principal, college_id=payload.college_id, department_id=payload.department_id
    )
    payload = payload.model_copy(update={"department_id": department_id})
    if payload.category_id is None:
        payload = payload.model_copy(
            update={"category_id": await resolve_category_for_form(session, form_id)}
        )
    # Phase 37/39：档案编号**由后端统一生成**（页面不得拼编号）。
    # 只有**超管**传值才被采用（用于人工纠错），且写审计；其余角色即使传了也一律忽略。
    # Phase 44：不再限制「只有超管能填编号」——教师 / 教研室 / 学院都可手工填写，
    # 后端照旧校验格式与唯一性（`_resolve_create_scope` 里做），冲突直接报明确错误、不静默覆盖。
    manual_override = bool((payload.archive_no or "").strip())
    if not manual_override:
        from app.services import archive_code_service

        theme_code = await archive_code_service.theme_code_for_category(
            session, payload.category_id
        )
        kind = code_kind or ("P" if allow_plain else "M")
        generated = await archive_code_service.generate_archive_no(
            session,
            kind=kind,
            college_id=payload.college_id,
            department_id=payload.department_id,
            year=payload.year,
            term=term,
            user_id=payload.responsible_user_id,
            form_id=form_id,
            # Phase 39：表格编号按「档案所选栏目所属主题」现算 —— 不同栏目不再共用前缀
            category_id=payload.category_id,
            theme_code=theme_code,
            # Phase 44：**维护档案与项目档案都支持** .I/.II 后缀 ——
            # 同一个人 / 同一学年 / 同一栏目 / 同一张表允许建多份档案，从第二份起依次加 .I、.II。
            # （不同栏目用的是不同主题前缀，天然不会误加后缀，见 archive_code_service）
            allow_suffix=True,
        )
        payload = payload.model_copy(update={"archive_no": generated})
    config = await _config(session)
    category, allowed = await _resolve_create_scope(
        session, principal, payload=payload, config=config, college_level=college_level
    )

    stored = None
    if file is not None:
        max_size = int(config.get(CONFIG_KEYS["max_file_size"]) or 0) or None
        stored = await file_service.store_upload(
            file,
            allowed_extensions=allowed,
            max_size=max_size,
            max_filename_length=int(config.get(CONFIG_KEYS["max_filename_length"]) or 200),
        )
        if stored is None:
            raise bad_request("文件上传失败", ErrorCode.INVALID_PARAMETER)
    # 去重提示必须在写入新记录前计算，否则会命中自己
    hint = await _duplicate_hint(session, stored.sha256) if stored else None

    instance_id: int | None = None
    try:
        now = dt.datetime.now(tz=dt.UTC)
        file_record = None
        if stored is not None:
            file_record = await archive_file_repository.create_file(
            session,
            original_name=stored.original_name,
            storage_name=stored.storage_name,
            storage_path=stored.storage_path,
            storage_backend=stored.storage_backend,
            file_kind="original",
            source_file_id=None,
            file_type=stored.file_type,
            mime_type=stored.mime_type,
            file_size=stored.file_size,
            md5=stored.md5,
            sha256=stored.sha256,
            conversion_status=stored.conversion_status,
            conversion_error=None,
            metadata_json=None,
            uploader_id=principal.user_id,
            created_at=now,
        )
        archive = await archive_repository.create(
            session,
            name=payload.name,
            archive_no=payload.archive_no,
            category_id=payload.category_id,
            college_id=payload.college_id,
            department_id=payload.department_id,
            year=payload.year,
            responsible_user_id=payload.responsible_user_id,
            uploader_id=principal.user_id,
            task_item_id=payload.task_item_id,
            current_version_id=None,
            status=str(ArchiveStatus.DRAFT),
            # 2026-11-17：学院管理员建档案且**未选教研室**（归属落在学院节点）→ 院系级
            # 「未分配」，进公共池等教研室主任认领；其余情况一律视为已分配。
            # 注意：客户端显式传 `department_id = college_id` 也算院系级（API 该字段必填）。
            assign_status=(
                "unassigned"
                if college_level
                or int(payload.department_id) == int(payload.college_id)
                else "assigned"
            ),
            description=payload.description,
            created_at=now,
            updated_at=now,
        )
        # Phase 39：手工上传可指定档案类型（维护档案 / 项目档案）
        requested_type = str(getattr(payload, "archive_type", None) or "").strip().upper()
        if requested_type in ("MAINTENANCE", "PROJECT"):
            archive.archive_type = requested_type
        # Phase 47 / Phase 96 §0-2：项目档案模式（三态）。不传则取库默认
        # `FORM_AND_ATTACHMENT`（存量语义）；`requested_mode` 已在入口处归一，此处不再重算。
        if requested_mode:
            archive.archive_mode = requested_mode
        elif category is not None and form_id is None:
            # 2026-11-19：调用方没指定模式时，**按栏目固有填报类型继承**。
            # 文件上传类栏目（entry_mode=UPLOAD）建档即「只能传附件」，
            # 这样新建的档案与回填过的存量档案口径一致，不必让每个人再选一次。
            # 带了表格的建档说明走的是在线填表通道，以表格为准，不继承。
            archive.archive_mode = default_archive_mode_for_category(category)
        # 超管手工覆盖了编号 → 留审计痕迹（其余角色传的编号会被忽略并重新生成）
        if manual_override:
            await _audit(
                session,
                principal,
                OperationType.UPDATE,
                target_id=archive.id,
                target_name=payload.archive_no,
                detail={"manual_code_override": True, "archive_no": payload.archive_no},
                meta=meta,
            )
        # Phase 136：手工建档（Phase 92 §A 起恒传 PROJECT）**从不写 `archive_member`**
        # ⇒ 材料清单 / 附件页签每次打开都走 `_project_archive_for_member` 判「非成员」→ 403。
        # 建档时补 OWNER 成员行，形状与链式建档（`maintenance_chain_service.create_project_archive`）
        # **逐字一致**。判据用入口处已算好的 `requested_type`：链式建档的 `ArchiveCreate`
        # **不含 `archive_type`**（它返回后才自己写 OWNER 行）⇒ 不会双写。
        if requested_type == "PROJECT" and payload.responsible_user_id:
            session.add(
                ArchiveMember(
                    archive_id=int(archive.id),
                    user_id=int(payload.responsible_user_id),
                    role="OWNER",
                    status="pending",
                    assigned_scope=[],
                )
            )
            await session.flush()
        version = None
        if file_record is not None and stored is not None:
            version = await archive_file_repository.create_version(
                session,
                archive_id=archive.id,
                version_no=1,
                file_id=file_record.id,
                file_name=stored.original_name,
                file_size=stored.file_size,
                file_type=stored.file_type,
                md5=stored.md5,
                pdf_file_id=None,
                uploader_id=principal.user_id,
                remark=payload.version_remark,
                created_at=now,
            )
            archive.current_version_id = version.id

        # 在线填表建档：给档案开一张在线表格实例（无任务项，直接挂 archive_id）
        instance_id = None
        if form_id is not None:
            from app.services import form_service  # 延迟导入避免循环依赖

            instance = await form_service.open_manual_instance(
                session,
                archive_id=archive.id,
                form_id=form_id,
                year=payload.year,
                term=term,
                college_id=payload.college_id,
                department_id=payload.department_id,
                created_by=principal.user_id,
                member_user_id=member_user_id,
            )
            instance_id = int(instance.id)
            # Phase 88 §2.1：手动上传建档**同时建一条材料**并挂 `form_instance_id` ——
            # 否则「有实例无材料」会在提交时报找不到材料（线上 3 条断链的根因）。
            # 单源：走 `archive_entry_service.create_material`（不另写一份建档逻辑）。
            from app.services import archive_entry_service

            await archive_entry_service.create_material(
                session,
                principal=principal,
                archive=archive,
                user_id=int(member_user_id or payload.responsible_user_id),
                # 材料与实例同源：form_id 必须写回；否则前端会把在线表格材料误判成文件材料，
                # 错误显示「上传文件」，提交预检也会走错分支。
                form_id=int(form_id),
                form_instance_id=int(instance.id),
                title=payload.name,
                year=int(payload.year),
                term=int(term or 0),
                meta=meta,
            )
        else:
            # **Phase 240**：文件上传类档案**建档即铺一条材料**。
            #
            # 背景：`+ 新增材料 ▾` 入口在前端已整体下线（用户裁决与行内「上传文件」重复），
            # 材料清单里唯一的建材料路径随之消失。而 Phase 238 只修了「学年任务发布」那条链
            # （`annual_task_service`）和存量脚本，**建档链本身**仍是「`form_id` 非空才建材料」——
            # 于是手工建一个 UPLOAD 栏目档案（`entry_mode=UPLOAD` → `ATTACHMENT_ONLY`、
            # `form_id=None`）会得到**零材料**的档案：材料清单空态、行内「上传文件」也不出现
            # （它按行渲染），用户彻底没地方传文件。
            #
            # 判据与存量回填脚本（`scripts/backfill_upload_archive_materials.py`）同源：
            # 栏目 `entry_mode == 'UPLOAD'`。已带文件的建档（`file_record` 非空）不铺 ——
            # 那种档案的文件已经落成版本，再铺一条空材料只会让用户重复上传。
            if file_record is None and category is not None:
                effective_mode = requested_mode or default_archive_mode_for_category(category)
                # 材料必须有归属人（否则「维护档案」按材料行出，会挂到没人名下）；
                # `responsible_user_id` 由 schema 保证必填，这里只是防御性跳过而非 500。
                owner_id = member_user_id or payload.responsible_user_id
                if str(effective_mode).upper() == "ATTACHMENT_ONLY" and owner_id:
                    from app.services import archive_entry_service

                    await archive_entry_service.create_material(
                        session,
                        principal=principal,
                        archive=archive,
                        user_id=int(owner_id),
                        form_id=None,
                        title=payload.name,
                        year=int(payload.year),
                        term=int(term or 0),
                        meta={**meta, "source": "create_archive"},
                    )
                    # 2026-12-23：表29「教案书写制度及教案」除正文外还要一份
                    # 「佐证材料（压缩包）」材料行 —— 建档即铺（幂等，其它栏目不生效）。
                    await archive_entry_service.ensure_evidence_material(
                        session,
                        principal=principal,
                        archive=archive,
                        user_id=int(owner_id),
                        year=int(payload.year),
                        term=int(term or 0),
                        meta={**meta, "source": "create_archive"},
                    )

        await session.flush()
        queued = False
        if (
            file_record is not None
            and stored is not None
            and stored.conversion_status == str(ConversionStatus.PENDING)
        ):
            queued = await conversion_service.enqueue_conversion(
                file_record.id, extension=f".{stored.file_type}"
            )
        recalculated = await _recalc_for_task_item(session, archive.task_item_id)
        await _audit(
            session,
            principal,
            OperationType.CREATE,
            target_id=archive.id,
            target_name=f"{archive.archive_no} {archive.name}",
            detail={
                "category_id": archive.category_id,
                "college_id": archive.college_id,
                "department_id": archive.department_id,
                "year": archive.year,
                "file": stored.original_name if stored else None,
                "file_size": stored.file_size if stored else None,
                "sha256": stored.sha256 if stored else None,
                "form_id": form_id,
                "form_instance_id": instance_id,
                "task_item_id": archive.task_item_id,
                "category_scoped_extensions": bool(category.allowed_extensions),
            },
            meta=meta,
        )
    except Exception:
        # 数据库失败不能留下未被记录的正式文件（Phase 9 起改为清理队列兜底）
        if stored is not None:
            file_service.delete_object(stored.storage_path)
        raise

    await _emit_archives(session, archive, action="created")
    return ArchiveCreated(
        archive_id=archive.id,
        version_id=version.id if version is not None else 0,
        file_id=file_record.id if file_record is not None else 0,
        conversion_status=stored.conversion_status if stored is not None else None,
        conversion_queued=queued,
        task_recalculated=recalculated,
        duplicate_hint=hint,
        form_instance_id=instance_id,
    )


async def update_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: ArchiveUpdate,
    meta: dict[str, Any],
) -> ArchiveDetail:
    archive = await _get_archive(session, archive_id)
    ctx = await _context_for(session, principal, archive)
    # 2026-10-17 裁决 B2：元数据编辑权与能力位 `can_edit_metadata` **同源**（`_can_edit_metadata`）——
    # 教师（含本人负责的档）一律 403，前端只读不再只是「UI 表现」。
    if not _can_edit_metadata(principal, ctx):
        raise forbidden("无权编辑该档案信息", ErrorCode.DATA_SCOPE_DENIED)
    # Phase 154 §1.1：**档案审核中 → 元数据同样冻结**（与材料只读同口径）。
    # 否则审核人看到的「档案名 / 学年 / 负责人」与被审对象会漂移；超管也不例外。
    if str(getattr(archive.status, "value", archive.status)) in (
        str(ArchiveStatus.SUBMITTED),
        "reviewing",
    ):
        raise forbidden(
            "档案正在审核中，当前不可修改；请等待审核结果，退回后再修改",
            ErrorCode.FORBIDDEN,
        )

    data = payload.model_dump(exclude_unset=True)
    config = await _config(session)
    pattern = config.get(CONFIG_KEYS["archive_no_pattern"]) or None
    max_length = int(config.get(CONFIG_KEYS["archive_no_max_length"]) or 100)

    # 2026-10-01：对**已归档**档案的编辑视为「档案修改」，审核端标记为“档案修改项目”
    # （此前只经过在线表格 save_draft 才会标记 ARCHIVE_EDIT，元数据编辑会误标为归档提交）
    was_archived = archive.status == str(ArchiveStatus.ARCHIVED)

    new_status = data.get("status")
    if new_status is not None and str(new_status) != archive.status:
        # Phase 23 阶段三：封堵「归档跳过审核」——submitted/archived 只能经提交/审核端点。
        if str(new_status) in _REVIEW_GATED_STATUSES:
            raise bad_request(
                "提交与归档必须走提交/审核流程，不能直接改状态",
                ErrorCode.INVALID_PARAMETER,
            )
        if not status_marker_allowed(principal, str(new_status)):
            raise forbidden("标记作废或归档需要学院及以上数据范围", ErrorCode.DATA_SCOPE_DENIED)

    college_id = data.get("college_id", archive.college_id)
    department_id = data.get("department_id", archive.department_id)
    category_id = data.get("category_id", archive.category_id)
    year = data.get("year", archive.year)
    responsible_user_id = data.get("responsible_user_id", archive.responsible_user_id)
    task_item_id = data["task_item_id"] if "task_item_id" in data else archive.task_item_id

    structure_changed = any(
        key in data for key in ("college_id", "department_id", "category_id", "year")
    )
    if structure_changed or "responsible_user_id" in data:
        _ensure_org_in_scope(principal, college_id, department_id)
        await _validate_org_pair(
            session, college_id=college_id, department_id=department_id
        )
        await _validate_category(session, category_id)
        await _validate_year(session, year)
        await _validate_responsible(
            session, principal, user_id=responsible_user_id, department_id=department_id
        )
    if "task_item_id" in data:
        if task_item_id is None:
            archive.task_item_id = None
        else:
            await _validate_task_item(
                session,
                principal,
                task_item_id=int(task_item_id),
                year=year,
                college_id=college_id,
                department_id=department_id,
                category_id=category_id,
            )

    if "archive_no" in data and data["archive_no"] != archive.archive_no:
        reason = check_archive_no_format(
            str(data["archive_no"]), pattern=pattern, max_length=max_length
        )
        if reason is not None:
            raise bad_request("档案编号格式不合法", ErrorCode.INVALID_PARAMETER)
        await _ensure_archive_no_available(
            session,
            archive_no=str(data["archive_no"]),
            college_id=college_id,
            duplicate_scope=config.get(CONFIG_KEYS["archive_no_duplicate_scope"]),
            exclude_archive_id=archive.id,
        )

    previous_task_item = archive.task_item_id
    for field in (
        "name",
        "archive_no",
        "category_id",
        "college_id",
        "department_id",
        "year",
        "responsible_user_id",
        "description",
    ):
        if field in data:
            setattr(archive, field, data[field])
    if new_status is not None:
        archive.status = str(new_status)
    if "task_item_id" in data:
        archive.task_item_id = int(task_item_id) if task_item_id is not None else None
    archive.updated_at = dt.datetime.now(tz=dt.UTC)
    if was_archived:
        archive.review_kind = REVIEW_KIND_EDIT
    await session.flush()

    recalculated = await _recalc_for_task_item(session, previous_task_item)
    if archive.task_item_id != previous_task_item:
        recalculated = await _recalc_for_task_item(session, archive.task_item_id) or recalculated
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={"fields": sorted(data.keys())},
        meta=meta,
    )
    await _emit_archives(session, archive, action="updated")
    detail = await _to_detail(session, archive)
    return detail


async def reassign_responsible(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    responsible_user_id: int,
    meta: dict[str, Any],
) -> ArchiveDetail:
    """Phase 226（2026-11-19 用户口径）：**档案逐项分配** —— 只换负责人，别的一概不动。

    为什么单独开一条路，而不是复用 `update_archive(responsible_user_id=…)`：

    - `update_archive` 对**已归档**档案会写 `review_kind=EDIT`，界面与审核端会把它当
      「档案修改项目」，一次换人被记成一次内容修改；分配只改归属，不该动审核语义；
    - 分配要能被**教研室主任日常高频**调用（一学年 81 项逐项分），走元数据编辑还要过
      编号校验 / 栏目校验 / 学年校验，都是无关开销。

    闸门（与 `can_edit_metadata` 同源，前端能力位由它推导）：

    - 权限：超管 / `archive:update` 且落默认组织范围（教研室=本室、学院=本院）；
    - 拦截：已作废、已软删、**审核中**（`submitted` / `reviewing`）、院系未分配池；
    - 新负责人必须属于该档案所在教研室（`_validate_responsible`，同时兜住数据范围）。

    副作用：把该档案的 `OWNER` 成员行改到新负责人（项目档案的协作可见、
    教师端「我的档案」都读这张表），写一条 `action=assign` 审计，广播一次实时事件。
    """
    archive, _changed = await _reassign_one(
        session,
        principal=principal,
        archive_id=archive_id,
        responsible_user_id=responsible_user_id,
        meta=meta,
    )
    return await _to_detail(session, archive)


async def _functional_can_maintain(
    session: AsyncSession, principal: Principal, archive: Archive
) -> bool:
    """Phase 315：**职能部门**（学生部门 / 实验中心 / 科研 / 教学运行）能否维护这份档案。

    用户口径（2026-12-04）：「职能部门维护的都是院系档案，不参与教研室档案管理」。
    所以：操作人所属部门 `kind='FUNCTIONAL'` 且档案是**院系级**（`department_id == college_id`）、
    同属一个学院时，允许改负责人（分配）—— 这正是"学生部门主任给院系档案分人"的场景。
    """
    if principal.data_scope != DataScope.DEPARTMENT or not principal.department_id:
        return False
    if principal.college_id is None:
        return False
    if int(archive.department_id or 0) != int(archive.college_id or 0):
        return False
    if int(archive.college_id or 0) != int(principal.college_id):
        return False
    from app.models.department import Department  # noqa: PLC0415

    dept = await session.get(Department, int(principal.department_id))
    return dept is not None and str(getattr(dept, "kind", "TEACHING")) == "FUNCTIONAL"


async def _reassign_one(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    responsible_user_id: int,
    meta: dict[str, Any],
) -> tuple[Archive, bool]:
    """逐条分配的内核：返回 `(档案, 是否真的换了人)`。

    Phase 227：从 `reassign_responsible` 里抽出来，给批量分配复用 ——
    批量**不再另写一套**闸门，否则「单条拒绝、批量放过」这种不一致迟早出现。
    返回 `changed=False` 表示本来就是这个人（幂等，不写审计、不发事件）。
    """
    archive = await _get_archive(session, archive_id)
    ctx = await _context_for(session, principal, archive)
    # 未分配池先判：池里的档案对教研室主任**只读可见**（要先认领到本室才有归属），
    # 这里如果先撞 `_can_edit_metadata` 的 403，用户只会看到「无权分配」，
    # 不知道下一步该干嘛。所以给出可执行的提示，权限闸随后照常兜底。
    if str(getattr(archive, "assign_status", "assigned")) == "unassigned":
        raise bad_request(
            "该档案还在院系未分配池，请先认领到本教研室再分配", ErrorCode.INVALID_PARAMETER
        )
    if not _can_edit_metadata(principal, ctx) and not await _functional_can_maintain(
        session, principal, archive
    ):
        raise forbidden("无权分配该档案", ErrorCode.DATA_SCOPE_DENIED)
    if archive.deleted_at is not None:
        raise bad_request("档案已删除，不能分配", ErrorCode.INVALID_PARAMETER)
    status = str(getattr(archive.status, "value", archive.status))
    if status == str(ArchiveStatus.VOID):
        raise bad_request("档案已作废，不能分配", ErrorCode.INVALID_PARAMETER)
    if status in (str(ArchiveStatus.SUBMITTED), "reviewing"):
        raise bad_request("档案正在审核中，不能改负责人", ErrorCode.INVALID_PARAMETER)

    previous_id = int(archive.responsible_user_id or 0)
    if previous_id == int(responsible_user_id):
        return archive, False

    # Phase 315：把 `college_id` 一起传下去 —— 院系级档案（department_id == college_id）要按
    # **学院归属**校验被分配人，否则职能部门（学生部门）给院系档案分本室老师会被判
    # 「负责人不属于所选教研室」。
    await _validate_responsible(
        session,
        principal,
        user_id=responsible_user_id,
        department_id=archive.department_id,
        college_id=archive.college_id,
    )
    archive.responsible_user_id = int(responsible_user_id)
    archive.updated_at = dt.datetime.now(tz=dt.UTC)

    # OWNER 成员行跟随（`uq_archive_member` 是 (archive_id, user_id) 唯一）。
    # 注意**不能简单「删旧行 + 插新行」**：`archive_member_attachment.member_id` 是
    # ON DELETE CASCADE，删成员行会把旧负责人已上传的成员附件一并抹掉。
    # 所以优先「就地改名」把旧行交给新负责人（保留 member id / 附件 / 进度），
    # 只有新负责人本来就已经是协作人（行已存在）时，才把旧行的附件搬过去再删旧行。
    new_row = (
        await session.execute(
            select(ArchiveMember).where(
                ArchiveMember.archive_id == archive.id,
                ArchiveMember.user_id == int(responsible_user_id),
            )
        )
    ).scalar_one_or_none()
    old_row = None
    if previous_id:
        old_row = (
            await session.execute(
                select(ArchiveMember).where(
                    ArchiveMember.archive_id == archive.id,
                    ArchiveMember.user_id == previous_id,
                )
            )
        ).scalar_one_or_none()

    if new_row is None:
        if old_row is not None:
            old_row.user_id = int(responsible_user_id)
            old_row.role = "OWNER"
        else:
            session.add(
                ArchiveMember(
                    archive_id=int(archive.id),
                    user_id=int(responsible_user_id),
                    role="OWNER",
                    status="pending",
                    assigned_scope=[],
                    joined_at=dt.datetime.now(tz=dt.UTC),
                )
            )
    else:
        new_row.role = "OWNER"
        if old_row is not None:
            # 旧负责人的成员附件搬给新负责人（同一份档案的同一批材料，不丢文件）
            await session.execute(
                update(ArchiveMemberAttachment)
                .where(ArchiveMemberAttachment.member_id == old_row.id)
                .values(member_id=new_row.id)
            )
            await session.execute(delete(ArchiveMember).where(ArchiveMember.id == old_row.id))
    # 在线表格实例也要跟着换人：`archive_form_instance.member_user_id` 是
    # `_assert_instance_visible(for_write=True)` 的写权限判据，不改它的话
    # 新负责人打开表格会被判「只能修改分配给本人的在线表格」→ 点了提示「当前状态不可编辑」。
    if previous_id:
        await session.execute(
            update(ArchiveFormInstance)
            .where(
                ArchiveFormInstance.archive_id == archive.id,
                ArchiveFormInstance.member_user_id == previous_id,
            )
            .values(member_user_id=int(responsible_user_id))
        )
        # 材料（`maintenance_item` = 一份材料）的归属同样要跟着走：
        # `can_edit_maintenance_material()` 用 `item.user_id == 本人` 判「是不是我的材料」，
        # 不换这一列，新负责人看到的是「只读」——这就是分配完老师仍填不了表格的原因。
        await session.execute(
            update(MaintenanceItem)
            .where(
                MaintenanceItem.archive_id == archive.id,
                MaintenanceItem.user_id == previous_id,
            )
            .values(user_id=int(responsible_user_id))
        )
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={"action": "assign", "from": previous_id, "to": int(responsible_user_id)},
        meta=meta,
    )
    await _emit_archives(session, archive, action="updated")
    return archive, True


async def batch_reassign_responsible(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_ids: list[int],
    responsible_user_id: int,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """Phase 227（2026-11-19 用户口径）：**勾选多条 → 一次性分给同一位老师**。

    为什么要有这条：一学年 81 项，按「分给同一个人」的情况很常见（新入职老师
    整套接手某一类材料），逐条点 81 次弹窗 81 次是纯损耗。

    语义刻意做成**逐条尽力而为**，不是「要么全成要么全败」：

    - 每条开一个 `SAVEPOINT`（`session.begin_nested()`）—— 中间某条撞上闸门
      （审核中 / 已作废 / 未认领 / 不是本室的人）时只回滚这一条，前面已改的
      不会跟着丢；请求结束时外层统一提交。
    - 失败**不抛异常**，而是回一份 `failed` 清单（id + 名称 + 原因），
      让界面能告诉用户「这 78 条分好了，这 3 条在审核中没分」。
    - 本来就是这个人 → 进 `skipped`，不算失败（幂等，重复勾选不会报错）。
    """
    ids: list[int] = list(dict.fromkeys(int(item) for item in archive_ids))
    assigned: list[int] = []
    skipped: list[int] = []
    failed: list[dict[str, Any]] = []

    for archive_id in ids:
        try:
            # 先查一次名字：失败时也能说清是哪一份（查不到就留空，不阻断流程）
            name = await _archive_name_or_none(session, archive_id)
            async with session.begin_nested():
                _archive, changed = await _reassign_one(
                    session,
                    principal=principal,
                    archive_id=archive_id,
                    responsible_user_id=responsible_user_id,
                    meta=meta,
                )
        except BusinessError as exc:
            failed.append(
                {
                    "archive_id": archive_id,
                    "name": name,
                    "reason": exc.message,
                    "code": exc.code,
                }
            )
        except Exception as exc:  # noqa: BLE001 - 单条失败不该拖垮整批
            logger.warning("批量分配失败 archive_id=%s: %s", archive_id, exc)
            failed.append(
                {
                    "archive_id": archive_id,
                    "name": name,
                    "reason": "内部错误，请联系管理员",
                    "code": ErrorCode.INTERNAL_ERROR,
                }
            )
        else:
            (assigned if changed else skipped).append(archive_id)

    return {
        "total": len(ids),
        "assigned": assigned,
        "skipped": skipped,
        "failed": failed,
    }


async def _archive_name_or_none(session: AsyncSession, archive_id: int) -> str | None:
    """取档案名（给批量分配的失败清单用）。不存在就返回 None，不抛异常。"""
    row = (
        await session.execute(select(Archive.name).where(Archive.id == int(archive_id)))
    ).scalar_one_or_none()
    return str(row) if row is not None else None


# --------------------------------------------------------------------------- #
# 审核闭环（Phase 23 阶段三）：提交 → 通过 / 退回
#
# Phase 31 状态收口：本文件不再提供「归档确认」动作。
# 审核通过即等于归档完成（`review_archive` approve → archived），
# 中间不存在「待归档」这一可流转状态，也不存在 archive:archive 权限。
# --------------------------------------------------------------------------- #
async def _submitter_roles(session: AsyncSession, user_id: int) -> list[str]:
    """取用户角色代码（供 resolve_reviewers 判定层级）。"""
    from sqlalchemy import select

    from app.models.user import Role, UserRole

    stmt = (
        select(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user_id)
    )
    return [str(row[0]) for row in (await session.execute(stmt)).all()]


def _principal_room_lead_self_review(principal: Principal, archive: Archive) -> bool:
    """Phase 236：**请求主体**版本的「教研室主任审自己本室档案」判定（**零查库**）。

    `Principal` 本来就带 `roles` 与 `department_id`，能力位 / 审核闸门这些热路径
    直接用它判定，不再多查一次库（详情接口每次都会算能力位）。
    库里只有 id 的场景（提交人解析）走下面那个异步版本，两者口径必须一致。
    """
    if "DEPARTMENT_ADMIN" not in principal.roles:
        return False
    if principal.department_id is None or archive.department_id is None:
        return False
    return int(principal.department_id) == int(archive.department_id)


async def _room_lead_self_review(
    session: AsyncSession,
    *,
    archive: Archive,
    user_id: int | None,
    roles: list[str] | None = None,
) -> bool:
    """Phase 236（2026-11-20 用户裁决）：**教研室主任审自己提交的本室档案**（按 id 查库版）。

    用户原话（贴的是 `T02 学院、教研室历届负责人`，负责人=提交人=教研室主任，卡在审核中）：

    > 教研室主任自己提交的档案，改为自己审核？

    为什么原来会卡住：`resolve_reviewers` 按「提交人层级的上一级」派审核——
    教研室主任（level 2）交上去的一律落到**学院级审核授权**；而他又恰好是本室审核人，
    却被「不能审自己」的硬规则挡掉。结果：自己填的档要等学院审，学院那边看不到本室细节。

    ⚠️ 口径只有两条：`DEPARTMENT_ADMIN` + 「本人所属教研室 == 档案所属教研室」
    （院系级档案 `department_id == college_id`，教研室主任既不是它的负责人也不该自审，自然落空）。
    只影响教研室主任：教师自审照旧禁止（教师交的档案由本室主任审），学院 / 超管本就地免审直通。

    本函数给**只有 id** 的场景用（提交人 → 审核人解析，`_resolve_reviewers_for_submitter`）；
    手上有 `Principal` 的地方用 `_principal_room_lead_self_review()`（同一口径、零查库）。
    """
    from sqlalchemy import select as _select

    from app.models.user import User

    if not user_id:
        return False
    if roles is None:
        roles = await _submitter_roles(session, int(user_id))
    if "DEPARTMENT_ADMIN" not in roles:
        return False
    dept_id = await session.scalar(_select(User.department_id).where(User.id == int(user_id)))
    if dept_id is None or archive.department_id is None:
        return False
    return int(dept_id) == int(archive.department_id)



def archive_submitter_id(archive: Archive) -> int:
    """Phase 99 §4：档案级「**提交人**」回落链（读模型，单一真源）。

    顺序 = `review_submitter_id` → `responsible_user_id` → `uploader_id`。

    为什么要有这条链：档案**未提交**时 `review_submitter_id` 为空，此时要判断
    「这份档案将来提交会不会进审核」，得看**实际会提交它的人**：项目档案是负责人
    （`responsible_user_id`），维护 / 手工档案是上传人（`uploader_id`）。
    单看 `uploader_id` 会让学院下发的项目档案（uploader = 学院管理员）解析出**免审层级**，
    从而把「有审核人」误报成「无审核人」。
    """
    for field in ("review_submitter_id", "responsible_user_id", "uploader_id"):
        value = getattr(archive, field, None)
        if value:
            return int(value)
    return 0


async def _resolve_reviewers_for_submitter(
    session: AsyncSession, archive: Archive, submitter_id: int
) -> list[int]:
    """按**指定提交人**解析档案审核人（`_archive_reviewers` 与档案级读模型共用）。

    2026-10-01：删除审核不另设配置——拿到教研室 / 学院审核权的人即可审核，
    与手动上传（归档提交）、档案修改共用同一套审核授权。
    """
    from app.models.enums import ReviewTargetType
    from app.services import review_grant_service

    roles = await _submitter_roles(session, submitter_id)
    # Phase 236：教研室主任提交的**本教研室**档案 → 审核人就是他自己
    # （不再上交学院；否则他既被「不能审自己」挡住，又没人比他更清楚本室材料）。
    # 角色已查过，直接传进去，别为了这条豁免再查一遍。
    if await _room_lead_self_review(
        session, archive=archive, user_id=submitter_id, roles=roles
    ):
        return [submitter_id]

    return await review_grant_service.resolve_reviewers(
        session,
        roles=roles,
        college_id=archive.college_id,
        department_id=archive.department_id,
        submitter_id=submitter_id,
        responsible_user_id=None,
        target_type=str(ReviewTargetType.ARCHIVE),
    )


async def _archive_reviewers(session: AsyncSession, archive: Archive) -> list[int]:
    """按提交人层级解析档案的审核人集合（与任务通道同规则）。

    Phase 99 §4：提交人改由 `archive_submitter_id()` 的**三档回落链**统一给出 ——
    与档案级读模型 `archive_review_state()` **同源**，杜绝「详情提示说有审核人、
    提交时却报无审核人」两套口径。
    """
    return await _resolve_reviewers_for_submitter(
        session, archive, archive_submitter_id(archive)
    )


async def archive_review_state(
    session: AsyncSession, archive: Archive, *, principal: Principal | None = None
) -> dict[str, Any]:
    """Phase 99 §4：档案级审核链**读模型**（前端按钮文案的唯一依据）。

    - `reviewer_count`：按 `archive_submitter_id()` 解析出的审核人数量；
    - `requires_review`：等值 `reviewer_count > 0`（有审核人 →「提交审核」，无 →「提交并归档」）。

    ⚠️ 仅**展示**用 —— 最终裁决仍在 `submit_archive()` / `owner_submit_project()`。
    **DR-010（2026-10-17 修订）**：审核人解析为空 = **免审直通**（提交即归档），
    A / B 两条通道同口径 —— 不再有「教师 / 教研室 400」「B 通道一律 400」的旧行为；
    本字段给出的「提交并归档」因此名副其实。
    """
    # Phase 195：学院管理员 / 超管提交归档修改时仅需确认，不进入审核。
    # 只作用于「修改中」，普通项目提交 / 首次归档口径不变。
    if (
        principal is not None
        and has_pending_amend(archive)
        and (
            principal.is_super
            or (
                principal.department_id is None
                and principal.has_permission("maintenance:override")
            )
        )
    ):
        return {"reviewer_count": 0, "requires_review": False}
    reviewers = await _resolve_reviewers_for_submitter(
        session, archive, archive_submitter_id(archive)
    )
    return {"reviewer_count": len(reviewers), "requires_review": bool(reviewers)}



async def list_reviewable_archives(
    session: AsyncSession, *, principal: Principal, limit: int = 100
) -> list[ArchiveRead]:
    """待我审核档案：**以审核授权为准**。

    2026-10-01：审核权与职务/权限码/数据范围无关——只要被超管指定为某学院/某教研室的
    审核人，就能看到并审核该范围的档案（自审仍禁止）。

    **Phase 236 例外**：教研室主任自己提交的本室档案，审核人就是他自己
    （`_room_lead_self_review`）—— 这类档案**要出现在本列表**里，否则他永远审不到自己的档。
    其余「自己提交的档」照旧从列表剔除。
    """
    from app.services import review_grant_service

    grants = await review_grant_service.active_grants_for_user(
        session, user_id=principal.user_id
    )
    college_ids = {
        int(g.org_id) for g in grants if str(g.scope_level or "") == "COLLEGE_ADMIN"
    }
    room_ids = {
        int(g.org_id) for g in grants if str(g.scope_level or "") == "ROOM_TEACHER"
    }
    if not grants and not principal.has_permission("archive:review"):
        return []
    candidates = await archive_repository.list_all(
        session,
        status=str(ArchiveStatus.SUBMITTED),
        limit=500,
    )
    if not candidates:
        return []
    result: list[Archive] = []
    reviewer_cache: dict[tuple[int, int, int], set[int]] = {}
    for archive in candidates:
        review_submitter_id = getattr(archive, "review_submitter_id", None)
        self_submitted = principal.user_id == review_submitter_id or (
            review_submitter_id is None and principal.user_id == archive.uploader_id
        )
        # Phase 236：教研室主任自审的那一类，跳过下面的授权范围与「禁自审」两道闸。
        self_review_ok = self_submitted and _principal_room_lead_self_review(principal, archive)
        # 只保留落在本人审核授权组织内的档案（学院层级=整院；教研室层级=本教研室）
        if not self_review_ok and (
            int(archive.college_id) not in college_ids
            and int(archive.department_id) not in room_ids
        ):
            continue
        if self_submitted and not self_review_ok:
            continue
        cache_key = (
            review_submitter_id or archive.uploader_id,
            archive.college_id,
            archive.department_id,
        )
        if cache_key not in reviewer_cache:
            reviewer_cache[cache_key] = set(await _archive_reviewers(session, archive))
        if self_review_ok or principal.user_id in reviewer_cache[cache_key]:
            result.append(archive)
    result.sort(
        key=lambda a: a.updated_at or a.created_at or dt.datetime.min.replace(tzinfo=dt.UTC),
        reverse=True,
    )
    return await _to_reads(session, result[: max(1, min(limit, 200))])



async def attach_form_pdf_to_archive(
    session: AsyncSession, *, archive: Archive, pdf: Any, principal: Principal
) -> dict[str, Any]:
    """将已生成的表格 PDF 追加为档案新版本。"""
    from app.core.storage_drivers import get_storage_driver
    from app.repositories import archive_file_repository

    driver = get_storage_driver()
    file_record = await archive_file_repository.create_file(
        session,
        original_name=pdf.file_name,
        storage_name=pdf.file_name,
        storage_path=pdf.storage_path,
        storage_backend=driver.backend,
        file_kind="pdf",
        file_type="pdf",
        mime_type="application/pdf",
        file_size=pdf.file_size,
        md5="",
        sha256=pdf.file_hash,
        conversion_status="not_required",
        uploader_id=principal.user_id,
    )
    version = await archive_file_repository.create_version(
        session,
        archive_id=archive.id,
        version_no=await archive_file_repository.max_version_no(session, archive.id) + 1,
        file_id=file_record.id,
        file_name=pdf.file_name,
        file_size=pdf.file_size,
        file_type="pdf",
        md5="",
        uploader_id=principal.user_id,
        remark=f"表格 PDF 重生成（{pdf.pdf_no}）",
        # 2026-10-05：补上来源快照引用（模型本就有 source_ref，老代码漏写），
        # 表格清单才能按 form_instance_id 去重 —— 一张表一行，不会被重复生成版本撑爆。
        source_ref={
            "form_instance_id": int(getattr(pdf, "instance_id", 0) or 0),
            "form_pdf_id": int(getattr(pdf, "id", 0) or 0),
        },
    )
    archive.current_version_id = version.id
    await session.flush()
    return {"pdf_generated": True, "pdf_no": pdf.pdf_no, "archive_version_id": version.id}


async def _sync_form_pdf_to_archive(
    session: AsyncSession, *, archive: Archive, principal: Principal
) -> dict[str, Any]:
    """将当前在线表格重新生成为新的档案版本。

    **2026-10-01**：不绑表任务可能有多个已填写表格实例，全部重生成并各追加一个版本
    （空表跳过），避免只同步到其中一张、其余修改丢失。
    """
    from app.services import form_pdf_service

    if archive.task_item_id is not None:
        instances = await form_pdf_service.instances_for_item(
            session, task_item_id=archive.task_item_id, only_filled=True
        )
    else:
        # 手工通道（在线填表建档）：实例直接挂在档案下，没有任务项
        instances = await form_pdf_service.instances_for_archive(
            session, archive_id=archive.id, only_filled=True
        )
    if not instances:
        return {"pdf_generated": None, "pdf_count": 0}

    version_ids: list[int] = []
    pdf_nos: list[str] = []
    errors: list[str] = []
    for instance in instances:
        try:
            pdf = await form_pdf_service.generate_pdf(
                session, principal=principal, instance_id=instance.id, force=True
            )
            detail = await attach_form_pdf_to_archive(
                session, archive=archive, pdf=pdf, principal=principal
            )
        except Exception as exc:  # noqa: BLE001 - 单表失败不影响其他表
            # Phase 62：**不允许把驱动/SQL 原文回给前端**。原来这里直接 `str(exc)`，
            # 异常被本地吞掉后经由 `pdf_error` → 400 绕过全局脱敏（曾把
            # `sqlalchemy.exc.IntegrityError … INSERT INTO archive_form_pdf` 原文弹到页面上）。
            errors.append(safe_failure_text(exc, subject="PDF"))
            continue
        version_ids.append(int(detail["archive_version_id"]))
        pdf_nos.append(pdf.pdf_no)

    result: dict[str, Any] = {
        "pdf_generated": bool(version_ids),
        "pdf_count": len(version_ids),
        "pdf_nos": pdf_nos,
        "archive_version_id": version_ids[-1] if version_ids else None,
    }
    if errors:
        # 多份表常常是同一个原因失败（如编号冲突）→ 先按文案去重再拼，避免同一句重复三遍
        result["pdf_error"] = "；".join(list(dict.fromkeys(errors))[:3])
    if version_ids:
        # 自动生成的 PDF 版本也是「版本变化」，前端详情/版本清单要跟着刷新
        await _emit_archives(session, archive, action="version_added")
    return result


async def sync_form_pdf_versions(
    session: AsyncSession, *, archive: Archive, principal: Principal
) -> dict[str, Any]:
    """对外出口：按档案下已填写的在线表格实例重新生成归档版本（**追加新版本，不覆盖**）。

    维护项提交（`maintenance_chain_service.submit_item`）等跨模块调用方用它补齐归档版本，
    避免直接引用本模块的私有函数。
    """
    return await _sync_form_pdf_to_archive(session, archive=archive, principal=principal)


async def _bootstrap_pdf_version(
    session: AsyncSession, *, archive: Archive, principal: Principal
) -> dict[str, Any]:
    """提交前兜底：档案还没有任何版本时，按已填写的表单实例生成 PDF 版本。

    仅用于**手工通道的在线填表档案**（`POST /archives` 不传文件只传 `form_id`）：
    这类档案在填写完成前没有文件版本，提交时必须现生成，否则违反
    「提交必须有有效版本」的不变式。
    """
    from app.services import form_pdf_service

    try:
        instances = await form_pdf_service.instances_for_archive(
            session, archive_id=archive.id, only_filled=True
        )
        if not instances:
            return {
                "pdf_generated": False,
                "pdf_error": "档案尚无有效版本（未填写在线表格内容），无法提交",
            }
        detail = await _sync_form_pdf_to_archive(session, archive=archive, principal=principal)
        if not detail.get("pdf_generated"):
            return {
                "pdf_generated": False,
                "pdf_error": detail.get("pdf_error") or "表单内容为空，无法生成归档版本",
            }
        return detail
    except BusinessError as exc:
        # 业务异常文案由本仓库撰写，可直接对外；不用 `str(exc)` 以免将来被覆写成含细节的 message
        return {"pdf_generated": False, "pdf_error": exc.message}
    except Exception:  # noqa: BLE001 - 生成失败不能把提交动作变成 500
        logger.warning("档案 %s 提交前生成 PDF 版本失败，回退为「无有效版本」", archive.id, exc_info=True)
        return {
            "pdf_generated": False,
            "pdf_error": "档案尚无有效版本（在线表格内容为空或生成 PDF 失败），无法提交",
        }


async def _has_any_material_content(session: AsyncSession, archive: Archive) -> bool:
    """Phase 91 §2.8：该档案的材料里是否真的落了内容（**与档案形态无关**，纯查询无写入）。

    任一 `maintenance_item` 满足**任一条**即为真：
      ① 有内容版本（`archive_revision` 存在）；
      ② 有未软删附件（`archive_form_attachment`，以 `maintenance_item_id` 归属）；
      ③ 已有归档 PDF（材料版本已回指 `pdf_version_id`）。
    三者皆为「用户看得见的内容」，任一为真就不该判「档案尚无有效版本」。
    """
    from app.models.archive import ArchiveRevision
    from app.models.maintenance import MaintenanceItem

    item_ids = [
        int(i)
        for i in (
            await session.scalars(
                select(MaintenanceItem.id).where(MaintenanceItem.archive_id == int(archive.id))
            )
        ).all()
    ]
    if not item_ids:
        return False
    has_revision = (
        await session.execute(
            select(ArchiveRevision.id)
            .where(ArchiveRevision.maintenance_item_id.in_(item_ids))
            .limit(1)
        )
    ).first() is not None
    if has_revision:
        return True
    has_attachment = (
        await session.execute(
            select(ArchiveFormAttachment.id)
            .where(
                ArchiveFormAttachment.maintenance_item_id.in_(item_ids),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
            .limit(1)
        )
    ).first() is not None
    if has_attachment:
        return True
    has_pdf = (
        await session.execute(
            select(ArchiveRevision.id)
            .where(
                ArchiveRevision.maintenance_item_id.in_(item_ids),
                ArchiveRevision.pdf_version_id.is_not(None),
            )
            .limit(1)
        )
    ).first() is not None
    return has_pdf


def is_manual_upload(archive: Archive) -> bool:
    """档案是否属于「手工上传」：不挂任务项、不挂维护项（历史数据亦算手工通道）。

    用 `getattr` 兜底是刻意的：老数据行与测试桩可能没有 `maintenance_item_id` 列/属性，
    缺失一律按「不是维护档案」处理，不影响手工通道判定。

    Phase 64：维护档案（`series_key` 非空）**不算**手工上传 ——
    新模型的维护档案不再回填 `maintenance_item_id`，否则会被误判成手工上传。
    """
    if getattr(archive, "series_key", None):
        return False
    return (
        getattr(archive, "task_item_id", None) is None
        and getattr(archive, "maintenance_item_id", None) is None
    )


def can_submit_project_archive(principal: Principal, archive: Any) -> bool:
    """Phase 191：项目档案只有当前负责人可以提交；管理员不能代提交。"""
    status = str(getattr(archive.status, "value", archive.status))
    if status not in (str(ArchiveStatus.DRAFT), str(ArchiveStatus.REJECTED)):
        return False
    if getattr(archive, "review_kind", None):
        return False
    return int(getattr(archive, "responsible_user_id", 0) or 0) == int(principal.user_id)


async def can_submit_archive(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> bool:
    """当前人是否可以提交该档案（与 `submit_archive` 的前置校验同口径）。

    2026-10-05：供填报页隐藏「保存并提交审核」——项目协作人只能填自己的部分，
    最终提交由项目负责人完成，之前协作人也看到提交按钮 → 点了一律 403。
    """
    archive = await _get_archive(session, archive_id)
    ctx = await _context_for(session, principal, archive)
    return can_submit_project_archive(principal, archive) and can_view(principal, ctx)


async def _record_project_final_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    note: str,
    meta: dict[str, Any],
) -> None:
    """项目档案只在最终提交生效后写档案级历史版本。

    保存草稿、提交审核中、审核退回均不写；免审直通提交 / 审核通过才调用。
    """
    if str(getattr(archive, "archive_type", "")) not in (
        str(ArchiveType.PROJECT),
        "PROJECT",
    ):
        return
    from app.services import archive_entry_service

    current_pdf = getattr(archive, "current_version_id", None)
    await archive_entry_service.record_archive_revision(
        session,
        principal=principal,
        archive=archive,
        change_type=archive_entry_service.CHANGE_SUBMIT,
        pdf_version_id=int(current_pdf) if isinstance(current_pdf, int) and current_pdf > 0 else None,
        note=note,
        meta=meta,
    )


async def submit_archive(
    session: AsyncSession, *, principal: Principal, archive_id: int, meta: dict[str, Any]
) -> ArchiveDetail:
    """提交档案进入审核：无审核人且**非终审层级** → 400；超管／学院管理员免审即时生效；其余进 submitted。

    Phase 91 §2.1/§2.8b 曾把「无审核人 → 免审直通归档」**全局废止**（任务 / 手工 / 项目档案
    共用本函数，一并收口）；**2026-10-17 用户裁决（DR-010 修订）恢复并统一**：
    **审核人解析为空 → 一律免审直通归档**（任何提交人层级），**不再有 400**，
    与 `resolve_reviewers`（v2 硬规则）和 `submit_amend`（Phase 83 §2.1）完全一致。
    判据只有一行：`auto_approved = bool(principal.is_super) or not reviewers`。
    """
    archive = await _get_archive(session, archive_id)
    _reject_maintenance_review(archive)
    ctx = await _context_for(session, principal, archive)
    if not can_submit_project_archive(principal, archive) or not can_view(principal, ctx):
        raise forbidden("只有当前负责人可以提交该档案", ErrorCode.DATA_SCOPE_DENIED)
    # Phase 52：**超管自由修改**——已归档 / 已作废档案被超管直接编辑后，提交免审即时生效
    # （auto_approved 对超管恒为真，状态保持 archived，改动直接落为新版本），不走修改申请审核。
    # 2026-10-05：**已归档档案也能改完再提交**——与「编辑原表」的编辑权同口径
    # （超管 / maintenance:override|configure / 修改申请人）；提交后走「修改审核」分支，审核通过生成新版本。
    status_now = str(getattr(archive.status, "value", archive.status))
    was_archived = status_now == str(ArchiveStatus.ARCHIVED)
    if archive.status not in ARCHIVE_SUBMITTABLE_STATUSES and not principal.is_super:
        amend_kind = str(getattr(archive, "review_kind", None) or "")
        can_amend_archived = was_archived and (
            bool(
                {"maintenance:override", "maintenance:configure"}
                & set(principal.permissions)
            )
            or (
                amend_kind == REVIEW_KIND_AMEND_DRAFT
                and getattr(archive, "review_submitter_id", None) is not None
                and int(archive.review_submitter_id) == int(principal.user_id)
            )
        )
        if not can_amend_archived:
            raise bad_request(
                f"当前状态（{archive.status}）不可提交；仅草稿或已退回可提交",
                ErrorCode.INVALID_PARAMETER,
            )
    # 2026-10-05（需求）：项目档案**协作人没确认完不能提交**。
    # 这是最底层提交通道——填报页的「保存并提交审核」走的也是 /archives/{id}/submit，
    # 只在 /maintenance/projects/{id}/submit 拦会被绕过；必须在服务层统一拦截。
    _archive_type = str(
        getattr(getattr(archive, "archive_type", None), "value", getattr(archive, "archive_type", ""))
    )
    if _archive_type == "PROJECT" and not principal.is_super:
        from app.models.user import User as SysUser

        _members = (
            await session.scalars(
                select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
            )
        ).all()
        _pending = [m for m in _members if m.role != "OWNER" and m.status != "ready"]
        if _pending:
            _labels = {
                int(u.id): u.real_name
                for u in (
                    await session.scalars(
                        select(SysUser).where(
                            SysUser.id.in_({int(m.user_id) for m in _pending})
                        )
                    )
                ).all()
            }
            _names = "、".join(
                _labels.get(int(m.user_id)) or f"#{m.user_id}" for m in _pending
            )
            raise bad_request(
                f"还有 {len(_pending)} 位协作人未完成，暂不能提交：{_names}",
                ErrorCode.INVALID_PARAMETER,
            )
        # Phase 154 第 2 批（方案 §2.2 第 4 条）：**文件模式必须实时校验文件仍在**。
        # 只查 `member.status == 'ready'` 有一个绕过：成员「上传 → 确认 → 删文件材料」后
        # 状态仍是 ready，负责人照样能提交，档案里却空无一物。
        # 这里不信任状态，按**当前有效文件材料**再数一遍（A / B 通道同源同一函数）。
        if str(getattr(archive, "archive_mode", "") or "").upper() == "ATTACHMENT_ONLY":
            from app.services import maintenance_chain_service as _chain

            _file_counts = await _chain._member_file_material_counts(
                session,
                archive_id=int(archive.id),
                member_ids=[int(m.id) for m in _members],
            )
            _no_file = [
                m for m in _members if m.role != "OWNER" and not _file_counts.get(int(m.id))
            ]
            if _no_file:
                _labels2 = {
                    int(u.id): u.real_name
                    for u in (
                        await session.scalars(
                            select(SysUser).where(
                                SysUser.id.in_({int(m.user_id) for m in _no_file})
                            )
                        )
                    ).all()
                }
                _names2 = "、".join(
                    _labels2.get(int(m.user_id)) or f"#{m.user_id}" for m in _no_file
                )
                raise bad_request(
                    f"以下成员尚未上传文件材料，暂不能提交：{_names2}",
                    ErrorCode.INVALID_PARAMETER,
                )

    version_count = (
        await archive_repository.count_versions(session, [archive.id])
    ).get(archive.id, 0)
    if version_count <= 0:
        # Phase 91 §2.8：豁免判据从「档案形态」换成「实际有内容」——
        # 仅附件材料（form_id=NULL 的 maintenance_item）本身就是成果，
        # FORM_ONLY / FORM_AND_ATTACHMENT 模式下也可能只有这种材料（Phase 88 起），
        # 不能再按 archive_mode 把它们误判成「无有效版本」。
        if not await _has_any_material_content(session, archive):
            # 在线填表建档（手工通道）：没有文件版本，先按实例内容落 PDF 版本再提交
            bootstrap = await _bootstrap_pdf_version(session, archive=archive, principal=principal)
            if not bootstrap.get("pdf_generated"):
                raise bad_request(
                    bootstrap.get("pdf_error") or "档案尚无有效版本，无法提交",
                    ErrorCode.INVALID_PARAMETER,
                )
        # 首次提交只生成一次 PDF；不能因首次保存草稿被标成 EDIT 而在审核通过时再重复生成
        archive.review_kind = REVIEW_KIND_SUBMIT
        archive.edit_pdf_dirty = False

    now = dt.datetime.now(tz=dt.UTC)
    # 2026-10-05：审核路由按**实际提交人**解析。
    # 上级管理员（学院）编辑下级上传的档案时，若沿用“原上传人”层级，会解析出它自己作为审核人，
    # 随后又被“不能审本人提交”拦住 —— 形成死锁。
    archive.review_submitter_id = int(principal.user_id)
    # 2026-10-17 用户裁决（DR-010 修订）：**审核人解析为空 = 一律免审直通**（任何提交人层级）。
    # 原「教师 / 教研室空集 → 400」**废止**：没配审核人 = 该档案不需要审核，直接归档；
    # 这样与「归档后修改」（`submit_amend`，空集即免审）统一成同一条口径。
    # B 通道 `owner_submit_project` 的同族闸门同步删除（它最终委托本函数）。
    reviewers = await _archive_reviewers(session, archive)
    manual = is_manual_upload(archive)
    auto_approved = bool(principal.is_super) or not reviewers
    review_kind = getattr(archive, "review_kind", None) or REVIEW_KIND_SUBMIT
    # 已归档档案的修改统一走「修改审核」分支（审核端标为档案修改项目）。
    if was_archived and review_kind in (REVIEW_KIND_AMEND_DRAFT, REVIEW_KIND_SUBMIT):
        review_kind = REVIEW_KIND_AMEND
    if auto_approved:
        archive.status = str(ArchiveStatus.ARCHIVED)
        archive.review_kind = None
        archive.review_submitter_id = None
    else:
        archive.status = str(ArchiveStatus.SUBMITTED)
        archive.review_kind = review_kind
        archive.review_submitter_id = principal.user_id
    archive.updated_at = now
    await session.flush()
    # 2026-10-05：项目档案状态同步到维护项（避免「列表待维护、点进去锁定」）
    await _sync_project_items_status(session, archive=archive)
    await _recalc_for_task_item(session, archive.task_item_id)

    sync_detail: dict[str, Any] = {"pdf_generated": None}
    # 2026-10-01：同上——免审直通时也只有内容改动过才重新生成版本
    if auto_approved and review_kind in (REVIEW_KIND_EDIT, REVIEW_KIND_AMEND) and bool(
        getattr(archive, "edit_pdf_dirty", False)
    ):
        try:
            sync_detail = await _sync_form_pdf_to_archive(
                session, archive=archive, principal=principal
            )
        except Exception as exc:  # noqa: BLE001 - PDF 失败不回滚归档状态
            sync_detail = {
                "pdf_generated": False,
                "pdf_error": safe_failure_text(exc, subject="PDF"),
            }
        archive.edit_pdf_dirty = False
    # Phase 93 §3.2 写入点②：项目档案「整档提交」→ 一条档案级 `submit` revision
    # （全实例聚合；pdf_version_id 指向当前归档 PDF）。A 通道（本函数直调）与
    # B 通道（owner_submit_project → 本函数）都经过这里，单一钩点。
    # 维护 / 手工档案不落档案级版本（材料维度照旧）。
    # Phase 104：项目档案进入审核中时不写历史；只有免审直通/审核通过才写。
    if auto_approved:
        await _record_project_final_revision(
            session,
            principal=principal,
            archive=archive,
            note="项目档案提交并归档",
            meta=meta,
        )
    if not auto_approved:
        from app.services import notification_service  # 延迟导入避免循环依赖

        await notification_service.notify_archive_submitted(
            session, archive=archive, submitted_at=now, actor_id=principal.user_id
        )
    await _audit(
        session,
        principal,
        OperationType.SUBMIT,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "status": archive.status,
            "auto_approved": auto_approved,
            "review_kind": review_kind,
            # Phase 35：终审层级（超管 / 学院管理员）在「无审核人」下兜底提交，必须留痕
            # （Phase 135 §F1 起学院管理员也可触发；数据迁移 / 纠错场景）
            "manual_upload": manual,
            "manual_no_reviewer": bool(manual and not reviewers),
            **sync_detail,
        },
        meta=meta,
    )
    await _emit_archives(
        session, archive, action="archived" if archive.status == "archived" else "submitted"
    )
    return await _to_detail(session, archive)


async def _settle_amend_products(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    meta: dict[str, Any] | None,
    settle: bool,
) -> tuple[int | None, dict[str, Any]]:
    """Phase 83：「归档后修改」把改动**收编成归档产物**（两条路径的单一真源）。

    - `settle=True` → `_review_amend`（学院审核通过）与 `submit_amend`（无审核人免审直通）
      共用：维护档案逐份材料补 `submit` 版本 + 归档 PDF；项目 / 手工档案按
      `edit_pdf_dirty` 重新生成 PDF、并把申请时随带的新版本设为当前版本。
    - `settle=False` → **放弃修改 / 审核退回**共用：把本轮「待删」材料按 `prev_status`
      还原、本轮「待删」文件版本撤销待删标记；并（Phase 130 §A4）**撤掉本轮新增的材料**
      （硬删）—— 只有「放弃修改」取得到本轮锚点，故「审核退回」不撤
      （见 `archive_entry_service.discard_amend_new_materials`）。

    返回 `(pending_no, sync_detail)`。`pending_no` = `request_amend` 时随申请上传的
    新版本号（无则 None），审核记录 / 审计要复用它。

    ⚠️ **必须在清 `review_kind` / `review_submitter_id` 之前调用** ——
    `finalize_pending_entries_for_amend` 走的是「修改中」上下文。
    """
    from app.models.archive import ArchiveVersion
    from app.services import archive_entry_service

    # Phase 90 §7-1（修死查询）：`request_amend` 实际写的是 `action="amend_draft"`
    # （Phase 45 两段式起；`amend_request` 已无任何写入方），此前字面量对不上
    # → 该查询恒空 → `pending_no` 永远 None（随带新文件的申请审核通过后
    # `current_version_id` 不指向新版本；且误走「重生成 PDF」分支）。
    # ⚠️ 必须**只**匹配 `amend_draft`：`submit_amend` 会再写一条 `amend_submit`
    # （其 `version_no` 为 None），若一并匹配、再按 `id DESC` 取首条，就会取到它
    # → `pending_no` 又恒为 None。
    record = (
        await session.scalars(
            select(ReviewRecord)
            .where(
                ReviewRecord.archive_id == archive.id,
                ReviewRecord.action == "amend_draft",
            )
            .order_by(ReviewRecord.id.desc())
        )
    ).first()
    pending_no = int(record.version_no) if record is not None and record.version_no else None
    if not settle:
        # Phase 97 §3.4：审核**退回** → 本轮「待删」材料按 `prev_status` **还原**
        # （只认 `prev_status IS NOT NULL` 的本轮行；历史 `cancelled` 留档一律不动）。
        restored = await archive_entry_service.restore_amend_pending_materials(
            session, archive=archive, principal=principal, meta=meta
        )
        # Phase 97 §3.6：本轮「待删」的项目档案**文件版本**一并撤销待删标记
        # （清 `deleted_at` 与 `source_ref.pending_delete`）；历史软删版本不动。
        versions_restored = 0
        if archive_entry_service.is_project_archive(archive):
            versions_restored = await archive_entry_service.restore_pending_versions(
                session, archive=archive, principal=principal, meta=meta
            )
        # Phase 130 §A4：本轮**新增**的材料一并撤掉（硬删）—— 需求④「取消修改 →
        # 新增的不保留」。与上面的「待删还原」是**两条独立的链**（认的标签不同：
        # 上面认 `prev_status`，这里认 `amend_round_id`）。
        # ⚠️ 判据是严格的：只有「放弃修改」（此刻 `review_kind` 仍为 `ARCHIVE_AMEND_DRAFT`）
        # 取得到本轮锚点；「审核退回」此刻 `review_kind=ARCHIVE_AMEND` → 取不到 → 不撤。
        discarded = await archive_entry_service.discard_amend_new_materials(
            session, archive=archive, principal=principal, meta=meta
        )
        # Phase 130 §A4b：口径兑现 —— §4.2/§4.3/§6 三处写的「**恢复修改前内容**」此前
        # 没人做（只还原「待删」）。此处把本轮**改过内容**的材料回滚到本轮开始前的快照
        # （复用「回退」三步：写回 content + 回滚附件清单 + 落一条 `restore` 版本）。
        # 同样只有「放弃修改」取得到本轮锚点 → 「审核退回」不回滚。
        rolled_back = await archive_entry_service.rollback_amend_entry_contents(
            session, archive=archive, principal=principal, meta=meta
        )
        return pending_no, {
            "pdf_generated": None,
            "entries_restored": restored,
            "versions_restored": versions_restored,
            "entries_discarded": discarded,
            "entries_content_rolled_back": rolled_back,
        }

    # Phase 78 §2.4：维护档案的归档产物是**每份材料的 `submit` 版本 + PDF**，
    # 不是档案级 `archive_version` —— `pending_no` / `edit_pdf_dirty` 那套不适用。
    is_maintenance = archive_entry_service.is_maintenance_archive(archive)

    if pending_no and not is_maintenance:
        version = await session.scalar(
            select(ArchiveVersion).where(
                ArchiveVersion.archive_id == archive.id,
                ArchiveVersion.version_no == pending_no,
            )
        )
        if version is not None:
            archive.current_version_id = int(version.id)

    # Phase 54：只改了**在线表格内容**（没有另传文件）时也要落新版本 ——
    # 审核通过生成新版本，原版本保留在版本链里，不覆盖。
    sync_detail: dict[str, Any] = {"pdf_generated": None}
    if is_maintenance:
        # Phase 78 §2.4：把「修改中」期间改动过、还没落 PDF 的材料补一条 submit 版本
        # （原版本保留在材料历史里）。单条失败不回滚审核结果。
        finalized = await archive_entry_service.finalize_pending_entries_for_amend(
            session, archive=archive, principal=principal, meta=meta
        )
        # Phase 95 §3 / Phase 97 §3.4：把本轮「修改中」**作废**的材料**真删**
        # （教研「删除」的第二段）。同样必须在清 `review_kind` 之前调用；
        # 取不到作用域起点则不删（宁可不删）；单条失败不回滚审核结果。
        # Phase 204 §3.4：被挡住的条目经 `blocked` 出参回传，写进审核响应。
        purge_blocked: list[dict[str, Any]] = []
        purged = await archive_entry_service.purge_amend_cancelled_materials(
            session, archive=archive, principal=principal, meta=meta, blocked=purge_blocked
        )
        sync_detail = {
            "pdf_generated": bool(finalized),
            "entries_finalized": finalized,
            "entries_purged": purged,
        }
        if purge_blocked:
            sync_detail["entries_purge_blocked"] = purge_blocked
    else:
        # Phase 97 §3.4/§3.6：**项目档案**也走同一套批删 —— 材料（`prev_status` 非空）
        # 与文件版本（`source_ref.pending_delete=true`）两条链各自真删；
        # 批删内部逐条 `_hard_delete_material` / `hard_delete_version` 会置
        # `edit_pdf_dirty`（见 `_mark_pdf_dirty_if_project`），下面的重生成链据此
        # 重建项目档案 PDF。维护档案不走本分支（没有 `archive_version` 文件版本）。
        purged = 0
        versions_purged = 0
        purge_blocked = []
        if archive_entry_service.is_project_archive(archive):
            purged = await archive_entry_service.purge_amend_cancelled_materials(
                session, archive=archive, principal=principal, meta=meta, blocked=purge_blocked
            )
            versions_purged = await archive_entry_service.purge_pending_versions(
                session, archive=archive, principal=principal, meta=meta
            )
        # Phase 98 §8：项目档案 PDF 重生成**只认 `edit_pdf_dirty`** —— 删除
        # `pending_no is None` 前置条件，使「随申请上传新版本」与「批删材料 / 版本」
        # 同时存在时也能重生成（新版本照旧设为当前版本，PDF 依据最终状态重建）。
        if bool(getattr(archive, "edit_pdf_dirty", False)):
            try:
                sync_detail = await _sync_form_pdf_to_archive(
                    session, archive=archive, principal=principal
                )
            except Exception as exc:  # noqa: BLE001 - PDF 失败不回滚审核结果
                sync_detail = {
                    "pdf_generated": False,
                    "pdf_error": safe_failure_text(exc, subject="PDF"),
                }
            archive.edit_pdf_dirty = False
        if purged:
            sync_detail["entries_purged"] = purged
        if purge_blocked:
            sync_detail["entries_purge_blocked"] = purge_blocked
        if versions_purged:
            sync_detail["versions_purged"] = versions_purged
    return pending_no, sync_detail


async def request_amend(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: Any,
    file: file_service.AsyncByteReader | None,
    meta: dict[str, Any],
) -> ArchiveDetail:
    """归档档案「修改申请」**第一段**（Phase 37 §3 / Phase 45 两段式）。

    口径（Phase 45 起为两段式）：

    - 只有**已归档**档案可申请；申请后档案**仍是 `archived`**，只打「修改中」标记
      （`review_kind=ARCHIVE_AMEND_DRAFT`），**此时不进审核**；
    - 「修改中」期间**仅申请人本人**可编辑（`ensure_can_edit_archive` 的例外），
      教师与他人仍不能改；改完调用 `submit_amend()` 才真正进入 `ARCHIVE_AMEND` 审核；
    - 申请可附新文件：立刻落 `archive_file` + 一个新版本（`version_no+1`，**不设为当前版本**），
      审核通过才把它设为当前版本；退回则保留为历史版本、档案仍为已归档；
    - 审核复用既有 `review_grant` / 审核链，**不新建审核机制**；
    - 申请人 / 修改原因 / 审核人 / 版本号写入 `review_record`（+ 审计日志）。
    """
    archive = await _get_archive(session, archive_id, include_deleted=True)
    if archive.deleted_at is not None:
        raise not_found("档案不存在")
    _reject_maintenance_review(archive)
    status = str(getattr(archive.status, "value", archive.status))
    if status != str(ArchiveStatus.ARCHIVED):
        raise bad_request("只有已归档档案可以发起修改申请", ErrorCode.INVALID_PARAMETER)
    # Phase 45：已在「修改中」时不允许重复申请 —— 先把上一次的修改提交审核
    if str(getattr(archive.review_kind, "value", archive.review_kind) or "") == REVIEW_KIND_AMEND_DRAFT:
        raise bad_request("该档案已在修改中，请先提交审核", ErrorCode.INVALID_PARAMETER)
    reason = str(getattr(payload, "reason", "") or "").strip()
    if not reason:
        raise bad_request("请填写修改原因", ErrorCode.INVALID_PARAMETER)

    now = dt.datetime.now(tz=dt.UTC)
    version_no: int | None = None
    pending_version: ArchiveVersion | None = None
    if file is not None:
        config = await _config(session)
        allowed = file_service.resolve_allowed_extensions(
            global_extensions=config.get(CONFIG_KEYS["allowed_extensions"]),
            category_extensions=None,
        )
        stored = await file_service.store_upload(
            file,
            allowed_extensions=allowed,
            max_size=int(config.get(CONFIG_KEYS["max_file_size"]) or 0) or None,
            max_filename_length=int(config.get(CONFIG_KEYS["max_filename_length"]) or 200),
        )
        if stored is None:
            raise bad_request("文件上传失败", ErrorCode.INVALID_PARAMETER)
        file_record = await archive_file_repository.create_file(
            session,
            original_name=stored.original_name,
            storage_name=stored.storage_name,
            storage_path=stored.storage_path,
            storage_backend=stored.storage_backend,
            file_kind="original",
            source_file_id=None,
            file_type=stored.file_type,
            mime_type=stored.mime_type,
            file_size=stored.file_size,
            md5=stored.md5,
            sha256=stored.sha256,
            conversion_status=stored.conversion_status,
            conversion_error=None,
            metadata_json=None,
            uploader_id=principal.user_id,
            created_at=now,
        )
        version_no = await archive_file_repository.max_version_no(session, archive.id) + 1
        pending_version = await archive_file_repository.create_version(
            session,
            archive_id=int(archive.id),
            version_no=version_no,
            file_id=file_record.id,
            file_name=stored.original_name,
            file_size=stored.file_size,
            file_type=stored.file_type,
            md5=stored.md5,
            pdf_file_id=None,
            uploader_id=principal.user_id,
            remark=getattr(payload, "version_note", None),
            created_at=now,
        )

    # Phase 45 两段式（第一段）：申请阶段**不进审核** —— 档案仍是 archived，
    # 只打上「修改中」标记；申请人编辑/传附件完成后再调 `submit_amend` 才转 ARCHIVE_AMEND。
    archive.prev_status = status  # 记住申请前是 archived，便于退回时还原
    archive.review_kind = REVIEW_KIND_AMEND_DRAFT
    archive.review_submitter_id = principal.user_id
    archive.updated_at = now
    await session.flush()
    amend_record = ReviewRecord(
        archive_id=int(archive.id),
        reviewer_id=int(principal.user_id),
        action="amend_draft",
        from_status=status,
        to_status=status,
        reason=reason,
        version_no=version_no,
    )
    session.add(amend_record)
    await session.flush()
    if pending_version is not None:
        source_ref = dict(pending_version.source_ref or {})
        source_ref["amend_review_record_id"] = int(amend_record.id)
        pending_version.source_ref = source_ref
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={"action": "amend_request", "reason": reason, "version_no": version_no},
        meta=meta,
    )
    await _emit_archives(session, archive, action="amend_requested")
    await session.flush()
    return await _to_detail(session, archive)


async def submit_amend(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    meta: dict[str, Any],
) -> ArchiveAmendSubmitResult:
    """归档修改「**第二段**」：申请人把「修改中」的档案**提交**（Phase 45 两段式）。

    只有处于 `ARCHIVE_AMEND_DRAFT` 且**本人是申请人**时才允许 —— 判据是
    `can_submit_amend()`（与前端能力位同源，杜绝「按钮能点、一点 403」）。

    Phase 83 §2.1 起**分两支**（口径变更，推翻 phase64/68「维护档案免审」的旧铁律；
    准确表述：**首次提交免审；归档后的修改走审核**）：

    - **有审核人** → `review_kind=ARCHIVE_AMEND`、`status=submitted`（现状），
      学院按 `review_grant` 审，通过 → 新版本生效、退回 → 回到申请人；
    - **无审核人** → **免审直通**：先按审核通过的口径**收编归档产物**
      （维护档案=逐份材料补 `submit` 版本 + 归档 PDF），再 `status=archived`、
      `review_kind=None`、`approved=True`。修掉「无审核人也置 submitted →
      永久卡在审核中，没人能审」（`submit_amend` 此前**完全不解析审核人**）。

    返回体带 `approved`（True=免审已生效 / False=已送审），供前端给准确反馈。
    """
    archive = await _get_archive(session, archive_id, include_deleted=True)
    if archive.deleted_at is not None:
        raise not_found("档案不存在")
    _reject_maintenance_review(archive)
    kind = str(getattr(archive.review_kind, "value", archive.review_kind) or "")
    if kind != REVIEW_KIND_AMEND_DRAFT:
        raise bad_request("当前档案不在「修改中」，无法提交审核", ErrorCode.INVALID_PARAMETER)
    if not can_submit_amend(principal, archive):
        raise forbidden("只有修改申请人可以提交审核", ErrorCode.FORBIDDEN)

    now = dt.datetime.now(tz=dt.UTC)
    review_exempt = bool(
        principal.is_super
        or (
            principal.department_id is None
            and principal.has_permission("maintenance:override")
        )
    )
    reviewers = [] if review_exempt else await _archive_reviewers(session, archive)
    approved = review_exempt or not reviewers
    archive.review_submitter_id = principal.user_id
    archive.updated_at = now
    sync_detail: dict[str, Any] = {"pdf_generated": None}
    if approved:
        # 免审直通：与「审核通过」共用收编逻辑，且**必须**在清 `review_kind`
        # / `review_submitter_id` 之前调用（`_settle_amend_products` 的约束）。
        _, sync_detail = await _settle_amend_products(
            session, principal=principal, archive=archive, meta=meta, settle=True
        )
        archive.review_kind = None
        archive.status = str(ArchiveStatus.ARCHIVED)
        archive.review_submitter_id = None
        archive.prev_status = None
    else:
        archive.review_kind = REVIEW_KIND_AMEND
        archive.status = str(ArchiveStatus.SUBMITTED)
    await session.flush()
    # Phase 109：项目档案「归档后修改」的终态也要把状态同步到材料 —— 此前
    # `submit_amend`（免审直通 / 送审两支）、`_review_amend`、`discard_amend_draft`
    # 三条路径全部漏了这一步，材料会永久停在保存时被打回的 `draft`
    # （见 docs/phase109-project-archive-bucket-and-item-status-sync.md §1.1）。
    # 维护档案在此函数内直接 no-op（不发查询）。
    await _sync_project_items_status(session, archive=archive)
    if approved:
        await _record_project_final_revision(
            session,
            principal=principal,
            archive=archive,
            note="归档后修改免审提交",
            meta=meta,
        )
    session.add(
        ReviewRecord(
            archive_id=int(archive.id),
            reviewer_id=int(principal.user_id),
            action="amend_submit",
            from_status=str(ArchiveStatus.ARCHIVED),
            to_status=str(archive.status),
            reason=None,
        )
    )
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={"action": "amend_submit", "approved": approved, **sync_detail},
        meta=meta,
    )
    await _emit_archives(
        session, archive, action="archived" if approved else "amend_submitted"
    )
    await session.flush()
    return ArchiveAmendSubmitResult(
        archive=await _to_detail(session, archive), approved=approved
    )


async def discard_amend_draft(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    meta: dict[str, Any],
) -> ArchiveDetail:
    """Phase 102 §4.2/§5：**废弃**本轮「归档后修改」（两段式的「第一段撤销」）。

    与 `submit_amend()`（第二段提交）互为逆操作：

    - 权限：`can_discard_amend()`（= 档案「修改中」**且本人是申请人**）→ 否则 403；
    - 恢复：调 `_settle_amend_products(settle=False)` —— 把**本轮**待删材料 / 待删文件版本
      按 `prev_status` 还原（**历史留档的 `cancelled` 一律不动**）；即「恢复修改前内容」；
      Phase 130 §A4：并把**本轮新增**的材料一并撤掉（硬删）—— 见
      `archive_entry_service.discard_amend_new_materials`；
      Phase 130 §A4b：并把本轮**改过内容**的材料**回滚到本轮开始前**（此前口径
      §4.2/§4.3/§6 写「恢复修改前内容」但实现没做）—— 见
      `archive_entry_service.rollback_amend_entry_contents`；
    - 清除 review 状态：`review_kind=None` / `review_submitter_id=None` / `prev_status=None`，
      档案回到 `archived`（两段式第一段从不改 `status`，此处只为幂等兜底）；
    - 审计 `amend_discard`；不过审核、不影响历史版本。
    """
    archive = await _get_archive(session, archive_id, include_deleted=True)
    if archive.deleted_at is not None:
        raise not_found("档案不存在")
    _reject_maintenance_review(archive)
    if not has_pending_amend(archive):
        raise bad_request("当前档案不在「修改中」，无需废弃", ErrorCode.INVALID_PARAMETER)
    if not can_discard_amend(principal, archive):
        raise forbidden("只有修改申请人可以废弃本次修改", ErrorCode.FORBIDDEN)

    now = dt.datetime.now(tz=dt.UTC)
    _pending_no, sync_detail = await _settle_amend_products(
        session, principal=principal, archive=archive, meta=meta, settle=False
    )
    # Phase 200：与「归档修改退回」共用同一段（退回也是取消本轮修改）。
    await _discard_amend_pending_version(
        session, principal=principal, archive=archive, meta=meta
    )

    # 与「审核退回」共用的 settle=False 已恢复本轮待删材料 / 文件版本。
    archive.status = str(ArchiveStatus.ARCHIVED)
    archive.review_kind = None
    archive.review_submitter_id = None
    archive.prev_status = None
    archive.updated_at = now
    await session.flush()
    # Phase 109：废弃本轮修改后档案仍是 `archived` —— 把「保存时被打回 draft」的
    # 材料同步回去，否则该档案会同时留在「我维护中」并从「已归档」漏掉。
    await _sync_project_items_status(session, archive=archive)
    await _sync_maintenance_items_after_amend_discard(session, archive=archive)
    session.add(
        ReviewRecord(
            archive_id=int(archive.id),
            reviewer_id=int(principal.user_id),
            action="amend_discard",
            from_status=str(ArchiveStatus.ARCHIVED),
            to_status=str(ArchiveStatus.ARCHIVED),
            reason=None,
        )
    )
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={"action": "amend_discard", **sync_detail},
        meta=meta,
    )
    await _emit_archives(session, archive, action="amend_discarded")
    await session.flush()
    return await _to_detail(session, archive)


async def review_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    action: str,
    reject_reason: str | None,
    meta: dict[str, Any],
) -> ArchiveDetail:
    """审核档案（手工上传 / 项目档案通道）：`approve → archived` / `reject → 原业务态`。

    Phase 200 §6：退回归档档案的**三类分支彻底拆开**，终态一律不再是 `rejected` ——

    ```text
    删除申请（ARCHIVE_DELETE）   → prev_status（通常 archived），不动协作人
    归档修改（ARCHIVE_AMEND）     → 取消本轮修改，保持 archived（见 `_review_amend`）
    首次提交 / 编辑 / 无标记       → draft，协作人回 returned
    ```

    退回事实与原因仍完整留痕：`review_record`（`action=reject` + `reviewer_id` = 实际审核人）、
    通知、流转记录（operation_log）。Phase 31 的「退回 → `rejected`」口径作废。

    判定口径（2026-10-01）：**以审核授权为准**——本人在该档案的审核人集合内、
    且非提交人/上传人（禁止自审）即可；不再要求角色权限码或组织数据范围。
    退回必须填写原因（schema 层已校验）。
    """
    archive = await _get_archive(session, archive_id)
    _reject_maintenance_review(archive)
    submitter_id = getattr(archive, "review_submitter_id", None)
    self_submitted = principal.user_id == submitter_id or (
        submitter_id is None and principal.user_id == archive.uploader_id
    )
    # Phase 236：教研室主任审自己提交的本室档案是**允许**的（与 `ensure_can_review_archive`
    # 同一个判定函数，禁止两处各判一套）。
    if self_submitted and not _principal_room_lead_self_review(principal, archive):
        raise forbidden("不能审核本人提交的档案", ErrorCode.PERMISSION_DENIED)
    if archive.status != str(ArchiveStatus.SUBMITTED):
        raise bad_request(
            f"当前状态（{archive.status}）不可审核；仅审核中（已提交）可审核",
            ErrorCode.INVALID_PARAMETER,
        )
    reviewers = await _archive_reviewers(session, archive)
    if principal.user_id not in reviewers:
        raise forbidden("不在该档案的审核人范围内", ErrorCode.PERMISSION_DENIED)

    now = dt.datetime.now(tz=dt.UTC)
    review_kind = getattr(archive, "review_kind", None)
    was_edit = review_kind == REVIEW_KIND_EDIT
    is_delete = review_kind == REVIEW_KIND_DELETE
    if review_kind == REVIEW_KIND_AMEND:
        # Phase 37：归档档案的「修改申请」走独立分支
        # （批准 → 新版本生效；退回 → 回到申请人，档案仍为已归档）
        return await _review_amend(
            session,
            principal=principal,
            archive=archive,
            action=action,
            reject_reason=reject_reason,
            meta=meta,
        )
    # Phase 200 §6：**三类退回彻底拆开** —— 删除申请 / 归档修改（上文已分流）/
    # 首次提交。终态一律不再写 `rejected`：删除退回回到申请前状态，首次提交退回落回 `draft`。
    reject_plan: RejectPlan | None = None
    if action == "approve":
        if is_delete:
            # 删除审核通过 → 软删除（保留对象，可经「已删除」筛选恢复/永久删除）
            # prev_status 保留到恢复时用（申请删除时已记录）
            #
            # Phase 204 §A：**先落「删除前状态」再软删除**。此前这里只清 review_kind
            # 就直接 soft_delete，档案停在 `submitted + deleted_at 非空`：
            #   · 列表 / 详情里看起来像「已删除却仍在审核」；
            #   · 下面 `_sync_project_items_status()` 的目标状态取 `archive.status`，
            #     于是材料也被一起写成 `submitted`（本应 `archived`）。
            # 用 `prev_status` 而不是硬编码 `archived`：草稿/待提交状态下申请删除时，
            # 删除前状态不是 archived，硬编码会把档案写错。
            # `prev_status` **不清空** —— `restore_archive()` 靠它还原。
            archive.status = str(getattr(archive, "prev_status", None) or ArchiveStatus.ARCHIVED)
            archive.review_kind = None
            archive.review_submitter_id = None
            archive.updated_at = now
            await session.flush()
            await archive_repository.soft_delete(session, archive, when=now)
        else:
            archive.status = str(ArchiveStatus.ARCHIVED)
            archive.review_kind = None
            archive.review_submitter_id = None
            archive.prev_status = None
    else:
        reject_plan = plan_reject_outcome(
            review_kind=review_kind, prev_status=getattr(archive, "prev_status", None)
        )
        archive.status = reject_plan.status
        archive.prev_status = None
        archive.review_kind = None
        archive.review_submitter_id = None
    archive.updated_at = now
    await session.flush()
    # 2026-10-05：项目档案状态同步到维护项（归档→已归档 / 首次提交退回→草稿）
    await _sync_project_items_status(session, archive=archive)

    sync_detail: dict[str, Any] = {"pdf_generated": None}
    # 2026-10-01：只有在线表格内容真的改过（edit_pdf_dirty）才重新生成归档版本，
    # 纯元数据修改审核通过后不再追加同名 PDF 版本。
    if action == "approve" and was_edit and bool(getattr(archive, "edit_pdf_dirty", False)):
        try:
            sync_detail = await _sync_form_pdf_to_archive(
                session, archive=archive, principal=principal
            )
        except Exception as exc:  # noqa: BLE001 - PDF 失败不回滚审核结果
            sync_detail = {
                "pdf_generated": False,
                "pdf_error": safe_failure_text(exc, subject="PDF"),
            }
        archive.edit_pdf_dirty = False
    if action == "approve" and not is_delete:
        await _record_project_final_revision(
            session,
            principal=principal,
            archive=archive,
            note="项目档案审核通过",
            meta=meta,
        )
    await _recalc_for_task_item(session, archive.task_item_id)

    if action == "reject":
        from app.services import notification_service  # 延迟导入避免循环依赖

        await notification_service.notify_archive_rejected(
            session,
            archive=archive,
            reject_reason=reject_reason,
            reviewed_at=now,
            # Phase 200 §2A：文案按退回类型分流（删除退回不该说「请修改后重新提交」）
            reject_scope="delete" if (reject_plan and reject_plan.kind == "delete") else "submit",
        )
        # Phase 34：**首次提交**退回 → 项目协作人置 returned，负责人再「重新开放」放开权限。
        # 维护档案不建 archive_member，不受影响。
        # Phase 200 §6.2：**删除申请退回不改协作人** —— 那不是一次内容退回，成员权限不该被收回。
        if reject_plan is not None and reject_plan.reset_members:
            await _reject_project_members(session, archive=archive)
        # Phase 200 §6.5：退回结论走**唯一写入口**，reviewer 必须是实际审核人
        # （旧实现在 `_reject_project_members()` 里用已清空的 `review_submitter_id` 写
        #   `review_record.reviewer_id` → NOT NULL 违约，删除申请退回直接 500）。
        await _record_review_decision(
            session,
            archive=archive,
            reviewer_id=int(principal.user_id),
            action="reject",
            from_status=str(ArchiveStatus.SUBMITTED),
            to_status=str(archive.status),
            reason=reject_reason,
        )
    await _audit(
        session,
        principal,
        OperationType.REVIEW,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "action": action,
            "status": archive.status,
            "reject_reason": reject_reason,
            "review_kind": review_kind,
            **sync_detail,
        },
        meta=meta,
    )
    # 事件名仍用 `rejected`：前端实时刷新按事件名分流，与档案终态值无关
    # （Phase 200 起终态是 `draft` / `archived`，不再是 `rejected`）。
    await _emit_archives(
        session, archive, action="rejected" if action == "reject" else "reviewed"
    )
    return await _to_detail(session, archive)


async def _sync_maintenance_items_after_amend_discard(
    session: AsyncSession, *, archive: Archive
) -> int:
    """维护档案「放弃修改」后把材料状态恢复到本轮之前。

    维护档案不使用 `archived` 作为材料状态：
      - 有过 `submit` 版本 → `finalized`
      - 从未提交过 → `draft`
      - `cancelled` 粘性跳过

    仅用于 `discard_amend_draft`（档案仍为 archived、review_kind 已清空）。
    """
    from app.models.maintenance import MaintenanceItem

    if str(getattr(archive, "archive_type", "")) not in (
        str(ArchiveType.MAINTENANCE),
        "MAINTENANCE",
    ):
        return 0
    items = list(
        (
            await session.scalars(
                select(MaintenanceItem).where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.status != "cancelled",
                )
            )
        ).all()
    )
    if not items:
        return 0
    submitted_ids = {
        int(row[0])
        for row in (
            await session.execute(
                select(ArchiveRevision.maintenance_item_id)
                .where(
                    ArchiveRevision.maintenance_item_id.in_([int(i.id) for i in items]),
                    ArchiveRevision.change_type == "submit",
                )
                .group_by(ArchiveRevision.maintenance_item_id)
            )
        ).all()
        if row[0] is not None
    }
    changed = 0
    for item in items:
        if str(item.status) == "cancelled":
            continue
        target = "finalized" if int(item.id) in submitted_ids else "draft"
        if str(item.status) != target:
            item.status = target
            changed += 1
    if changed:
        await session.flush()
    return changed


async def _sync_project_items_status(session: AsyncSession, *, archive: Archive) -> int:
    """项目档案状态变化后同步其维护项状态（**档案状态 → 材料状态的唯一同步点**）。

    2026-10-05 修复：提交/归档/退回只改了 `archive_member`，没改 `maintenance_item`，
    导致「我维护的档案」仍显示「待维护」，点进填报却是「已锁定/只读」。

    Phase 109 补齐调用点：该方法必须覆盖**所有**会改 `archive.status` 的终态路径。
    完整清单（漏一个就会让材料状态永久漂移，见 `docs/phase109-*.md` §1.1）：

    - `submit_archive`（提交；含免审直通）、`review_archive`（审核通过 / 退回）—— 既有；
    - `submit_amend`（归档后修改：免审直通 / 送审两支）—— Phase 109 补；
    - `_review_amend`（归档后修改审核：通过 / **退回**）—— Phase 109 补；
    - `discard_amend_draft`（废弃本轮修改）—— Phase 109 补。

    Phase 110 追加**两个豁免**（用户 2026-10-13 裁决）—— 它们就是「交界规则」：
    档案状态变化由本函数写，但下面两种情形下材料状态**不跟档案走**：

    1. 材料已 `cancelled` → **粘性**，永不复活（SQL 层过滤，见下）；
    2. `archive.review_kind` ∈ {`ARCHIVE_AMEND_DRAFT`, `ARCHIVE_AMEND`}
       （即「修改中 / 修改审核中」）→ 材料归**材料自身动作**管（保存打回 / 提交 / 回退），
       本函数直接 `return 0`、连查询都不发。否则会把「归档后保存」打回的 `draft` 顶回
       `archived`（`archive_entry_service.save_archive_entry:3492` 与本函数直接对撞）。

    维护档案（`archive_type != PROJECT`）在开头直接 `return 0`，**不发任何查询**，
    因此可以被上面这些共用路径无条件调用。
    """
    from app.models.maintenance import MaintenanceItem

    if str(getattr(archive, "archive_type", "")) not in (str(ArchiveType.PROJECT), "PROJECT"):
        return 0
    target = str(getattr(archive.status, "value", archive.status))
    # Phase 200：`rejected` 不再写入档案状态 → 映射移除。
    # 首次提交退回落到 `draft` 时必须把材料一起带回 `draft`，否则出现
    # 「档案是草稿、材料显示已提交」的漂移（Phase 109 §1.1 那类问题的镜像）。
    mapping = {
        str(ArchiveStatus.SUBMITTED): "submitted",
        "reviewing": "submitted",
        str(ArchiveStatus.ARCHIVED): "archived",
        str(ArchiveStatus.DRAFT): "draft",
    }
    item_status = mapping.get(target)
    if not item_status:
        return 0
    # ------------------------------------------------------------------ #
    # Phase 110 §交界规则（用户 2026-10-13 裁决）：
    # **「归档后修改」两态期间，材料归「材料自身动作」管，同步器不得覆盖。**
    #
    # 冲突实证：`archive_entry_service.save_archive_entry:3492` 在「归档后保存」时把材料
    # 打回 `draft`（修改态起点），而本函数会把所有非 `cancelled` 材料写成 `archived` ——
    # 谁后执行谁赢，于是「档案说修改中、材料显示已归档」。
    #
    # ⚠️ 豁免**只覆盖 amend 两态**（`ARCHIVE_AMEND_DRAFT` / `ARCHIVE_AMEND`），
    # **不是**「`review_kind` 只要非空就跳过」：`ARCHIVE_SUBMIT`（首次提交 / 提交审核）
    # 那一路必须继续同步，否则会打回 2026-10-05 修掉的「列表还显示待维护、点进去已锁定」。
    # 守卫用例：`tests/test_phase110_sync_amend_exemption.py::test_submit_flow_still_syncs_materials`。
    # ------------------------------------------------------------------ #
    kind = str(getattr(archive, "review_kind", None) or "")
    if kind in (REVIEW_KIND_AMEND, REVIEW_KIND_AMEND_DRAFT):
        return 0
    items = (
        await session.scalars(
            select(MaintenanceItem).where(
                MaintenanceItem.archive_id == archive.id,
                MaintenanceItem.status != "cancelled",
            )
        )
    ).all()
    for item in items:
        item.status = item_status
    await session.flush()
    return len(items)


def _arm_amend_rollback(archive: Any) -> None:
    """Phase 200 §6.3：把 `review_kind` 临时置回「修改中」，让本轮锚点可解析。

    `archive_entry_service.current_amend_round_id()` 是**严格判据**：只有
    `review_kind == ARCHIVE_AMEND_DRAFT` 才返回本轮锚点（Phase 130 §C-断言 c 钉住的边界 ——
    提交审核后若还认「最近一条 amend_draft」，会让**已进归档产物**的材料被误判成本轮新增、
    从而放行直删）。审核退回当下 `review_kind` 是 `ARCHIVE_AMEND` → 锚点取不到 →
    `discard_amend_new_materials()` / `rollback_amend_entry_contents()` 都静默返回 0，
    于是「退回」只清了标记、**内容根本没回滚**（Phase 200 要修的就是这个）。

    本函数只改**内存标记**；调用方 settle 完立刻把 `review_kind` 清空，不留中间态。
    """
    archive.review_kind = REVIEW_KIND_AMEND_DRAFT


async def _discard_amend_pending_version(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    meta: dict[str, Any] | None,
) -> bool:
    """撤掉本轮「归档后修改」随申请上传的**待定版本**（返回是否真删）。

    「废弃修改」（`discard_amend_draft`）与 Phase 200 起的「审核退回」（`_review_amend`）
    共用：两条路径都是「本轮作废」，当前归档版本必须保持修改前那份 —— 因此只在
    `pending_version.id != current_version_id` 时硬删，避免把生效版本删掉。
    """
    from app.models.archive import ArchiveVersion
    from app.services import archive_entry_service

    amend_record = await session.scalar(
        select(ReviewRecord)
        .where(
            ReviewRecord.archive_id == archive.id,
            ReviewRecord.action == "amend_draft",
        )
        .order_by(ReviewRecord.id.desc())
        .limit(1)
    )
    if amend_record is None:
        return False
    versions = list(
        (
            await session.scalars(
                select(ArchiveVersion).where(ArchiveVersion.archive_id == archive.id)
            )
        ).all()
    )
    pending_version = _amend_version_for_review_record(versions, int(amend_record.id))
    if pending_version is None or int(pending_version.id) == int(
        archive.current_version_id or 0
    ):
        return False
    # 硬删会置 `edit_pdf_dirty`（`_mark_pdf_dirty_if_project`），但「本轮作废」= 回到本轮
    # 之前的样子、归档产物没变 → 恢复调用前的标志（与 `discard_amend_new_materials` 同款）。
    dirty_before = bool(getattr(archive, "edit_pdf_dirty", False))
    await archive_entry_service.hard_delete_version(
        session,
        principal=principal,
        archive=archive,
        version=pending_version,
        meta=meta,
        audit_action="amend_version_discarded",
    )
    archive.edit_pdf_dirty = dirty_before
    return True


async def _record_review_decision(
    session: AsyncSession,
    *,
    archive: Archive,
    reviewer_id: int | None,
    action: str,
    from_status: str | None,
    to_status: str | None,
    reason: str | None,
    version_no: int | None = None,
) -> None:
    """审核结论的**唯一写入口**（Phase 200 §6.5）。

    硬约束：`reviewer_id` 必须是**实际审核人**（`principal.user_id`）。
    绝不能回填 `archive.review_submitter_id` —— 那是**提交人**，且在各退回分支里往往
    已被清空：生产档案 284 的 `null value in column "reviewer_id"` 就是这么来的
    （旧 `_reject_project_members()` 用已清空的 `review_submitter_id` 写审核记录）。

    所有状态变更 → 审核记录 → 通知 → 审计由调用方放在**同一事务**里，
    本函数只负责「落一条记录 + flush」，不单独提交。
    """
    if reviewer_id is None:
        raise ValueError("审核记录必须带实际审核人 reviewer_id，不得为空")
    session.add(
        ReviewRecord(
            archive_id=int(archive.id),
            reviewer_id=int(reviewer_id),
            action=str(action),
            from_status=from_status,
            to_status=to_status,
            reason=reason,
            version_no=version_no,
        )
    )
    await session.flush()


async def _review_amend(
    session: AsyncSession,
    *,
    principal: Principal,
    archive: Archive,
    action: str,
    reject_reason: str | None,
    meta: dict[str, Any],
) -> ArchiveDetail:
    """归档档案「修改申请」的审核（Phase 37 §3.3）。

    - 批准：申请阶段上传的新版本（`version_no`）被设为**当前版本**（原版本保留不覆盖），
      档案仍是 `archived`；只改在线表格内容（无新文件）时按 `edit_pdf_dirty` 现生成新版本；
    - 退回：**取消本轮修改** —— 撤掉本轮新增材料、恢复本轮待删材料与文件版本、
      把改过的内容回滚到本轮开始前，档案保持 `archived`、`review_kind` 清空。
      Phase 54 的「退回 → 回到可编辑状态（保留修改中标记）」口径被 Phase 200 取代：
      退回是**一次否决**，不是「把草稿还给你」；要重改就重新发起修改申请。
    """
    _reject_maintenance_review(archive)
    approved = action == "approve"
    now = dt.datetime.now(tz=dt.UTC)
    # Phase 83：把「修改中」期间的改动**收编成归档产物**抽成共享函数 ——
    # 审核通过（本函数）与「无审核人免审直通」（`submit_amend`）走**同一套**逻辑，
    # 避免两条路径的材料/版本收编口径漂移（Phase 73 老坑：内容改了却没版本）。
    if approved:
        pending_no, sync_detail = await _settle_amend_products(
            session, principal=principal, archive=archive, meta=meta, settle=True
        )
    else:
        # Phase 200 §6.3：退回 = **取消本轮修改**（不再是「回到申请人、留着修改中标记」）。
        # `_settle_amend_products(settle=False)` 里「撤本轮新增材料」「回滚内容」两条链都以
        # **本轮锚点**为判据，而锚点只在 `ARCHIVE_AMEND_DRAFT` 下可解析
        # （`archive_entry_service.current_amend_round_id` 的严格判据）—— 此刻
        # `review_kind` 是 `ARCHIVE_AMEND`，直接调会「一条都不撤、一条都不回滚」。
        # 故先把标记临时置回「修改中」，settle 完再统一清空。
        _arm_amend_rollback(archive)
        pending_no, sync_detail = await _settle_amend_products(
            session, principal=principal, archive=archive, meta=meta, settle=False
        )
        # 本轮随申请上传的待定版本一并撤掉（与「废弃修改」同款：不把幽灵版本留在版本链）。
        await _discard_amend_pending_version(
            session, principal=principal, archive=archive, meta=meta
        )

    archive.status = str(ArchiveStatus.ARCHIVED)
    archive.review_kind = None
    archive.review_submitter_id = None
    archive.prev_status = None
    archive.updated_at = now
    await session.flush()
    # Phase 109：审核通过**与退回**都同步材料状态（退回不排除 —— 退回本身不改
    # `archive.status`，「档案已归档」在申请修改前就成立，同步是**回到申请前状态**，
    # 不是把行推进「已归档」；口径与理由见 docs/phase109-*.md §3.1）。
    await _sync_project_items_status(session, archive=archive)
    if approved:
        await _record_project_final_revision(
            session,
            principal=principal,
            archive=archive,
            note="归档后修改审核通过",
            meta=meta,
        )
    await _record_review_decision(
        session,
        archive=archive,
        reviewer_id=int(principal.user_id),
        action="amend_approve" if approved else "amend_reject",
        from_status=str(ArchiveStatus.SUBMITTED),
        to_status=str(ArchiveStatus.ARCHIVED),
        reason=reject_reason,
        version_no=pending_no if approved else None,
    )
    if not approved:
        from app.services import notification_service  # 延迟导入避免循环依赖

        await notification_service.notify_archive_rejected(
            session,
            archive=archive,
            reject_reason=reject_reason,
            reviewed_at=now,
            # Phase 200 §2A：归档后修改退回 —— 本轮修改已撤销，档案仍是已归档
            reject_scope="amend",
        )
    await _audit(
        session,
        principal,
        OperationType.REVIEW,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "action": "amend_approve" if approved else "amend_reject",
            "version_no": pending_no,
            "reject_reason": reject_reason,
            **sync_detail,
        },
        meta=meta,
    )
    await _emit_archives(
        session, archive, action="amend_reviewed" if approved else "amend_rejected"
    )
    await session.flush()
    return await _to_detail(session, archive)


_TIMELINE_FILTER_KEYS = (
    "username",
    "module",
    "operation_type",
    "target_type",
    "target_id",
    "result",
    "start_time",
    "end_time",
    "request_id",
)


async def _reject_project_members(session: AsyncSession, *, archive: Archive) -> None:
    """**首次提交**退回：项目协作人回 `returned`（负责人再「重新开放」放开权限）。

    只处理 `archive_type=PROJECT` 的档案；维护档案没有成员表，直接跳过。

    Phase 200 §6.2/§6.5 两处口径变更：
    1. **不再写 `ReviewRecord`** —— 审核结论统一由 `_record_review_decision()` 写，
       且 `reviewer_id` 必须是**实际审核人**。旧实现从 `archive.review_submitter_id`
       取 reviewer，而删除申请退回在调用本函数前已把该列清空 → `reviewer_id=NULL`
       → `NotNullViolationError`（生产档案 284 就是这样 500 的）。
    2. **删除申请退出一律不调用本函数**（见 `plan_reject_outcome()` 的 `reset_members`）。
    """
    if getattr(archive, "archive_type", None) != ArchiveType.PROJECT:
        return
    members = (
        await session.scalars(
            select(ArchiveMember).where(ArchiveMember.archive_id == archive.id)
        )
    ).all()
    if not members:
        return
    now = dt.datetime.now(tz=dt.UTC)
    for member in members:
        if member.role != ArchiveMemberRole.OWNER:
            member.status = ArchiveMemberStatus.RETURNED
    await session.flush()
    logger.info(
        "project_archive_rejected",
        extra={"archive_id": int(archive.id), "members": len(members), "at": now.isoformat()},
    )


async def timeline(
    session: AsyncSession, *, principal: Principal, archive_id: int, limit: int = 50
) -> list[ArchiveTimelineEntry]:
    """档案流转时间轴（Phase 23 阶段三 3.3）：读审计日志，按时间由旧到新返回。

    可见性沿用 `can_view`（组织范围/本人/授权/任务项负责人），**不需要 `log:view`**——
    否则教师看不到自己档案的流转；`detail` 经 `sanitize_detail` 兜底脱敏。
    """
    archive = await _get_archive(session, archive_id)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("无权查看该档案流转记录", ErrorCode.DATA_SCOPE_DENIED)

    from app.repositories import log_repository  # 延迟导入避免顶层耦合
    from app.services import log_service

    filters: dict[str, Any] = dict.fromkeys(_TIMELINE_FILTER_KEYS)
    filters["module"] = MODULE
    filters["target_id"] = archive_id
    logs = await log_repository.search_operations(
        session, filters, page=1, page_size=max(1, limit)
    )
    log_user_ids = [
        uid for uid in (getattr(log, "user_id", None) for log in logs) if uid is not None
    ]
    log_roles = await user_repository.roles_for_users(session, log_user_ids)
    entries = [
        ArchiveTimelineEntry(
            id=log.id,
            operation_type=str(log.operation_type),
            operator_name=log.username,
            operator_role=(
                _primary_role_code(log_roles.get(getattr(log, "user_id", None), []))
                if getattr(log, "user_id", None) is not None
                else None
            ),
            result=str(log.result),
            detail=log_service.sanitize_detail(log.detail),
            created_at=log.created_at,
        )
        for log in logs
    ]
    entries.reverse()  # 审计按 id 倒序取出，时间轴改为由旧到新
    return entries


async def delete_or_request(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    reason: str | None = None,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """删除已归档档案：学院/超管直删；本组织教研发起 ARCHIVE_DELETE 审核。"""
    archive = await _get_archive(session, archive_id)
    ctx = await _context_for(session, principal, archive)
    mode = archived_delete_mode(principal, archive, ctx)
    status = str(getattr(archive.status, "value", archive.status))
    if mode == "deny":
        if status != str(ArchiveStatus.ARCHIVED):
            raise bad_request("仅已归档档案可删除", ErrorCode.INVALID_PARAMETER)
        raise forbidden("无权删除该档案", ErrorCode.DATA_SCOPE_DENIED)
    if getattr(archive, "review_kind", None):
        raise conflict("档案正在审核流程中，请先完成当前审核", ErrorCode.CONFLICT)
    clean_reason = (reason or "").strip() or None
    if mode == "direct":
        await delete_archive(
            session,
            principal=principal,
            archive_id=archive_id,
            reason=clean_reason,
            meta=meta,
        )
        return {
            "archive_id": archive_id,
            "deleted": True,
            "review_requested": False,
            "review_kind": None,
            "reviewers": [],
        }
    reviewers = await _resolve_reviewers_for_submitter(
        session, archive, int(principal.user_id)
    )
    if not reviewers:
        raise bad_request("未配置审核人，不能申请删除", ErrorCode.INVALID_PARAMETER)
    now = dt.datetime.now(tz=dt.UTC)
    # Phase 200：**不要覆盖**已有的 `prev_status`。重复申请 / 双击提交时，第二次读到的
    # `status` 已是 `submitted`，覆盖后「退回」会把档案还原成 `submitted`（永久卡在审核中）。
    # 与 `delete_archive()` 的守卫同款：只记第一次（申请前）的状态。
    if archive.prev_status is None:
        archive.prev_status = status
    archive.status = str(ArchiveStatus.SUBMITTED)
    archive.review_kind = REVIEW_KIND_DELETE
    archive.review_submitter_id = int(principal.user_id)
    archive.updated_at = now
    await session.flush()
    from app.services import notification_service

    await notification_service.notify_archive_submitted(
        session,
        archive=archive,
        submitted_at=now,
        actor_id=int(principal.user_id),
    )
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "action": "delete_request",
            "reason": clean_reason,
            "review_kind": REVIEW_KIND_DELETE,
            "prev_status": status,
        },
        meta=meta,
    )
    await _emit_archives(session, archive, action="delete_requested")
    return {
        "archive_id": archive_id,
        "deleted": False,
        "review_requested": True,
        "review_kind": REVIEW_KIND_DELETE,
        "reviewers": reviewers,
    }

async def delete_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    meta: dict[str, Any],
    reason: str | None = None,
) -> None:
    """软删除一份**已归档**档案；非归档档案仍只能在业务配置页撤销。"""
    archive = await _get_archive(session, archive_id)
    ctx = await _context_for(session, principal, archive)
    if not can_delete_archived_archive(principal, archive, ctx):
        status = str(getattr(archive.status, "value", archive.status))
        if status != str(ArchiveStatus.ARCHIVED):
            raise bad_request(
                "仅已归档档案可在档案中心删除", ErrorCode.INVALID_PARAMETER
            )
        raise forbidden("无权删除该档案", ErrorCode.DATA_SCOPE_DENIED)
    now = dt.datetime.now(tz=dt.UTC)
    # 2026-10-01：记住删除前状态，恢复时原样还原（已归档的恢复后仍是已归档，不再走审核）
    if archive.prev_status is None:
        archive.prev_status = str(archive.status)
    await archive_repository.soft_delete(session, archive, when=now)
    await _recalc_for_task_item(session, archive.task_item_id)
    detail: dict[str, Any] = {"soft_delete": True, "objects_retained": True}
    if reason:
        detail["reason"] = reason
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail=detail,
        meta=meta,
    )
    await _emit_archives(session, archive, action="deleted")


async def batch_delete_archives(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_ids: list[int],
    meta: dict[str, Any],
    reason: str | None = None,
) -> dict[str, Any]:
    """批量软删除已归档档案。

    先整批校验、再开始写入：只要选中项包含非归档 / 已删除 / 越权档案，整批拒绝，
    不做“静默跳过一部分”。单批上限由请求 schema 固定为 50。
    """
    requested = list(dict.fromkeys(int(item) for item in archive_ids))
    if not requested:
        raise bad_request("请选择要删除的档案", ErrorCode.INVALID_PARAMETER)
    archives = list(
        (
            await session.scalars(
                select(Archive).where(Archive.id.in_(requested))
            )
        ).all()
    )
    by_id = {int(item.id): item for item in archives}
    missing = [item for item in requested if item not in by_id]
    if missing:
        raise not_found("部分档案不存在", ErrorCode.ARCHIVE_NOT_FOUND)
    ctxs = await _contexts_for(session, principal, archives)
    for archive_id in requested:
        archive = by_id[archive_id]
        if archive.deleted_at is not None:
            raise bad_request("选中的档案已删除", ErrorCode.INVALID_PARAMETER)
        status = str(getattr(archive.status, "value", archive.status))
        if status != str(ArchiveStatus.ARCHIVED):
            raise bad_request(
                "批量删除仅支持已归档档案", ErrorCode.INVALID_PARAMETER
            )
        if not can_delete_archived_archive(principal, archive, ctxs[archive_id]):
            raise forbidden("无权删除选中档案", ErrorCode.DATA_SCOPE_DENIED)

    for archive_id in requested:
        await delete_archive(
            session,
            principal=principal,
            archive_id=archive_id,
            reason=reason,
            meta=meta,
        )
    return {"deleted": len(requested), "archive_ids": requested}

async def restore_archive(
    session: AsyncSession, *, principal: Principal, archive_id: int, meta: dict[str, Any]
) -> ArchiveDetail:
    archive = await _get_archive(session, archive_id, include_deleted=True)
    if archive.deleted_at is None:
        raise conflict("档案未被删除，无需恢复", ErrorCode.CONFLICT)
    ctx = await _context_for(session, principal, archive)
    if not can_restore(principal, ctx):
        raise forbidden("无权恢复该档案", ErrorCode.DATA_SCOPE_DENIED)
    # Phase 61 / P0-1：恢复前先校验编号在「未删除范围」内可用。
    # 部分唯一索引 uq_archive_no 只对 deleted_at IS NULL 生效，所以「一活一删同号」时
    # 直接置 deleted_at=None 会撞索引（原实现 500 + 回显 SQL）；这里提前拦成 409 + 人话。
    config = await _config(session)
    await _ensure_archive_no_available(
        session,
        archive_no=archive.archive_no,
        college_id=archive.college_id,
        duplicate_scope=config.get(CONFIG_KEYS["archive_no_duplicate_scope"]),
        exclude_archive_id=archive.id,
        action_hint="请先处理那条档案（作废 / 删除）或改用新编号后再恢复",
    )
    await archive_repository.restore(session, archive, when=dt.datetime.now(tz=dt.UTC))
    # 2026-10-01：恢复回**删除前的状态**——已归档的恢复后仍是「已归档」，
    # 不再变回「待提交/待审核」逼用户再走一遍审核流程。
    restored_status = archive.prev_status
    if restored_status:
        archive.status = restored_status
    archive.prev_status = None
    archive.review_kind = None
    archive.review_submitter_id = None
    await session.flush()
    await _recalc_for_task_item(session, archive.task_item_id)
    await _audit(
        session,
        principal,
        OperationType.RESTORE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={},
        meta=meta,
    )
    await _emit_archives(session, archive, action="restored")
    return await _to_detail(session, archive)


async def purge_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    meta: dict[str, Any],
    allow_admin_scope: bool = False,
) -> PurgeResult:
    """永久删除：版本引用 → PDF → 原文件 → 数据库记录 → 审计日志。"""
    archive = await _get_archive(session, archive_id, include_deleted=True)
    await _ensure_purge_ready(
        session, principal, archive, allow_admin_scope=allow_admin_scope
    )
    now = dt.datetime.now(tz=dt.UTC)

    object_keys = await archive_file_repository.object_keys_for_archive(session, archive_id)
    file_ids = await archive_file_repository.file_ids_for_archive(session, archive_id)

    # 在线表格/附件的存储对象不在 archive_file 里，永久删除时必须单独收集，否则数据库行删了存储会泄漏
    if archive.task_item_id is not None:
        form_instance_ids = list(
            (
                await session.execute(
                    select(ArchiveFormInstance.id).where(
                        ArchiveFormInstance.task_item_id == archive.task_item_id
                    )
                )
            )
            .scalars()
            .all()
        )
    else:
        form_instance_ids = list(
            (
                await session.execute(
                    select(ArchiveFormInstance.id).where(
                        ArchiveFormInstance.archive_id == archive.id
                    )
                )
            )
            .scalars()
            .all()
        )
    form_object_keys: list[str] = []
    if form_instance_ids:
        pdf_keys = (
            await session.execute(
                select(ArchiveFormPdf.storage_path).where(
                    ArchiveFormPdf.instance_id.in_(form_instance_ids)
                )
            )
        ).scalars().all()
        attachment_keys = (
            await session.execute(
                select(ArchiveFormAttachment.storage_path).where(
                    ArchiveFormAttachment.instance_id.in_(form_instance_ids)
                )
            )
        ).scalars().all()
        form_object_keys = list(dict.fromkeys([*pdf_keys, *attachment_keys]))

    # 1) 解除版本引用（软删除版本，可恢复信息在对象被删前仍完整）
    versions = await archive_file_repository.list_versions(session, archive_id)
    for version in versions:
        version.deleted_at = now
    await session.flush()

    # 2) 删除 PDF 派生对象，3) 删除原文件对象
    deleted_objects = 0
    pending: list[str] = []
    for key in [*object_keys, *form_object_keys]:
        if file_service.delete_object(key):
            deleted_objects += 1
        else:
            pending.append(key)

    # 4) 删除数据库记录（先推实时信号：删完就拿不到编号与组织了）
    await _emit_archives(session, archive, action="purged")
    await archive_grant_repository.delete_for_archive(session, archive_id)
    archive.current_version_id = None
    await session.flush()
    versions_removed = await archive_file_repository.hard_delete_versions(session, archive_id)
    await archive_file_repository.hard_delete_files(session, file_ids)
    task_item_id = archive.task_item_id
    await archive_repository.hard_delete(session, archive_id)

    # 5) 审计日志（与数据库变更同一事务）
    cleanup_task_id = uuid.uuid4().hex
    await _audit(
        session,
        principal,
        OperationType.PURGE,
        target_id=archive_id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "cleanup_task_id": cleanup_task_id,
            "objects_removed": deleted_objects,
            "objects_pending": pending,
            "versions_removed": versions_removed,
        },
        meta=meta,
    )
    await _recalc_for_task_item(session, task_item_id)
    return PurgeResult(
        archive_id=archive_id,
        cleanup_task_id=cleanup_task_id,
        deleted_objects=deleted_objects,
        versions_removed=versions_removed,
    )


async def batch_purge_archives(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_ids: list[int],
    meta: dict[str, Any],
) -> dict[str, Any]:
    """批量永久删除已软删除档案；先整批鉴权，再逐条执行物理清理。"""
    requested = list(dict.fromkeys(int(item) for item in archive_ids))
    if not requested:
        raise bad_request("请选择要永久删除的档案", ErrorCode.INVALID_PARAMETER)
    archives = list(
        (
            await session.scalars(
                select(Archive).where(Archive.id.in_(requested))
            )
        ).all()
    )
    by_id = {int(item.id): item for item in archives}
    if any(item not in by_id for item in requested):
        raise not_found("部分档案不存在", ErrorCode.ARCHIVE_NOT_FOUND)
    ctxs = await _contexts_for(session, principal, archives)
    for archive_id in requested:
        archive = by_id[archive_id]
        if archive.deleted_at is None:
            raise bad_request("仅已删除档案可永久删除", ErrorCode.INVALID_PARAMETER)
        if not can_purge(principal, ctxs[archive_id]):
            raise forbidden("无权永久删除选中档案", ErrorCode.DATA_SCOPE_DENIED)
    for archive_id in requested:
        await purge_archive(
            session,
            principal=principal,
            archive_id=archive_id,
            meta=meta,
        )
    return {"purged": len(requested), "archive_ids": requested}

# --------------------------------------------------------------------------- #
# Phase 96 §4：丢弃「从未提交过的草稿」（物理删、不留记录）
# --------------------------------------------------------------------------- #
# `archive_revision.change_type` 的「提交」取值（取值域见 models/archive.py 的约束）
_REVISION_CHANGE_SUBMIT = "submit"
# 三条护栏共用同一句拒绝文案（方案 §4.3 写死；不含禁用词）
_DISCARD_GUARD_MESSAGE = "该档案已提交、已归档，不能舍弃"
#: 第二条拒绝原因（2026-10-16 用户裁决）—— 「丢弃未提交草稿」**只针对手动建档**的档案：
#: 派发填写（维护链 / 项目下发）的档案即使还没提交，也不该「关掉详情就被丢掉」。
_DISCARD_DISPATCHED_MESSAGE = "该档案是派发填写的，不能按「未提交草稿」丢弃；请走正常流程"


def _discard_owner_ok(principal: Principal, archive: Archive) -> bool:
    """丢弃草稿的**权限**判据（Phase 96 §0.1 更正 2）：超管、建档人本人。"""
    if principal.is_super:
        return True
    return int(getattr(archive, "uploader_id", 0) or 0) == int(principal.user_id)


def _is_manual_archive(archive: Any) -> bool:
    """**手动建档**的档案（`POST /archives`）—— 只有它的草稿才适用「未提交即不留记录」。

    判据用**现成字段**（不新造标记）：手动建档三条归属键皆空 ——
    - `series_key`：维护链建的档必有；
    - `project_id`：项目下发 / 配置生成的项目档必有；
    - `task_item_id`：任务通道建的档必有。

    注意：**手动建档会建 PROJECT 类型**；不能按 `archive_type` 排除，否则手动项目草稿
    关闭时不会物理删除。真正的项目下发档靠 `project_id` 区分。
    """
    return all(
        not getattr(archive, name, None)
        for name in ("series_key", "project_id", "task_item_id")
    )


def _discard_guard_reason(
    archive: Any, *, has_version: bool, has_submit_revision: bool
) -> str | None:
    """Phase 96 §4.3：**丢弃草稿的四条护栏**（**纯函数**，可直接跑矩阵）。

    四条**同时**成立才算「可以丢弃」；任一不成立即返回拒绝原因，全部成立返回 `None`：

    1. **只针对手动建档**（`_is_manual_archive`）——「派发填写」的档案（维护链 / 项目下发）
       即使还没提交也不该被「关掉详情就丢」（**2026-10-16 用户裁决**）；
    2. `status == 'draft'`；
    3. 无 `archive_version`（`has_version is False`）；
    4. 无 `change_type='submit'` 的 `archive_revision`（`has_submit_revision is False`）。

    `POST /archives` 建出来的草稿**一条版本都没有** —— 一旦出现任一版本，就说明它已经
    走过提交 / 归档流程，「丢弃」会抹掉审计链，必须拒绝（改走既有删除链路）。
    """
    # ⚠️ 放在**最前**：`_can_discard_draft` 的「零查询短路」也走本函数 —— 派发档案因此
    # **一次库都不查**就返回不可丢弃（能力位据此为 False，前端**不弹**「档案尚未提交」）。
    if not _is_manual_archive(archive):
        return _DISCARD_DISPATCHED_MESSAGE
    if str(getattr(archive, "status", "") or "") != str(ArchiveStatus.DRAFT):
        return _DISCARD_GUARD_MESSAGE
    if has_version:
        return _DISCARD_GUARD_MESSAGE
    if has_submit_revision:
        return _DISCARD_GUARD_MESSAGE
    return None


async def _draft_version_state(
    session: AsyncSession, archive_id: int
) -> tuple[bool, bool]:
    """取「有没有版本 / 有没有 submit 版本」——丢弃草稿的取数层（两条护栏各查一次）。"""
    has_version = bool(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveVersion)
            .where(ArchiveVersion.archive_id == int(archive_id))
        )
    )
    has_submit_revision = bool(
        await session.scalar(
            select(func.count())
            .select_from(ArchiveRevision)
            .where(
                ArchiveRevision.archive_id == int(archive_id),
                ArchiveRevision.change_type == _REVISION_CHANGE_SUBMIT,
            )
        )
    )
    return has_version, has_submit_revision


async def _can_discard_draft(
    session: AsyncSession, principal: Principal, archive: Archive
) -> bool:
    """Phase 96 §4.7：**能否丢弃这份草稿** —— 能力位 `can_discard_draft` 的唯一真源。"""
    if not _discard_owner_ok(principal, archive):
        return False
    # 零查询短路：状态不对 / **非手动建档**时不必查库（同一纯函数判定；两个 flag 传 False 只可能
    # 命中「非手动建档」或「状态」那两条）。
    if (
        _discard_guard_reason(archive, has_version=False, has_submit_revision=False)
        is not None
    ):
        return False
    has_version, has_submit_revision = await _draft_version_state(session, int(archive.id))
    return (
        _discard_guard_reason(
            archive, has_version=has_version, has_submit_revision=has_submit_revision
        )
        is None
    )


async def discard_draft_archive(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    meta: dict[str, Any],
) -> ArchiveDiscardResult:
    """Phase 96 §4：**丢弃「从未提交过的草稿」** —— 物理删、**不留记录**（甲方案）。

    与 `DELETE /archives/{id}`（软删、留记录、可恢复）**刻意分开**；也不放宽 `archive:purge`。

    - 权限：超管、建档人本人（`_discard_owner_ok`）→ 不满足 **403**；
    - 护栏：`_discard_guard_reason` 三条 → 不满足 **400**「该档案已提交、已归档，不能舍弃」；
    - 清理顺序：材料 → 实例 → 附件 → 归档 PDF → 原文件 → 删 `archive` 行。
      **材料必须先删**：`maintenance_item.archive_id` 是 `ondelete=SET NULL`，
      先删档案行会把材料置成孤儿；`archive_revision` / `archive_form_instance` 等
      下游是 `ondelete=CASCADE`，随档案行一起走；
    - 审计：一条 `operation_type=DELETE`、`detail.action='discard_draft_archive'`。
    """
    archive = await _get_archive(session, archive_id)
    if not _discard_owner_ok(principal, archive):
        raise forbidden("无权舍弃该档案", ErrorCode.DATA_SCOPE_DENIED)
    has_version, has_submit_revision = await _draft_version_state(session, int(archive.id))
    reason = _discard_guard_reason(
        archive, has_version=has_version, has_submit_revision=has_submit_revision
    )
    if reason is not None:
        raise bad_request(reason, ErrorCode.INVALID_PARAMETER)

    return await _discard_draft_core(
        session, archive=archive, principal=principal, meta=meta
    )


async def _discard_draft_core(
    session: AsyncSession,
    *,
    archive: Archive,
    principal: Principal,
    meta: dict[str, Any],
    audit_action: str = "discard_draft_archive",
    audit_reason: str | None = None,
    delete_assignments: bool = False,
) -> ArchiveDiscardResult:
    """**丢弃一份草稿的唯一删除实现**（Phase 141 §1 从 `discard_draft_archive` 抽出）。

    ⚠️ **权限与四条护栏不在这里** —— 调用方必须先过 `_discard_owner_ok` +
    `_discard_guard_reason`：`discard_draft_archive` 会抛 403 / 400，
    `discard_my_stale_drafts` 直接跳过该条。本函数**只负责删**。

    抽出来的意义：删除只能有**一套**（材料级联 → 实时信号 → 授权行 → 档案行 → 审计）。
    第二个入口（进列表即清）如果自己抄一遍级联，迟早漏掉某一步（Phase 136 的教训同型）。

    `audit_action` / `audit_reason` 让两个入口在**同一条审计**里可区分（`detail.action` /
    `detail.reason`）：手工丢弃仍是 `discard_draft_archive`，自动清理记
    `discard_draft_archive_auto` + `reason='on_list_load'`。

    Phase 163：`delete_assignments=True` 是「撤销 = 全删」的开关（维护档案专用）。
    遍历材料时先收 `assignment_id` 集合，材料删完后按 id 物理删 `maintenance_assignment`——
    顺序不能反：`maintenance_item.assignment_id` 是 `ON DELETE SET NULL`，先删配置会把
    材料的归属悄悄抹成 NULL，之后再也找不到「这条档案属于哪条配置」。
    审计里补 `assignments` 计数（只在开关打开时出现，`discard_draft_archive` 的
    `detail` 形状**逐字不变**）。
    """
    archive_pk = int(archive.id)
    archive_name = f"{archive.archive_no} {archive.name}"

    # 1) 材料（含已作废）：复用既有「真删级联」（revision / 版本 / 附件 / 实例 / PDF / 物理文件）。
    #    `write_audit=False` —— 丢弃只写**一条**档案级审计，不产生 N 条「材料删除」噪音。
    #    `enforce_handover=False` —— **整档丢弃**：档案本体随后就物理删，接棒没有落点；
    #    不跳过就会被 DR-001 的守卫拦住（现象：关详情丢草稿弹「唯一承载…不能删除」，草稿删不掉）。
    from app.services import archive_entry_service

    items = list(
        (
            await session.scalars(
                select(MaintenanceItem).where(MaintenanceItem.archive_id == archive_pk)
            )
        ).all()
    )
    # Phase 163：先取配置 id，再删材料（见 docstring 里「顺序不能反」）
    assignment_ids: set[int] = set()
    for item in items:
        raw_assignment_id = getattr(item, "assignment_id", None)
        if raw_assignment_id is not None:
            assignment_ids.add(int(raw_assignment_id))
    files_removed = 0
    files_pending = 0
    for item in items:
        removed = await archive_entry_service._hard_delete_material(
            session,
            principal=principal,
            item=item,
            archive=archive,
            meta=meta,
            write_audit=False,
            enforce_handover=False,
        )
        files_removed += int(removed.get("deleted_files") or 0)
        files_pending += int(removed.get("files_pending") or 0)

    # 1b) Phase 163：配置行一并物理删（维护档案「撤销」= 全删）
    assignments_removed = 0
    if delete_assignments and assignment_ids:
        from app.models.maintenance import MaintenanceAssignment

        await session.execute(
            delete(MaintenanceAssignment).where(
                MaintenanceAssignment.id.in_(sorted(assignment_ids))
            )
        )
        assignments_removed = len(assignment_ids)

    # 2) 先推实时信号（删完就拿不到编号与组织了）
    await _emit_archives(session, archive, action="deleted")
    # 3) 授权行 + 档案行（`archive_member` / `archive_revision` / `archive_form_instance` /
    #    `review_record` 等下游靠 FK CASCADE 一并清除）
    await archive_grant_repository.delete_for_archive(session, archive_pk)
    await archive_repository.hard_delete(session, archive_pk)

    # 4) 审计（与数据库变更同一事务）
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        target_id=archive_pk,
        target_name=archive_name,
        detail={
            "action": audit_action,
            "archive_no": archive.archive_no,
            "materials": len(items),
            "files_removed": files_removed,
            # Phase 163：物理文件删除失败的对象数（不阻断，留给清理脚本）
            **({"objects_pending": files_pending} if delete_assignments else {}),
            **({"assignments": assignments_removed} if delete_assignments else {}),
            # Phase 141：自动清理（进列表即清）要能和自己点的「放弃并离开」分开 ——
            # 手工入口不传 `audit_reason`，detail 形状因此**逐字不变**。
            **({"reason": audit_reason} if audit_reason else {}),
        },
        meta=meta,
    )
    return ArchiveDiscardResult(
        archive_id=archive_pk,
        discarded=True,
        materials=len(items),
        files_removed=files_removed,
        assignments=assignments_removed,
    )


# --------------------------------------------------------------------------- #
# Phase 141 §2：进「我的档案」即清 —— **本人**「从未提交」的手工草稿
# --------------------------------------------------------------------------- #
#: 一次最多清多少条（某天某账号积了几千条草稿时，进列表不该被拖住）
_STALE_DRAFT_BATCH_LIMIT = 200
#: 自动清理的审计动作（`detail.action`）—— 与手工「放弃并离开」区分开
_AUTO_DISCARD_AUDIT_ACTION = "discard_draft_archive_auto"


def _stale_draft_candidates_stmt(user_id: int, limit: int) -> Select[tuple[Archive]]:
    """「本人残留手工草稿」的**候选集**查询（Phase 141 §2）。

    ⚠️ **只筛候选，不当终判** —— 逐条还要过 `_is_manual_archive` + `_discard_guard_reason`
    （与手工丢弃**同一套判据**，不另写一份）。这里先排掉明显不相干的行，避免每进一次
    列表就为每条 `draft` 扫一遍版本表。

    - `uploader_id` = 本人：**越权边界** —— 连超管也不清别人的草稿（这是「我的档案」页的
      副作用，不是管理工具）；
    - `deleted_at IS NULL`：软删的行归 `DELETE` / `restore` 链路，不在这里二次处理；
    - `status='draft'`：已提交 / 已退回 / 已归档一律不看；
    - `series_key` / `project_id` / `task_item_id` 皆空 = **手动建档**（与 `_is_manual_archive`
      同一组判据，SQL 侧先粗筛）；
    - `review_kind != 'ARCHIVE_AMEND_DRAFT'`：**「修改中」绝不在候选集** —— 自动清理若碰上它，
      等于把正在改的内容抹掉（DR-012 的硬边界）；
    - `ORDER BY created_at, id` + `LIMIT`：老草稿优先，一次有上限，**幂等**。
    """
    return (
        select(Archive)
        .where(
            Archive.uploader_id == int(user_id),
            Archive.deleted_at.is_(None),
            Archive.status == str(ArchiveStatus.DRAFT),
            Archive.series_key.is_(None),
            Archive.project_id.is_(None),
            Archive.task_item_id.is_(None),
            or_(
                Archive.review_kind.is_(None),
                Archive.review_kind != REVIEW_KIND_AMEND_DRAFT,
            ),
        )
        .order_by(Archive.created_at.asc(), Archive.id.asc())
        .limit(int(limit))
    )


async def discard_my_stale_drafts(
    session: AsyncSession,
    *,
    principal: Principal,
    meta: dict[str, Any],
    limit: int = _STALE_DRAFT_BATCH_LIMIT,
) -> dict[str, int]:
    """Phase 141 §2：**清掉本人「从未提交」的手工草稿**（进「我的档案」时调用）。

    背景：关浏览器 / 刷新 / 断网留下的手工草稿没有任何关闭钩子能接住（见 DR-011 §11.4 的
    已知差异），它们既不可见也无用 —— 用户裁决「进列表就删」，**不做夜间兜底、不加时间阈值、
    不弹提示**。

    - **只清本人**（`uploader_id == principal.user_id`）、**只清手工档**（`_is_manual_archive`）、
      **只清从未提交**（`_discard_guard_reason` 四条全绿）；
    - **「修改中」不清**（候选集已排除 `review_kind=ARCHIVE_AMEND_DRAFT`，逐条判据再兜一层）
      —— 自动回滚会抹掉别人 / 本人正在改的内容；
    - **单条失败不中断**：`begin_nested()` 保存点让一条失败只回滚它自己并跳过计数 ——
      否则 PG 事务进入 aborted 态，后续每句 SQL 都报 `InFailedSqlTransaction`，
      整个请求 500，前面删掉的那些也会随事务一起回滚；
    - **幂等**：清完再调一次返回 `{"discarded": 0, ...}`；
    - 审计记在**本人名下**（`_audit(principal, ...)`，不新增 system 身份），
      `detail.action='discard_draft_archive_auto'` + `detail.reason='on_list_load'`。
    """
    stmt = _stale_draft_candidates_stmt(int(principal.user_id), limit)
    candidates = list((await session.scalars(stmt)).all())

    discarded = 0
    skipped = 0
    for archive in candidates:
        try:
            async with session.begin_nested():
                # 双保险：候选集已按 `uploader_id` / `review_kind` 筛过，这里再判一次 ——
                # 将来谁改宽了 SQL，也不至于把别人的草稿或「修改中」的档删掉。
                # ⚠️ 这里**不用** `_discard_owner_ok`（它对超管恒 True）：本入口是
                # 「我的档案」页的副作用，**只清本人**，超管也不越权。
                if int(getattr(archive, "uploader_id", 0) or 0) != int(principal.user_id):
                    skipped += 1
                    continue
                if (
                    str(getattr(archive, "review_kind", "") or "")
                    == REVIEW_KIND_AMEND_DRAFT
                ):
                    skipped += 1
                    continue
                if not _is_manual_archive(archive):
                    skipped += 1
                    continue
                has_version, has_submit_revision = await _draft_version_state(
                    session, int(archive.id)
                )
                if (
                    _discard_guard_reason(
                        archive,
                        has_version=has_version,
                        has_submit_revision=has_submit_revision,
                    )
                    is not None
                ):
                    skipped += 1
                    continue
                await _discard_draft_core(
                    session,
                    archive=archive,
                    principal=principal,
                    meta=meta,
                    audit_action=_AUTO_DISCARD_AUDIT_ACTION,
                    audit_reason="on_list_load",
                )
            discarded += 1
        except Exception:  # noqa: BLE001 —— 「一条失败不中断」是本节的明确口径
            skipped += 1
            logger.warning(
                "自动清理草稿失败，已跳过 archive_id=%s", getattr(archive, "id", None)
            )
    return {"discarded": discarded, "skipped": skipped}


async def download_target(
    session: AsyncSession, *, principal: Principal, archive_id: int, meta: dict[str, Any]
) -> tuple[ArchiveFile, str]:
    """下载当前版本原文件：返回 (文件记录, 展示文件名)。"""
    archive = await _get_archive(session, archive_id)
    # Phase 100 §4：整档下载闸（填报中 / 已退回 → 403）—— 与批量 / 整档 ZIP **同源**。
    _download_ok, _download_block = await can_download_archive(
        session, principal=principal, archive=archive
    )
    if not _download_ok:
        raise forbidden(_download_block or "无权下载该档案", ErrorCode.DATA_SCOPE_DENIED)
    if not archive.current_version_id:
        raise not_found("档案尚无有效版本", ErrorCode.FILE_NOT_FOUND)
    version = await archive_file_repository.get_version(session, archive.current_version_id)
    if version is None:
        raise not_found("档案尚无有效版本", ErrorCode.FILE_NOT_FOUND)
    files = await archive_file_repository.files_by_ids(session, [version.file_id])
    file_record = files.get(version.file_id)
    if file_record is None:
        raise not_found("文件记录不存在", ErrorCode.FILE_NOT_FOUND)
    if not file_service.object_exists(file_record.storage_path):
        raise not_found("文件对象不存在", ErrorCode.FILE_NOT_FOUND)
    await _audit(
        session,
        principal,
        OperationType.DOWNLOAD,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={"version_id": version.id, "file_id": file_record.id},
        meta=meta,
    )
    return file_record, version.file_name


# --------------------------------------------------------------------------- #
# 导出与责任视图
# --------------------------------------------------------------------------- #
async def export_archives(
    session: AsyncSession, *, principal: Principal, **filters: Any
) -> bytes:
    archives = await archive_repository.list_all(
        session,
        spec_clauses=visibility_clauses(principal),
        **filters,
    )
    reads = await _to_reads(session, archives)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "档案清单"
    sheet.append(EXPORT_HEADERS)
    for row in reads:
        sheet.append(
            [
                row.archive_no,
                row.name,
                row.category_name or "",
                row.college_name or "",
                row.department_name or "",
                row.year,
                row.responsible_name or "",
                row.uploader_name or "",
                str(row.status),
                row.version_count,
                row.created_at.strftime("%Y-%m-%d %H:%M:%S"),
                row.updated_at.strftime("%Y-%m-%d %H:%M:%S"),
            ]
        )
    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


async def responsibilities(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> ResponsibilityResult:
    archive_counts = await archive_repository.archive_counts_by_responsible(
        session,
        spec_clauses=visibility_clauses(principal),
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
    )
    item_counts = await archive_repository.task_item_counts_by_responsible(
        session,
        data_scope=principal.data_scope,
        scope_college_id=principal.college_id,
        scope_department_id=principal.department_id,
        scope_user_id=principal.user_id,
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
    )
    user_ids = sorted(set(archive_counts) | set(item_counts))
    if not user_ids:
        return ResponsibilityResult(year=year, rows=[], total=0)
    labels = await user_repository.user_labels(session, user_ids)
    locations = await archive_repository.location_by_user(session, user_ids)
    dept_ids = [loc for pair in locations.values() for loc in pair if loc]
    dept_names = await user_repository.names_for_departments(session, dept_ids)

    rows: list[ResponsibilityRow] = []
    for user_id in user_ids:
        required, submitted = item_counts.get(user_id, (0, 0))
        college, department = locations.get(user_id, (None, None))
        rows.append(
            ResponsibilityRow(
                responsible_user_id=user_id,
                real_name=labels.get(user_id, (None, None))[1],
                username=labels.get(user_id, (None, None))[0],
                college_id=college,
                college_name=dept_names.get(college) if college else None,
                department_id=department,
                department_name=dept_names.get(department) if department else None,
                archive_count=archive_counts.get(user_id, 0),
                required_count=required,
                submitted_count=submitted,
                pending_count=max(required - submitted, 0),
            )
        )
    rows.sort(key=lambda r: (-r.archive_count, -r.required_count, r.responsible_user_id))
    return ResponsibilityResult(year=year, rows=rows, total=len(rows))


# --------------------------------------------------------------------------- #
# 档案级授权
# --------------------------------------------------------------------------- #
async def list_grants(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> list[GrantRead]:
    archive = await _get_archive(session, archive_id, include_deleted=True)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法查看该档案授权", ErrorCode.DATA_SCOPE_DENIED)
    return await _grant_reads(session, archive_id)


async def _grant_reads(session: AsyncSession, archive_id: int) -> list[GrantRead]:
    records = await archive_grant_repository.list_grants(session, archive_id)
    if not records:
        return []
    grant_user_ids = [r.user_id for r in records]
    labels = await user_repository.user_labels(session, grant_user_ids)
    grant_roles = await user_repository.roles_for_users(session, grant_user_ids)
    return [
        GrantRead(
            id=r.id,
            user_id=r.user_id,
            username=labels.get(r.user_id, (None, None))[0],
            real_name=labels.get(r.user_id, (None, None))[1],
            role=_primary_role_code(grant_roles.get(r.user_id, [])),
            access_level=AccessLevel(r.access_level),
            expires_at=r.expires_at,
            granted_by=r.granted_by,
            granted_at=r.created_at,
        )
        for r in records
    ]


async def replace_grants(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: GrantsReplace,
    meta: dict[str, Any],
) -> list[GrantRead]:
    archive = await _get_archive(session, archive_id, include_deleted=True)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法管理该档案授权", ErrorCode.DATA_SCOPE_DENIED)

    now = dt.datetime.now(tz=dt.UTC)
    for item in payload.items:
        await _validate_grantee(session, principal, item=item)

    keep = [item.user_id for item in payload.items]
    removed = await archive_grant_repository.soft_delete_since(
        session, archive_id, keep, when=now
    )
    for item in payload.items:
        existing = await archive_grant_repository.get_by_user(
            session, archive_id, item.user_id, include_deleted=True
        )
        if existing is None:
            await archive_grant_repository.create(
                session,
                archive_id=archive_id,
                user_id=item.user_id,
                access_level=str(item.access_level),
                granted_by=principal.user_id,
                expires_at=item.expires_at,
                created_at=now,
                updated_at=now,
            )
        else:
            await archive_grant_repository.revive_or_update(
                session,
                existing,
                access_level=str(item.access_level),
                expires_at=item.expires_at,
                granted_by=principal.user_id,
                when=now,
            )
    await _audit(
        session,
        principal,
        OperationType.PERMISSION_CHANGE,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={
            "grants": [
                {"user_id": i.user_id, "level": str(i.access_level)} for i in payload.items
            ],
            "revoked": removed,
        },
        meta=meta,
    )
    return await _grant_reads(session, archive_id)


async def _validate_grantee(
    session: AsyncSession, principal: Principal, *, item: GrantItem
) -> None:
    user = await user_repository.get_by_id(session, item.user_id)
    if user is None or user.deleted_at is not None:
        raise bad_request("被授权用户不存在", ErrorCode.USER_NOT_FOUND)
    if user.status != 1:
        raise bad_request("被授权用户已被禁用", ErrorCode.RESOURCE_DISABLED)
    if principal.data_scope == DataScope.ALL:
        return
    if (
        principal.data_scope == DataScope.COLLEGE
        and principal.college_id is not None
        and user.college_id == principal.college_id
    ):
        return
    if (
        principal.data_scope == DataScope.DEPARTMENT
        and principal.department_id is not None
        and user.department_id == principal.department_id
    ):
        return
    raise forbidden("被授权用户超出数据范围", ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 版本链（Phase 9）
# --------------------------------------------------------------------------- #
async def _version_reads(
    session: AsyncSession,
    versions: list[Any],
    *,
    current_version_id: int | None = None,
) -> list[VersionRead]:
    if not versions:
        return []
    files = await archive_file_repository.files_by_ids(session, [v.file_id for v in versions])
    labels = await user_repository.user_labels(session, [v.uploader_id for v in versions])
    reads: list[VersionRead] = []
    for version in versions:
        file_record = files.get(version.file_id)
        reads.append(
            VersionRead(
                id=version.id,
                archive_id=version.archive_id,
                version_no=version.version_no,
                file_name=version.file_name,
                file_size=version.file_size,
                file_type=version.file_type,
                md5=version.md5,
                uploader_id=version.uploader_id,
                uploader_name=labels.get(version.uploader_id, (None, None))[1],
                conversion_status=(
                    file_record.conversion_status if file_record is not None else None
                ),
                pdf_file_id=version.pdf_file_id,
                is_current=version.id == current_version_id,
                remark=version.remark,
                created_at=version.created_at,
            )
        )
    return reads


async def list_versions(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> VersionListResult:
    """历史版本列表；入口复用同一套档案可见性判定。"""
    archive = await _get_archive(session, archive_id, include_deleted=True)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法查看该档案版本", ErrorCode.DATA_SCOPE_DENIED)
    versions = await archive_file_repository.list_versions(session, archive_id)
    items = await _version_reads(
        session, list(versions), current_version_id=archive.current_version_id
    )
    return VersionListResult(
        archive_id=archive.id,
        current_version_id=archive.current_version_id,
        items=items,
        total=len(items),
    )


async def delete_version(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    version_id: int,
    meta: dict[str, Any],
) -> dict[str, Any]:
    """删除档案文件版本（Phase 97 §3.6：`direct` **真删** / `review` **待删**）。

    权限全部由 `archive_entry_service.material_delete_mode` **单一真源**判定：

    - **超管**（可跨院）/ **学院**（本院）→ `direct`：**立即真删**（含物理文件清理）；
    - **教研**（本院本室 + 档案已归档）→ `review`：`deleted_at` 标记待删 +
      `source_ref.pending_delete=true`，随下次「提交审核档案」整档送审，**审核通过才真删**
      （`purge_pending_versions`）、**退回则撤销待删标记**（`restore_pending_versions`）；
    - **教师** / 越权 → 403；非项目档案 → 400（「表格清单」只存在于项目档案）。

    **当前版本不可删** —— 先上传新版本，否则档案会失去「最新成果」。
    删除写审计（`operation_log`，Phase 82 §2「强制写审计」）并推档案变更信号。
    """
    archive = await _get_archive(session, archive_id, include_deleted=True)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法操作该档案版本", ErrorCode.DATA_SCOPE_DENIED)
    if str(getattr(archive, "archive_type", "") or "") != str(ArchiveType.PROJECT):
        raise bad_request("该档案不支持删除文件版本", ErrorCode.INVALID_PARAMETER)
    version = await archive_file_repository.get_version(session, version_id)
    if version is None or int(version.archive_id) != int(archive.id):
        raise not_found("版本不存在", ErrorCode.NOT_FOUND)

    from app.services import archive_entry_service

    mode = archive_entry_service.version_delete_mode(principal, archive)
    if mode == archive_entry_service.MATERIAL_DELETE_DENY:
        raise forbidden(
            "无权限删除该版本；超级管理员与本院学院可直接删除，教研需走审核删除",
            ErrorCode.PERMISSION_DENIED,
        )
    if archive.current_version_id is not None and int(archive.current_version_id) == int(
        version.id
    ):
        raise bad_request("当前版本不能删除，请先上传新版本", ErrorCode.INVALID_PARAMETER)

    if mode == archive_entry_service.MATERIAL_DELETE_REVIEW:
        return await archive_entry_service.mark_version_pending_delete(
            session, principal=principal, archive=archive, version=version, meta=meta
        )
    return await archive_entry_service.hard_delete_version(
        session, principal=principal, archive=archive, version=version, meta=meta
    )


async def create_version(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    file: file_service.AsyncByteReader,
    remark: str | None,
    meta: dict[str, Any],
) -> VersionCreated:
    """上传新版本：行锁分配版本号，旧对象永不覆盖，冲突返回 409。"""
    archive = await archive_repository.lock_archive(session, archive_id)
    if archive is None:
        raise not_found("档案不存在", ErrorCode.ARCHIVE_NOT_FOUND)
    ctx = await _context_for(session, principal, archive)
    if not can_edit(principal, ctx):
        raise forbidden("无权为该档案上传新版本", ErrorCode.DATA_SCOPE_DENIED)
    # Phase 68：维护档案的文件一律进「年度附件」，`archive_version` 只由系统生成的 PDF 产生。
    # 手工上传档案（`series_key` 为空）不受影响。
    if _is_maintenance_series(archive):
        raise bad_request(
            "维护档案的文件请走年度附件；`archive_version` 只由系统生成的 PDF 产生",
            ErrorCode.INVALID_PARAMETER,
        )

    category = await _validate_category(session, archive.category_id)
    config = await _config(session)
    allowed = file_service.resolve_allowed_extensions(
        global_extensions=config.get(CONFIG_KEYS["allowed_extensions"]),
        category_extensions=category.allowed_extensions,
    )
    max_size = int(config.get(CONFIG_KEYS["max_file_size"]) or 0) or None
    stored = await file_service.store_upload(
        file,
        allowed_extensions=allowed,
        max_size=max_size,
        max_filename_length=int(config.get(CONFIG_KEYS["max_filename_length"]) or 200),
    )
    hint = await _duplicate_hint(session, stored.sha256)

    try:
        now = dt.datetime.now(tz=dt.UTC)
        next_no = await archive_file_repository.max_version_no(session, archive_id) + 1
        file_record = await archive_file_repository.create_file(
            session,
            original_name=stored.original_name,
            storage_name=stored.storage_name,
            storage_path=stored.storage_path,
            storage_backend=stored.storage_backend,
            file_kind="original",
            source_file_id=None,
            file_type=stored.file_type,
            mime_type=stored.mime_type,
            file_size=stored.file_size,
            md5=stored.md5,
            sha256=stored.sha256,
            conversion_status=stored.conversion_status,
            conversion_error=None,
            metadata_json=None,
            uploader_id=principal.user_id,
            created_at=now,
        )
        version = await archive_file_repository.create_version(
            session,
            archive_id=archive.id,
            version_no=next_no,
            file_id=file_record.id,
            file_name=stored.original_name,
            file_size=stored.file_size,
            file_type=stored.file_type,
            md5=stored.md5,
            pdf_file_id=None,
            uploader_id=principal.user_id,
            remark=remark,
            created_at=now,
        )
        archive.current_version_id = version.id
        archive.updated_at = now
        try:
            await session.flush()
        except IntegrityError as exc:
            # 唯一键 (archive_id, version_no) 兜底并发写入
            raise conflict(
                "版本号冲突，请刷新后重试", ErrorCode.VERSION_CONFLICT
            ) from exc
        queued = False
        if stored.conversion_status == str(ConversionStatus.PENDING):
            queued = await conversion_service.enqueue_conversion(
                file_record.id, extension=f".{stored.file_type}"
            )
        recalculated = await _recalc_for_task_item(session, archive.task_item_id)
        await _audit(
            session,
            principal,
            OperationType.UPLOAD,
            target_id=archive.id,
            target_name=f"{archive.archive_no} {archive.name}",
            detail={
                "version_no": version.version_no,
                "file": stored.original_name,
                "file_size": stored.file_size,
                "sha256": stored.sha256,
                "duplicate_of": hint.archive_id if hint else None,
            },
            meta=meta,
        )
    except Exception:
        # 数据库失败不能留下未被记录的正式对象
        file_service.delete_object(stored.storage_path)
        raise

    await _emit_archives(session, archive, action="version_added")
    return VersionCreated(
        archive_id=archive.id,
        version_id=version.id,
        file_id=file_record.id,
        version_no=version.version_no,
        conversion_status=stored.conversion_status,
        conversion_queued=queued,
        task_recalculated=recalculated,
        duplicate_hint=hint,
    )


async def _assert_version_visible_to_member(
    session: AsyncSession, principal: Principal, archive: Any, version_id: int
) -> None:
    """Phase 100 §3：项目档案**协作人**只能看**自己材料**的版本（详情 / 下载 / 预览）。

    判定真源在 `preview_service`（`project_member_read_scope` 判身份 +
    `archive_revision.pdf_version_id` 反查材料归属人）—— 这里**惰性导入**复用，
    避免与 `preview_service` 形成模块级循环依赖。
    """
    from app.services import preview_service

    await preview_service._assert_member_can_see_version(
        session, principal, archive, version_id
    )


async def _get_version_for(session: AsyncSession, version_id: int) -> tuple[Any, Archive]:
    version = await archive_file_repository.get_version(session, version_id)
    if version is None:
        raise not_found("版本不存在", ErrorCode.VERSION_NOT_FOUND)
    archive = await _get_archive(session, version.archive_id, include_deleted=True)
    return version, archive


async def get_version(
    session: AsyncSession, *, principal: Principal, version_id: int
) -> VersionDetail:
    version, archive = await _get_version_for(session, version_id)
    ctx = await _context_for(session, principal, archive)
    if not can_view(principal, ctx):
        raise forbidden("超出数据范围，无法查看该版本", ErrorCode.DATA_SCOPE_DENIED)
    # Phase 100 §3：协作人不得查看**其他成员材料**的版本详情。
    await _assert_version_visible_to_member(session, principal, archive, int(version.id))
    files = await archive_file_repository.files_by_ids(session, [version.file_id])
    file_record = files.get(version.file_id)
    labels = await user_repository.user_labels(session, [version.uploader_id])
    return VersionDetail(
        id=version.id,
        archive_id=version.archive_id,
        version_no=version.version_no,
        file_name=version.file_name,
        file_size=version.file_size,
        file_type=version.file_type,
        md5=version.md5,
        uploader_id=version.uploader_id,
        uploader_name=labels.get(version.uploader_id, (None, None))[1],
        conversion_status=(
            file_record.conversion_status if file_record is not None else None
        ),
        pdf_file_id=version.pdf_file_id,
        is_current=version.id == archive.current_version_id,
        remark=version.remark,
        created_at=version.created_at,
        archive_no=archive.archive_no,
        archive_name=archive.name,
        sha256=file_record.sha256 if file_record is not None else None,
    )


async def download_version(
    session: AsyncSession, *, principal: Principal, version_id: int, meta: dict[str, Any]
) -> tuple[ArchiveFile, str]:
    """下载指定版本原文件：权限链与当前版本下载一致（可见 + `archive:download`）。"""
    version, archive = await _get_version_for(session, version_id)
    ctx = await _context_for(session, principal, archive)
    if not can_download(principal, ctx):
        raise forbidden("无权下载该版本", ErrorCode.DATA_SCOPE_DENIED)
    # Phase 100 §3：协作人不得下载**其他成员材料**的版本。
    await _assert_version_visible_to_member(session, principal, archive, int(version.id))
    files = await archive_file_repository.files_by_ids(session, [version.file_id])
    file_record = files.get(version.file_id)
    if file_record is None:
        raise not_found("文件记录不存在", ErrorCode.FILE_NOT_FOUND)
    if not file_service.object_exists(file_record.storage_path):
        raise not_found("文件对象不存在", ErrorCode.FILE_NOT_FOUND)
    await _audit(
        session,
        principal,
        OperationType.DOWNLOAD,
        target_id=archive.id,
        target_name=f"{archive.archive_no} {archive.name}",
        detail={"version_id": version.id, "version_no": version.version_no},
        meta=meta,
    )
    return file_record, version.file_name
