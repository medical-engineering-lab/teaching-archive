"""档案端点（13 个）。

静态路径 `/archives/archive-no/check`、`/archives/export` 必须先于 `/archives/{archive_id}`
注册，避免路径参数吞掉静态段。写请求经路由级依赖校验 Origin 与双提交 CSRF。

Phase 8 交付范围见 `docs/api.md` §2.7 说明：`preview-ticket`、`print`、`batch-download`
依赖 PDF 转换与票据链路，随 Phase 10/11 交付。
"""

from __future__ import annotations

import datetime as dt
from io import BytesIO
import json
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse
from pydantic import ValidationError

from app.api.deps import get_session, pagination_params
from app.core.auth import (
    Principal,
    enforce_write_security,
    get_current_principal,
    require_permissions,
)
from app.core.errors import ErrorCode, bad_request
from app.core.request import request_meta
from app.core.response import ApiResponse, PagedResponse, paginated, success
from app.schemas.archives import (
    AnnualTaskPreview,
    AnnualTaskPublishResult,
    ArchiveAmendRequest,
    ArchiveAssignRequest,
    ArchiveBatchAssignRequest,
    ArchiveBatchUnassignRequest,
    ArchiveBatchUnassignResult,
    ArchiveBatchAssignResult,
    ArchiveBatchDeleteRequest,
    ArchiveBatchDeleteResult,
    ArchiveBatchPurgeRequest,
    ArchiveBatchPurgeResult,
    ArchiveAmendSubmitResult,
    ArchiveCreated,
    ArchiveCreate,
    ArchiveDeleteResult,
    ArchiveDetail,
    ArchiveDiscardResult,
    ArchiveNoCheck,
    ArchiveRead,
    ArchiveReviewRequest,
    ArchiveReopenRequest,
    ArchiveRevokeRequest,
    ArchiveRevokeResult,
    ArchiveTimelineEntry,
    ArchiveUpdate,
    GrantRead,
    GrantsReplace,
    PurgeResult,
    ResponsibilityResult,
    ArchiveRemindRequest,
)
from app.schemas.forms import FormInstanceRead
from app.schemas.previews import BatchDownloadRequest, PreviewTicketRead, PrintTicketRead
from app.services import (
    annual_task_service,
    archive_entry_service,
    archive_service,
    file_service,
    form_service,
    maintenance_chain_service,
    notification_service,
    preview_service,
)

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(tags=["archives"], dependencies=[Depends(enforce_write_security)])

_view_checker = require_permissions("archive:view")
_create_checker = require_permissions("archive:create")
_update_checker = require_permissions("archive:update")
_form_open_checker = require_permissions(
    "archive:update", "maintenance:self:edit", require_all=False
)
_delete_checker = require_permissions("archive:delete")
_restore_checker = require_permissions("archive:restore")
_purge_checker = require_permissions("archive:purge")
_download_checker = require_permissions("archive:download")
_preview_checker = require_permissions("archive:preview")
_print_checker = require_permissions("archive:print")
_check_no_checker = require_permissions("archive:create", "archive:update", require_all=False)
_export_checker = require_permissions("archive:view", "statistics:export")
_grants_view_checker = require_permissions("archive:view", "archive:grant:manage")
_grants_manage_checker = require_permissions("archive:grant:manage")
_submit_checker = require_permissions("archive:update")
_review_checker = require_permissions("archive:review")
# Phase 37：归档档案修改申请（教研室管理员持有，学院/超管另按审核链审）
_amend_checker = require_permissions("archive:amend")
# 2026-11-17：「已归档 → 草稿」重新打开（超管 + 学院管理员）。终判在服务层
# `can_reopen_archive()`（还要看状态 / 是否「修改中」/ 默认数据范围）。
_reopen_checker = require_permissions("archive:reopen")
# Phase 233：「当期档案」催办 —— 与维护档案催办同一权限码（`task:manage`）
_remind_checker = require_permissions("task:manage")
# 2026-11-17：「认领院系级档案」—— 教研室主任（maintenance:configure）为主，
# 学院管理员（maintenance:override）也可代认领；终判在服务层 `can_claim_archive()`。
_claim_checker = require_permissions(
    "maintenance:configure", "maintenance:override", require_all=False
)
# Phase 78 §2.4：归档修改的**第二段**（提交审核）—— 维护档案的管理员（教研室
# `maintenance:configure` / 学院 `maintenance:override`）本就能改已归档维护档案，
# 提交动作自然也要放行；项目 / 手工档案仍以 `archive:amend` 为准（服务层再按
# `review_kind == ARCHIVE_AMEND_DRAFT` + 申请人本人做终判，不会越权）。
_amend_submit_checker = require_permissions(
    "archive:amend",
    "maintenance:configure",
    "maintenance:override",
    require_all=False,
)
# Phase 75 §2.2：整档「提交」（维护档案）—— 路由只验「有任一相关编辑权限」，
# 终判由服务层 `can_submit_maintenance()` 做（负责人本人 / 管理员）。
_maintenance_submit_checker = require_permissions(
    "maintenance:self:edit",
    "maintenance:configure",
    "maintenance:override",
    require_all=False,
)


@router.get("/archives", response_model=PagedResponse[ArchiveRead], summary="档案搜索")
async def search_archives(
    keyword: str | None = Query(None, max_length=255, description="名称或编号模糊匹配"),
    name: str | None = Query(None, max_length=255),
    archive_no: str | None = Query(None, max_length=100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    year: int | None = Query(None, ge=2000, le=2100, description="学年起始年"),
    responsible_user_id: int | None = Query(None, ge=1),
    uploader_id: int | None = Query(None, ge=1),
    file_type: str | None = Query(None, max_length=20),
    status: str | None = Query(None, max_length=20),
    assign_status: str | None = Query(
        None,
        pattern="^(assigned|unassigned)$",
        description="分配状态：unassigned=院系级公共池（待教研室认领）/ assigned=已归属教研室。"
        "与 status **正交**，两者可同时生效（2026-11-17）",
    ),
    task_item_id: int | None = Query(None, ge=1),
    source: str | None = Query(
        None,
        pattern=archive_service.SOURCE_FILTER_PATTERN,
        description="来源：manual=手工上传 / maintenance=维护生成 / project=项目生成",
    ),
    archive_type: str | None = Query(
        None,
        pattern="^(MAINTENANCE|PROJECT)$",
        description="档案类型：MAINTENANCE=维护档案 / PROJECT=项目档案（Phase 34）",
    ),
    scope_kind: str | None = Query(
        None,
        pattern="^(college|department)$",
        description="Phase 327：college=院系档案（department_id==college_id）/ department=教研室档案",
    ),
    check_level: str | None = Query(
        None,
        pattern="^(unrated|A|B|C|D)$",
        description=(
            "Phase 346：档案检查的评级筛选 —— unrated=只看未评，A/B/C/D=只看该等级"
        ),
    ),
    conversion_status: str | None = Query(
        None,
        max_length=20,
        description="当前版本转换状态：pending/processing/success/failed/not_required",
    ),
    created_from: dt.datetime | None = Query(None),
    created_to: dt.datetime | None = Query(None),
    include_deleted: bool = Query(False, description="仅学院及以上范围可查看已删除档案"),
    sort_by: str = Query("created_at", max_length=20),
    sort_order: str = Query("desc", pattern="^(asc|desc)$"),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    page, page_size = page_info
    items, total = await archive_service.search_archives(
        session,
        principal=principal,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
        include_deleted=include_deleted,
        **archive_service.build_search_filters(
            keyword=keyword,
            name=name,
            archive_no=archive_no,
            college_id=college_id,
            department_id=department_id,
            category_id=category_id,
            year=year,
            responsible_user_id=responsible_user_id,
            uploader_id=uploader_id,
            file_type=file_type,
            status=status,
            assign_status=assign_status,
            task_item_id=task_item_id,
            source=source,
            archive_type=archive_type,
            scope_kind=scope_kind,
            check_level=check_level,
            conversion_status=conversion_status,
            created_from=created_from,
            created_to=created_to,
        ),
    )
    return paginated([item.model_dump() for item in items], total, page, page_size)


@router.post(
    "/archives/{archive_id}/aggregate-departments",
    response_model=ApiResponse[dict[str, Any]],
    summary="汇总各教研室的同类档案（院系级档案）",
    description=(
        "Phase 273（2026-12-03 用户口径）：「将教研室填好的档案汇总至院系档案，减少工作量」。\n\n"
        "把本院**同栏目 + 同学年 + 其它教研室**的档案内容与文件，**追加**进这份院系级档案：\n"
        "重复表接在后面、单行表院系为空才填、文件按存储路径去重。\n"
        "已汇总过的源档案记在 `metadata_json.aggregated_archive_ids` —— 再点一次只汇总新增的，不会插两遍。"
    ),
)
async def aggregate_departments(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    from app.services import archive_aggregate_service

    archive = await archive_service.ensure_can_edit_archive(
        session, principal=principal, archive_id=archive_id
    )
    result = await archive_aggregate_service.aggregate_departments(
        session, principal=principal, archive=archive
    )
    await session.commit()
    return success(result)


@router.post(
    "/archives/{archive_id}/copy-previous-year",
    response_model=ApiResponse[dict[str, Any]],
    summary="复制上一年度档案（只补空材料）",
    description=(
        "Phase 266（2026-12-03 用户口径）：「把上一年档案复制为当期档案，避免重复工作」。\n\n"
        "按**整档**复制：把上一年度同栏目 + 同教研室档案的材料内容 / 文件，补进当前档案里\n"
        "**还空着**的材料（已有内容或已有附件的材料一律跳过，绝不覆盖）。\n"
        "上传类材料用上一年档案的最新版本文件补一条附件（引用同一份存储对象，不复制字节）。"
    ),
)
async def copy_previous_year(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    from app.services import archive_copy_service

    # 复用档案编辑的统一校验：能编辑才谈得上"复制进来"
    archive = await archive_service.ensure_can_edit_archive(
        session, principal=principal, archive_id=archive_id
    )
    result = await archive_copy_service.copy_previous_year(
        session, principal=principal, archive=archive, meta=request_meta(request.scope)
    )
    await session.commit()
    return success(result)


@router.get(
    "/archives/status-summary",
    response_model=ApiResponse[dict[str, Any]],
    summary="档案状态汇总（工作台指标卡）",
    description=(
        "Phase 246（2026-12-01 用户口径）：**工作台的档案数必须等于档案中心列表的「共 N 条」**。\n\n"
        "所以本接口不是另起一套统计 SQL，而是把 `/archives` 的筛选条件（`build_search_filters`）"
        "逐个状态各查一次 `total` —— 两者同源，不可能漂。\n\n"
        "`year` 不传 = 不限学年；前端若要与档案中心默认视图对齐，应传当前学年。"
    ),
)
async def archive_status_summary(
    year: int | None = Query(None, ge=2000, le=2100, description="学年起始年"),
    archive_type: str | None = Query(
        None,
        pattern="^(MAINTENANCE|PROJECT)$",
        description="档案类型：MAINTENANCE=维护档案 / PROJECT=项目档案",
    ),
    include_deleted: bool = Query(False, description="仅学院及以上范围可查看已删除档案"),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    async def count_of(status: str | None) -> int:
        _, total = await archive_service.search_archives(
            session,
            principal=principal,
            page=1,
            page_size=1,
            include_deleted=include_deleted,
            **archive_service.build_search_filters(
                keyword=None,
                name=None,
                archive_no=None,
                college_id=None,
                department_id=None,
                category_id=None,
                year=year,
                responsible_user_id=None,
                uploader_id=None,
                file_type=None,
                status=status,
                task_item_id=None,
                source=None,
                conversion_status=None,
                created_from=None,
                created_to=None,
                archive_type=archive_type,
            ),
        )
        return int(total)

    return success(
        {
            "year": year,
            "archive_type": archive_type,
            "total": await count_of(None),
            "draft": await count_of("draft"),
            "submitted": await count_of("submitted"),
            "archived": await count_of("archived"),
            # 「未归档」是派生口径（draft + submitted + rejected），与档案中心那个筛选项同一个值
            "unarchived": await count_of("unarchived"),
        }
    )


@router.post(
    "/archives",
    response_model=ApiResponse[ArchiveCreated],
    summary="新建档案（手动通道：要表格 / 不要表格）/ 上传首个版本",
    description="Phase 92 §G：手动建档 = **只登记**。**要表格**时必传 `form_id`"
    "（「文件与 `form_id` 都缺」→ 400「请选择表格」）；**Phase 96 §0-2** 起"
    "「不要表格」传 `archive_mode=ATTACHMENT_ONLY` 可建无表项目档案"
    "（两条无表特例之外，「文件与 `form_id` 都缺」仍 400；`allow_plain` 内部通道见服务层）。"
    "建档后**不跳**填报页 / 详情，填写走详情 →「材料清单」→「+ 新增材料」。"
    "`archive_type` 只接受 `PROJECT`（项目档案）；**传 `MAINTENANCE` 直接 400**"
    "——维护档案只由维护链生成。返回 `form_instance_id`。",
)
async def create_archive(
    request: Request,
    name: str = Form(..., min_length=1, max_length=255),
    # Phase 37：编号改为后端统一生成——不传即自动生成（前端只展示，不手填）
    archive_no: str | None = Form(None, max_length=100),
    # Phase 39/92 §A：手工建档可选档案类型；MAINTENANCE 由维护链生成，手动传 → 400
    archive_type: str | None = Form(None),
    category_id: int = Form(..., ge=1),
    college_id: int = Form(..., ge=1),
    department_id: int = Form(..., ge=1),
    year: int = Form(..., ge=2000, le=2100),
    responsible_user_id: int = Form(..., ge=1),
    task_item_id: int | None = Form(None, ge=1),
    description: str | None = Form(None, max_length=2000),
    remark: str | None = Form(None, max_length=2000),
    # 2026-10-02：文件改为可选（在线填表建档不需要文件）
    file: UploadFile | None = File(None),
    form_id: int | None = Form(None, ge=1),
    term: int | None = Form(None, ge=0, le=2),
    # Phase 96 §0-2：「不要表格」建档传 ATTACHMENT_ONLY（建无表项目档案；服务层据此
    # 放行「文件与 form_id 都缺」的第二条合法路径）。不传则沿用库默认。
    archive_mode: str | None = Form(None),
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    try:
        payload = ArchiveCreate(
            name=name,
            archive_no=archive_no,
            # Phase 92 §A：端点此前从不接收该字段（前端 radio 纯装饰）——现在真正透传
            archive_type=archive_type,
            category_id=category_id,
            college_id=college_id,
            department_id=department_id,
            year=year,
            responsible_user_id=responsible_user_id,
            task_item_id=task_item_id,
            description=description,
            version_remark=remark,
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        raise bad_request(str(first.get("msg")), ErrorCode.INVALID_PARAMETER) from exc

    data = await archive_service.create_archive(
        session,
        principal=principal,
        payload=payload,
        file=file,
        meta=request_meta(request.scope),
        form_id=form_id,
        term=term or 0,
        archive_mode=archive_mode,
        member_user_id=responsible_user_id if form_id is not None else None,
    )
    return success(data.model_dump())


# --- 静态路径：必须早于 /archives/{archive_id} ------------------------------- #
@router.get(
    "/archives/archive-no/check",
    response_model=ApiResponse[ArchiveNoCheck],
    summary="档案编号格式与唯一性即时校验",
)
async def check_archive_no(
    archive_no: str = Query(..., min_length=1, max_length=100),
    college_id: int | None = Query(None, ge=1),
    exclude_archive_id: int | None = Query(None, ge=1, description="编辑时排除自身"),
    session=Depends(get_session),
    principal: Principal = Depends(_check_no_checker),
) -> dict:
    data = await archive_service.check_archive_no(
        session,
        principal=principal,
        archive_no=archive_no,
        college_id=college_id,
        exclude_archive_id=exclude_archive_id,
    )
    return success(data.model_dump())


@router.post(
    "/archives/batch-download",
    summary="批量下载（同步小批量 ZIP）",
    description="逐条鉴权；越权或无文件条目跳过并在响应头 X-Batch-* 汇报。上限见 Q20。",
)
async def batch_download(
    payload: BatchDownloadRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_download_checker),
) -> Response:
    content, summary = await preview_service.build_batch_zip(
        session, principal=principal, archive_ids=payload.archive_ids
    )
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="archives.zip"',
            "X-Batch-Included": str(summary["included"]),
            "X-Batch-Skipped": str(summary["skipped"]),
        },
    )


@router.post(
    "/archives/batch-delete",
    response_model=ApiResponse[ArchiveBatchDeleteResult],
    summary="批量删除已归档档案（软删除，可恢复）",
    description="只允许全部选中项均为已归档档案；包含草稿/审核中/已撤销等任一项时整批拒绝。",
)
async def batch_delete_archives(
    payload: ArchiveBatchDeleteRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    data = await archive_service.batch_delete_archives(
        session,
        principal=principal,
        archive_ids=payload.archive_ids,
        reason=(payload.reason or '').strip() or None,
        meta=request_meta(request.scope),
    )
    return success(ArchiveBatchDeleteResult(**data).model_dump(), message="已删除选中档案")

@router.post(
    "/archives/batch-purge",
    response_model=ApiResponse[ArchiveBatchPurgeResult],
    summary="批量永久删除已删除档案",
    description="只允许全部选中项均为已软删除档案；永久删除后不可恢复。",
)
async def batch_purge_archives(
    payload: ArchiveBatchPurgeRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_purge_checker),
) -> dict:
    data = await archive_service.batch_purge_archives(
        session,
        principal=principal,
        archive_ids=payload.archive_ids,
        meta=request_meta(request.scope),
    )
    return success(ArchiveBatchPurgeResult(**data).model_dump(), message="已永久删除选中档案")

@router.get("/archives/export", summary="导出档案清单")
async def export_archives(
    keyword: str | None = Query(None, max_length=255),
    archive_no: str | None = Query(None, max_length=100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    year: int | None = Query(None, ge=2000, le=2100),
    responsible_user_id: int | None = Query(None, ge=1),
    uploader_id: int | None = Query(None, ge=1),
    file_type: str | None = Query(None, max_length=20),
    status: str | None = Query(None, max_length=20),
    assign_status: str | None = Query(None, pattern="^(assigned|unassigned)$"),
    source: str | None = Query(None, pattern=archive_service.SOURCE_FILTER_PATTERN),
    archive_type: str | None = Query(
        None, pattern="^(MAINTENANCE|PROJECT)$", description="档案类型：MAINTENANCE=维护档案 / PROJECT=项目档案"
    ),
    conversion_status: str | None = Query(None, max_length=20),
    session=Depends(get_session),
    principal: Principal = Depends(_export_checker),
) -> StreamingResponse:
    content = await archive_service.export_archives(
        session,
        principal=principal,
        **archive_service.build_search_filters(
            keyword=keyword,
            name=None,
            archive_no=archive_no,
            college_id=college_id,
            department_id=department_id,
            category_id=category_id,
            year=year,
            responsible_user_id=responsible_user_id,
            uploader_id=uploader_id,
            file_type=file_type,
            status=status,
            assign_status=assign_status,
            task_item_id=None,
            source=source,
            archive_type=archive_type,
            conversion_status=conversion_status,
            created_from=None,
            created_to=None,
        ),
    )
    return StreamingResponse(
        BytesIO(content),
        media_type=_XLSX,
        headers={"Content-Disposition": 'attachment; filename="archives.xlsx"'},
    )


@router.post(
    "/archives/discard-stale-drafts",
    summary="[deprecated] 清理手工草稿（业务已下线）",
    description="Phase 191：普通业务只能撤销；不再自动物理清理草稿。",
)
async def discard_stale_drafts(
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    """Phase 191：普通业务只能撤销；自动物理清理入口已下线。"""
    _ = (request, session, principal)
    raise bad_request("草稿只能撤销，不能自动删除", ErrorCode.INVALID_PARAMETER)


@router.get(
    "/archive-responsibilities",
    response_model=ApiResponse[ResponsibilityResult],
    summary="负责人责任视图",
)
async def archive_responsibilities(
    year: int | None = Query(None, ge=2000, le=2100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_service.responsibilities(
        session,
        principal=principal,
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
    )
    return success(data.model_dump())


# --- 动态路径 ---------------------------------------------------------------- #
# Phase 154 §2.3：`GET /archives/{id}/attachments` 与 `GET /archives/{id}/entry-attachments`
# **已下线** —— 附件概念从产品模型移除（材料只有「在线表格 / 单文件」两类）。
# `archive_form_attachment` 表保留，作为文件材料的单文件存储 + 历史快照来源。


# --- 学年档案任务（Phase 226）------------------------------------------------ #
# 静态段 `/archives/annual-task/...` 必须注册在 `/archives/{archive_id}` **之前**，
# 否则路径参数会把 `annual-task` 当 id 吞掉（与 `/archives/export` 同一坑）。
@router.post(
    "/archives/annual-task/purge-drafts",
    response_model=ApiResponse[dict[str, Any]],
    summary="删除学年任务铺出来的未填报草稿",
    description=(
        "Phase 302（2026-12-04 用户口径）：「增加一个删除学年档案任务」。\n\n"
        "只删本学年、由学年任务铺的（`description` 含「学年教学档案任务」）、状态 `draft`、"
        "且**没有任何填报痕迹**（无表单内容 / 无附件 / 材料未提交 / 无归档 PDF）的档案；\n"
        "软删，可恢复；已填 / 已提交 / 已归档的一律不动。"
    ),
)
async def purge_annual_task_drafts(
    year: int = Query(..., ge=2000, le=2100, description="学年起始年"),
    dry_run: bool = Query(False, description="只统计不删除（前端确认框先算一遍）"),
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    data = await annual_task_service.purge_draft_task_archives(
        session, principal=principal, year=year, dry_run=dry_run
    )
    await session.commit()
    return success(data)


@router.get(
    "/archives/backup/export",
    summary="档案备份（导出 ZIP：清单 + 附件原件）",
    description=(
        "Phase 279（2026-12-03 用户口径）：「院系管理员、教研室主任新增档案备份和还原」。\n\n"
        "导出**自己数据范围内**的档案（超管=全校 / 学院=本院 / 教研室=本室）：\n"
        "`manifest.json`（档案 + 材料 + 填报内容 + 附件清单）+ `files/…`（附件/PDF 原件）。"
    ),
    response_class=Response,
)
async def export_archive_backup(
    year: int | None = Query(None, ge=2000, le=2100, description="只导出该学年；不传 = 全部年份"),
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
):
    from app.services import archive_backup_service

    payload, filename = await archive_backup_service.export_backup(
        session, principal=principal, year=year
    )
    quoted = quote(filename)
    return Response(
        content=payload,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename=backup.zip; filename*=UTF-8''{quoted}",
            "X-Backup-Filename": quoted,
        },
    )


@router.post(
    "/archives/backup/restore",
    response_model=ApiResponse[dict[str, Any]],
    summary="档案还原（导入备份 ZIP；同编号跳过、只还原自己范围内）",
    description=(
        "Phase 279：把备份包导回来。按 `archive_no` 判重（已存在则跳过，不覆盖）；\n"
        "只还原到操作人自己的范围内；分类/表单按 code 重新解析；档案流程态统一还原为**草稿**。"
    ),
)
async def restore_archive_backup(
    file: UploadFile = File(..., description="备份 ZIP"),
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    from app.services import archive_backup_service

    payload = await file.read()
    if not payload:
        raise bad_request("上传的备份包是空的", ErrorCode.INVALID_PARAMETER)
    result = await archive_backup_service.restore_backup(
        session, principal=principal, payload=payload
    )
    await session.commit()
    return success(result)


@router.get(
    "/archives/annual-task/categories",
    response_model=ApiResponse[list[dict[str, Any]]],
    summary="学年任务可选栏目（末级栏目清单）",
    description=(
        "Phase 277：发布学年任务时给「逐教研室选栏目」用 —— 返回所有可挂档案的末级栏目"
        "（id / code / name / entry_mode）。"
    ),
)
async def list_annual_task_categories(
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    from app.services import annual_task_service

    leaves = await annual_task_service._leaf_categories(session)  # noqa: SLF001
    return success(
        [
            {
                "id": int(category.id),
                "code": getattr(category, "code", None),
                "name": getattr(category, "name", None),
                "entry_mode": getattr(category, "entry_mode", None),
            }
            for category in leaves
        ]
    )


def _parse_department_categories(raw: str | None) -> dict[int, list[int]] | None:
    """把查询串里的 JSON 解析成 `{department_id: [category_id,...]}`（坏数据当"没传"）。"""
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    parsed: dict[int, list[int]] = {}
    for key, value in data.items():
        try:
            parsed[int(key)] = [int(item) for item in (value or [])]
        except (TypeError, ValueError):
            continue
    return parsed or None


@router.get(
    "/archives/annual-task/preview",
    response_model=ApiResponse[AnnualTaskPreview],
    summary="学年档案任务发布前盘点",
    description=(
        "Phase 226（2026-11-19 用户口径）：**院系负责人**在项目管理里发布一学年档案任务。"
        "返回「逐目标：共 N 项 / 已有 M 项 / 本次会新建 N-M 项」。"
        "`department_ids` 可重复传（本院各教研室）；`include_college=true` 额外给院系本身铺一套。"
        "教研室主任调用时不传参数即本室；传别室一律 403。"
    ),
)
async def preview_annual_task(
    year: int = Query(..., ge=2000, le=2100, description="学年起始年"),
    department_ids: list[int] = Query(default=[], description="下发目标教研室（可多值）"),
    include_college: bool = Query(False, description="是否同时为院系本身铺一套"),
    department_categories: str | None = Query(
        default=None,
        description=(
            "Phase 277：逐教研室指定栏目范围，JSON 字符串（如 {\"2\":[15,18]}）；"
            "缺省 = 全部末级栏目。GET 不带 body，所以这里走查询串。"
        ),
    ),
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await annual_task_service.preview(
        session,
        principal=principal,
        year=year,
        department_ids=department_ids,
        include_college=include_college,
        department_categories=_parse_department_categories(department_categories),
    )
    return success(data.model_dump())


@router.post(
    "/archives/annual-task/publish",
    response_model=ApiResponse[AnnualTaskPublishResult],
    summary="发布本学年档案任务（幂等）",
    description=(
        "Phase 226：把「本学年 × 目标组织 × 每个可挂档案的末级栏目」铺成一批**草稿**项目档案。"
        "教研室那套的负责人默认 = 该室主任，院系那套 = 发布人；"
        "重复发布只补缺口：同 (学年, 组织, 栏目) 已有档案一律跳过，不覆盖已分配负责人。"
    ),
)
async def publish_annual_task(
    request: Request,
    year: int = Query(..., ge=2000, le=2100, description="学年起始年"),
    department_ids: list[int] = Query(default=[], description="下发目标教研室（可多值）"),
    include_college: bool = Query(False, description="是否同时为院系本身铺一套"),
    department_categories: dict[int, list[int]] | None = Body(
        default=None,
        # ⚠️ 必须 `embed=True`：只有一个 Body 参数时 FastAPI 默认把**整个请求体**当它，
        # 而前端发的是 `{"department_categories": {...}}` —— 不加 embed 会把 key 当部门 id，
        # 直接 422「Input should be a valid integer」（2026-12-04 用户遇到的"提交的参数有误"）。
        embed=True,
        description="Phase 277：逐教研室指定栏目范围（缺省 = 全部末级栏目）；键是 department_id",
    ),
    deadline: dt.date | None = Query(default=None, description="截止日期（写到材料上，可空）"),
    note: str | None = Query(default=None, description="档案说明（缺省按学年任务文案）"),
    reassign_existing: bool = Query(
        False,
        description="Phase 312：档案已存在时，把负责人改派给本次选中的对象（只动草稿）",
    ),
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await annual_task_service.publish(
        session,
        principal=principal,
        year=year,
        department_ids=department_ids,
        include_college=include_college,
        department_categories=department_categories,
        deadline=deadline,
        note=note,
        reassign_existing=reassign_existing,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/batch-assign",
    response_model=ApiResponse[ArchiveBatchAssignResult],
    summary="批量分配档案负责人（勾选多条 → 一次分给同一位老师）",
    description=(
        "Phase 227（2026-11-19 用户口径）：一学年 81 项逐条分配太慢，允许在档案中心"
        "勾选多条后一次性分给同一个人。语义为**逐条尽力而为**：每条独立 SAVEPOINT，"
        "某条撞闸门（审核中 / 已作废 / 未认领 / 非本室成员）只跳过这一条，其余照常完成；"
        "失败原因逐条回传，界面据此提示。`skipped` = 本来就是这个人（幂等，不算失败）。"
    ),
)
async def batch_assign_archives(
    payload: ArchiveBatchAssignRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await archive_service.batch_reassign_responsible(
        session,
        principal=principal,
        archive_ids=payload.archive_ids,
        responsible_user_id=payload.responsible_user_id,
        meta=request_meta(request.scope),
    )
    return success(ArchiveBatchAssignResult(**data).model_dump())


@router.post(
    "/archives/batch-unassign",
    response_model=ApiResponse[ArchiveBatchUnassignResult],
    summary="批量取消分配（退回未分配池）",
    description=(
        "Phase 268（2026-12-03 用户口径）：院系管理员 / 教研室主任勾选多条 → 一次性退回未分配池。\n\n"
        "与批量分配同构：**逐条尽力而为**（每条一个 SAVEPOINT），返回 `unassigned / skipped / failed`；\n"
        "`failed` 带原因（审核中、已作废、已有填报内容、无权…），界面逐条回显。"
    ),
)
async def batch_unassign_archives(
    payload: ArchiveBatchUnassignRequest,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    from app.services import archive_unassign_service

    data = await archive_unassign_service.batch_unassign(
        session, principal=principal, archive_ids=payload.archive_ids
    )
    await session.commit()
    return success(
        {
            "total": len(payload.archive_ids),
            "unassigned": data["unassigned"],
            "skipped": data["skipped"],
            "failed": data["failed"],
        }
    )


@router.post(
    "/archives/remind",
    response_model=ApiResponse[dict],
    summary="催办当期档案（按负责人合并，按天去重）",
    description=(
        "Phase 233（2026-11-20 用户口径）：项目中心「当期档案」里有逐条 / 按教研室催办。"
        "输入是**档案 id**（列表手上只有它），服务端按 `responsible_user_id` 合并成"
        "「你有 N 项还没交」一人一条；未分配（没有负责人）、审核中、已归档自动跳过。"
        "可见性与档案列表同源，任一条越权 → 整体 404。"
    ),
)
async def remind_archives(
    payload: ArchiveRemindRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_remind_checker),
) -> dict:
    data = await notification_service.remind_archives(
        session,
        principal=principal,
        archive_ids=payload.archive_ids,
        note=payload.note,
    )
    return success(data)


@router.get("/archives/{archive_id}", response_model=ApiResponse[ArchiveDetail], summary="档案详情")
async def get_archive(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_service.get_archive(session, principal=principal, archive_id=archive_id)
    return success(data.model_dump())


# Phase 31：撤「归档确认」端点 POST /archives/{archive_id}/archive。
# 审核通过即归档完成（review_archive approve → archived），中间不存在「待归档」状态，
# 也不再需要 archive:archive 权限。见 docs/archive-status-rework.md。


@router.put("/archives/{archive_id}", response_model=ApiResponse[ArchiveDetail], summary="编辑档案")
async def update_archive(
    archive_id: int,
    payload: ArchiveUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await archive_service.update_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/assign",
    response_model=ApiResponse[ArchiveDetail],
    summary="分配档案负责人（逐项分配）",
    description=(
        "Phase 226（2026-11-19 用户口径）：教研室主任在**档案中心列表里逐项**把档案"
        "分给本室老师。只改负责人（连带同步 `OWNER` 成员行），**不动**档案内容与审核语义；"
        "已作废 / 已删除 / 审核中的档案拒绝分配，院系未分配池须先认领。"
        "闸门与 `can_edit_metadata` 同源：超管，或 `archive:update` 且落默认组织范围。"
    ),
)
async def assign_archive(
    archive_id: int,
    payload: ArchiveAssignRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_update_checker),
) -> dict:
    data = await archive_service.reassign_responsible(
        session,
        principal=principal,
        archive_id=archive_id,
        responsible_user_id=payload.responsible_user_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/submit",
    response_model=ApiResponse[ArchiveDetail],
    summary="提交档案进入审核",
    description="草稿 → 已提交；提交 ≠ 归档，通过审核才归档。Phase 23 阶段三。",
)
async def submit_archive(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_submit_checker),
) -> dict:
    data = await archive_service.submit_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/submit-maintenance",
    response_model=ApiResponse[ArchiveDetail],
    summary="整档提交（维护档案）",
    description=(
        "Phase 75 §2.2：**整档**提交（不是单条材料）。逐条材料生成 `submit` 版本 + 归档 PDF，"
        "档案 → `archived`。**幂等**：已归档返回当前详情，不重复生成。前置（三布尔）："
        "有表格材料 → 每份都要有内容版本；仅附件型 → 要有附件；空档案拒绝。"
    ),
)
async def submit_maintenance_archive(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_maintenance_submit_checker),
) -> dict:
    data = await archive_entry_service.submit_maintenance_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/review",
    response_model=ApiResponse[ArchiveDetail],
    summary="审核档案（通过/退回）",
    description="仅已提交可审核；approve → 归档，reject → 退回草稿（须填原因）。Phase 23 阶段三。",
)
async def review_archive(
    archive_id: int,
    payload: ArchiveReviewRequest,
    request: Request,
    session=Depends(get_session),
    # 2026-10-01：审核权由「审核授权」决定（与职务/权限码无关），
    # 路由只校验登录，能否审由 archive_service.review_archive 的审核链判定。
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await archive_service.review_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        action=payload.action,
        reject_reason=payload.reject_reason,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/amend-request",
    response_model=ApiResponse[ArchiveDetail],
    summary="归档档案修改申请（教研室管理员发起，学院审核）",
    description="Phase 37：只有已归档档案可申请；申请进入审核（走既有审核授权），"
    "审核通过生成新版本（原版本保留），退回则回到申请人。",
)
async def request_archive_amend(
    archive_id: int,
    request: Request,
    reason: str = Form(..., min_length=1, max_length=2000),
    version_note: str | None = Form(None, max_length=2000),
    file: UploadFile | None = File(None),
    session=Depends(get_session),
    principal: Principal = Depends(_amend_checker),
) -> dict:
    try:
        payload = ArchiveAmendRequest(reason=reason, version_note=version_note)
    except ValidationError as exc:
        first = exc.errors()[0]
        raise bad_request(str(first.get("msg")), ErrorCode.INVALID_PARAMETER) from exc
    data = await archive_service.request_amend(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        file=file,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/amend-submit",
    response_model=ApiResponse[ArchiveAmendSubmitResult],
    summary="提交归档修改（Phase 45 第二段；Phase 83 起支持「无审核人免审直通」）",
    description=(
        "把处于「修改中」的档案提交：**有审核人** → 送学院审核（`approved=false`）；"
        "**无审核人** → 免审直通、改动立即生效并生成归档产物（`approved=true`）。"
        "仅**进「修改中」的申请人本人**可提交（判据 `archive_service.can_submit_amend`，"
        "与前端能力位同源）。"
    ),
)
async def submit_archive_amend(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_amend_submit_checker),
) -> dict:
    data = await archive_service.submit_amend(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/discard-amend",
    response_model=ApiResponse[ArchiveDetail],
    summary="废弃「归档后修改」（恢复修改前内容 + 清除修改中状态）",
    description=(
        "Phase 102 §4.2/§5：两段式的**第一段撤销** —— 把处于「修改中」"
        "（`review_kind=ARCHIVE_AMEND_DRAFT`）的档案恢复到修改前：本轮待删材料 / 文件版本"
        "按 `prev_status` 还原，`review_kind` / `review_submitter_id` / `prev_status` 清空，"
        "仍为 `archived`。仅**进「修改中」的申请人本人**可废弃（判据 "
        "`archive_service.can_discard_amend`，与详情能力位同源）。"
    ),
)
async def discard_archive_amend(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_amend_submit_checker),
) -> dict:
    data = await archive_service.discard_amend_draft(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.get(
    "/archives/{archive_id}/timeline",
    response_model=ApiResponse[list[ArchiveTimelineEntry]],
    summary="档案流转时间轴",
    description="读审计日志（创建/提交/审核/编辑/…），按时间由旧到新；可见性同档案 `archive:view`。Phase 23 阶段三 3.3。",
)
async def archive_timeline(
    archive_id: int,
    limit: int = Query(50, ge=1, le=200),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_service.timeline(
        session, principal=principal, archive_id=archive_id, limit=limit
    )
    return success([item.model_dump() for item in data])


@router.post(
    "/archives/{archive_id}/revoke",
    response_model=ApiResponse[ArchiveRevokeResult],
    summary="撤销档案（唯一业务退出动作）",
)
async def revoke_archive(
    archive_id: int,
    payload: ArchiveRevokeRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await maintenance_chain_service.revoke_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        reason=payload.reason,
        meta=request_meta(request.scope),
    )
    return success(ArchiveRevokeResult(**data).model_dump(), message="档案已撤销")


@router.post(
    "/archives/{archive_id}/reopen",
    response_model=ApiResponse[ArchiveDetail],
    summary="重新打开已归档档案（退回草稿以便直接编辑）",
    description=(
        "2026-11-17：把**已归档**档案退回 `draft`，便于整份重填。与「申请修改」不同，"
        "本动作**不产生新版本、不走审核**，改完需重新提交 → 审核 → 归档。"
        "仅**超管**与**持 `archive:reopen` 的学院管理员**（本院）可操作；"
        "已删除、已作废、处于「修改中」、维护已结束的档案一律拒绝。"
        "动作写入操作日志（`detail.action=reopen`），归档产物与版本链保留。"
    ),
)
async def reopen_archive(
    archive_id: int,
    request: Request,
    payload: ArchiveReopenRequest | None = None,
    session=Depends(get_session),
    principal: Principal = Depends(_reopen_checker),
) -> dict:
    data = await archive_service.reopen_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        reason=(payload.reason if payload else None),
        meta=request_meta(request.scope),
    )
    return success(data.model_dump(), message="档案已退回草稿，可继续编辑")


@router.post(
    "/archives/{archive_id}/claim",
    response_model=ApiResponse[ArchiveDetail],
    summary="认领院系级档案到本室",
    description=(
        "2026-11-17：档案按组织分级保存 —— 院系保存院系的档案（`assign_status=unassigned`，"
        "列表显示「未分配」），教研室保存本室的档案，彼此独立。"
        "教研室主任可把本院公共池里的档案**认领到本室**：归属改为本室、状态转 `assigned`，"
        "此后只有本室可见可写。别院的公共池不可认领；已分配的档案无需认领。"
    ),
)
async def claim_archive(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_claim_checker),
) -> dict:
    data = await archive_service.claim_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump(), message="已认领到本教研室")


@router.delete(
    "/archives/{archive_id}",
    response_model=ApiResponse[ArchiveDeleteResult],
    summary="删除已归档档案（软删除，可在“含已删除”中恢复）",
)
async def delete_archive(
    archive_id: int,
    request: Request,
    reason: str | None = Query(None, max_length=500, description="删除原因（写入审计）"),
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    """仅已归档档案可删除；草稿/已退回等业务中档案只能在对应配置页撤销。"""
    data = await archive_service.delete_or_request(
        session,
        principal=principal,
        archive_id=archive_id,
        reason=(reason or '').strip() or None,
        meta=request_meta(request.scope),
    )
    return success(
        ArchiveDeleteResult(**data).model_dump(),
        message="档案已删除" if data["deleted"] else "删除申请已提交",
    )

@router.post(
    "/archives/{archive_id}/restore",
    response_model=ApiResponse[ArchiveDetail],
    summary="恢复软删除档案",
)
async def restore_archive(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_restore_checker),
) -> dict:
    data = await archive_service.restore_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete(
    "/archives/{archive_id}/purge",
    response_model=ApiResponse[PurgeResult],
    summary="永久删除已删除档案",
    description="学院管理员限本院、超管全局；按「版本引用 → PDF → 原文件 → 数据库记录 → 审计日志」顺序清理。",
)
async def purge_archive(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_purge_checker),
) -> dict:
    data = await archive_service.purge_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/discard-draft",
    response_model=ApiResponse[ArchiveDiscardResult],
    summary="丢弃从未提交的手工建档草稿",
    description="仅手工上传建档、当前仍为草稿且从未提交的档案可丢弃；普通/派发档案仍走管理员配置撤销。",
)
async def discard_draft_archive(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await archive_service.discard_draft_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.get(
    "/archives/{archive_id}/form-instance",
    response_model=ApiResponse[FormInstanceRead],
    summary="按档案打开原表实例",
)
async def get_archive_form_instance(
    archive_id: int,
    form_instance_id: int | None = Query(
        None, ge=1, description="指定要编辑的表格实例（多张表时用）；不传取第一张"
    ),
    session=Depends(get_session),
    principal: Principal = Depends(_form_open_checker),
) -> dict:
    data = await form_service.open_archive_instance(
        session,
        principal=principal,
        archive_id=archive_id,
        form_instance_id=form_instance_id,
    )
    return success(data.model_dump())



@router.get(
    "/archives/{archive_id}/review-form-instances",
    response_model=ApiResponse[list[FormInstanceRead]],
    summary="审核员查看档案下在线表格（Phase 90：默认只列本次修改动过的表）",
)
async def list_archive_review_form_instances(
    archive_id: int,
    only_changed: bool = Query(
        True,
        description=(
            "Phase 90 §2.5.1：只返回**本次归档后修改动过**的表"
            "（`archive_form_data.updated_at > 本次修改起始时间`）。"
            "传 `false` 退回全量（排查 / 兼容用）"
        ),
    ),
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await form_service.list_archive_review_instances(
        session, principal=principal, archive_id=archive_id, only_changed=only_changed
    )
    return success([item.model_dump() for item in data])


@router.get(
    "/archives/{archive_id}/review-materials",
    response_model=ApiResponse[list],
    summary="审核弹窗材料清单（Phase 154：在线表格 / 文件两类 + 变更类型）",
    description=(
        "审核弹窗**唯一**的材料数据源：一条材料一行，`material_type` 只有 `FORM` / `FILE` 两类。"
        "`change_type` = `ADDED` / `MODIFIED` / `DELETED` / `UNCHANGED`；"
        "「归档后修改」只返回发生变化或被删除的材料，归档提交返回全部，删除申请返回空列表。"
    ),
)
async def list_archive_review_materials(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await archive_entry_service.list_review_materials(
        session, principal=principal, archive_id=archive_id
    )
    return success(data)


@router.get(
    "/archives/{archive_id}/review-form-instance",
    response_model=ApiResponse[FormInstanceRead],
    summary="审核员查看档案修改后的表格",
)
async def get_archive_review_form_instance(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await form_service.get_archive_review_instance(
        session, principal=principal, archive_id=archive_id
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/review-preview-ticket",
    response_model=ApiResponse[PreviewTicketRead],
    summary="审核员查看档案原件",
)
async def archive_review_preview_ticket(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    await archive_service.ensure_can_review_archive(
        session, principal=principal, archive_id=archive_id
    )
    # 2026-10-05（需求）：审核弹窗「原件（归档版本）」要预览**最新那一版** PDF，
    # 不能因为 archive.current_version_id 还指向旧版就显示旧内容。
    from sqlalchemy import select as _select
    from app.models.archive import ArchiveVersion as _ArchiveVersion

    latest_version_id = await session.scalar(
        _select(_ArchiveVersion.id)
        .where(_ArchiveVersion.archive_id == archive_id)
        .order_by(_ArchiveVersion.version_no.desc())
        .limit(1)
    )
    data = await preview_service.issue_preview_ticket(
        session,
        principal=principal,
        archive_id=archive_id,
        version_id=int(latest_version_id) if latest_version_id else None,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.get("/archives/{archive_id}/download", summary="下载当前版本")
async def download_archive(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_download_checker),
) -> Response:
    file_record, file_name = await archive_service.download_target(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return file_service.build_download_response(
        storage_path=file_record.storage_path,
        file_name=file_name,
        media_type=file_record.mime_type,
    )


@router.get(
    "/archives/{archive_id}/bundle-download",
    summary="整档 ZIP 下载（当前版本 + 当前附件；填报中 / 已退回禁止）",
)
async def bundle_download_archive(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_download_checker),
) -> Response:
    """Phase 100 §5：把整档打包成一个 ZIP（负责人第一组、协作人按姓名排序）。

    第 1 关与 `GET /archives/{id}/download`、`POST /archives/batch-download`
    **同源** —— `draft` 一律 403（填报中不导出整档；Phase 200 起不再有 `rejected`）。
    """
    from urllib.parse import quote

    content, bundle_name = await preview_service.build_archive_bundle_zip(
        session, principal=principal, archive_id=archive_id
    )
    return Response(
        content=content,
        media_type="application/zip",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(bundle_name)}",
            "X-Bundle-Name": quote(bundle_name),
        },
    )


@router.post(
    "/archives/{archive_id}/preview-ticket",
    response_model=ApiResponse[PreviewTicketRead],
    summary="签发当前版本预览票据",
    description="Office 原文件未完成转换时不签发票据，仅返回 conversion_status=pending。",
)
async def archive_preview_ticket(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_preview_checker),
) -> dict:
    data = await preview_service.issue_preview_ticket(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.post(
    "/archives/{archive_id}/print",
    response_model=ApiResponse[PrintTicketRead],
    summary="打印审计并签发打印票据",
    description="统一走 PDF；Office 原文件没有 PDF 时返回 400。",
)
async def archive_print(
    archive_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_print_checker),
) -> dict:
    data = await preview_service.issue_print_ticket(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.get(
    "/archives/{archive_id}/grants",
    response_model=ApiResponse[list[GrantRead]],
    summary="查看档案授权",
)
async def list_grants(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_grants_view_checker),
) -> dict:
    data = await archive_service.list_grants(session, principal=principal, archive_id=archive_id)
    return success([item.model_dump() for item in data])


@router.put(
    "/archives/{archive_id}/grants",
    response_model=ApiResponse[list[GrantRead]],
    summary="替换档案授权集合",
)
async def replace_grants(
    archive_id: int,
    payload: GrantsReplace,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_grants_manage_checker),
) -> dict:
    data = await archive_service.replace_grants(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success([item.model_dump() for item in data])
