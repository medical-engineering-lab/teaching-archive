"""维护档案「年度记录 + 内容版本」端点（Phase 64，14 个）。

设计见 docs/api.md §2.20、docs/phase64-maintenance-archive-rework.md。

铁律：

- `PUT /archive-entries/{entry_id}` 是**直接保存**（新增一条 `archive_revision`），
  不是「提交审核」——维护档案已彻底移除审核流程；
- 新增年度记录**不会**创建新 archive（挂到既有逻辑档案）；
- `POST /archives/{archive_id}/entries/ensure` 是**唯一**的自动补建入口（幂等；
  **不在 `GET` 里偷偷写库**），路由要求 `maintenance:self:edit` / `configure` / `override`
  （Phase 65 §6），创建权由服务层按「负责人 / 上传人 / 管理范围」判，
  **非本人只读返回、不报错**；
- `restore` 是回退（**新增** revision），不删除历史版本；
- `cancel` 是**只改状态**（`→ cancelled`）：不新增 revision、不删内容 / 版本；
- **Phase 154**：附件挂载接口（上传 / 清单 / 打包下载 / 软删除）**已下线**；
  文件材料只保留一个正文文件，走 `GET /archive-entries/{id}/material-file`。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from app.api.deps import get_session
from app.core.auth import Principal, enforce_write_security, require_permissions
from app.core.errors import ErrorCode, bad_request, not_found
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.core.storage_drivers import get_storage_driver
from app.schemas.archive_entries import (
    ArchiveEntryCancel,
    ArchiveEntryCreate,
    ArchiveEntryEnsure,
    ArchiveEntryFinalize,
    ArchiveEntryReopen,
    ArchiveEntrySave,
    ArchiveEntrySubmit,
    ArchiveEntryUpdateTitle,
)
from app.services import archive_entry_service

router = APIRouter(tags=["archive-entries"], dependencies=[Depends(enforce_write_security)])

# 读：档案可见即可读（服务层再按数据范围判定）
_view_checker = require_permissions("archive:view")
# 新增材料 / 直接保存 / 提交 / 回退 / 附件增删 / **ensure**：编辑能力
# （路由只验「有任一编辑权限」，最终由服务层按「负责人 + 数据范围 + 状态 + 截止」判定）
# Phase 74 §3.2：新增材料此前挂 `_entry_add_checker`（仅 configure/override）→
# 负责人本人在**路由层**就被 403，服务层 `can_add_entry()` 根本没机会判；现改挂本 checker。
_entry_write_checker = require_permissions(
    "maintenance:self:edit",
    "maintenance:configure",
    "maintenance:override",
    require_all=False,
)
# 重新开放：仅管理员（maintenance:configure / override）
_entry_reopen_checker = require_permissions(
    "maintenance:configure", "maintenance:override", require_all=False
)


# --- 逻辑档案下的年度记录 ------------------------------------------------------ #
@router.get(
    "/archives/{archive_id}/entries",
    response_model=ApiResponse[list],
    summary="年度记录列表",
    description="一个逻辑档案（archive）下的全部年度记录，含状态 / 版本数 / 当前版本号。",
)
async def list_archive_entries(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_entry_service.list_archive_entries(
        session, principal=principal, archive_id=archive_id
    )
    return success(data)


@router.post(
    "/archives/{archive_id}/entries",
    response_model=ApiResponse[dict],
    summary="新增一份材料（Phase 72）",
    description=(
        "挂到**既有**逻辑档案（不新建 archive）；每次调用**新建**一份材料"
        "（不再按 year/term/form 幂等取旧）；有表时新开一份独立实例（seq=max+1）。"
        "`year`/`term` 已退出业务，留空取档案学年。"
    ),
)
async def add_archive_entry(
    archive_id: int,
    payload: ArchiveEntryCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.add_archive_entry(
        session,
        principal=principal,
        archive_id=archive_id,
        year=payload.year,
        term=payload.term,
        form_id=payload.form_id,
        user_id=payload.user_id,
        deadline=payload.deadline,
        title=payload.title,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.post(
    "/archives/{archive_id}/entries/upload",
    response_model=ApiResponse[dict],
    summary="上传文件即建材料（Phase 88）",
    description=(
        "**仅附件档案**的「上传文件」入口：新建一条 `form_id IS NULL` 的材料，"
        "并把 multipart 的 `file` 挂到该材料上，返回 `entry_id` / `attachment_id`。"
        "**每次调用 = 一条独立材料**（材料条数随上传次数增长是预期，不要合并到同一条）；"
        "同一请求内只建一条。**Phase 154 起这是创建文件材料的唯一入口** —— "
        "有表材料的附件上传接口已下线（一份文件材料 = 一个文件）。"
        "`owner_user_id`（可选，Phase 88 §2.6）：管理员**代该负责人上传** —— 材料归属该负责人，"
        "附件上传人仍记实际调用者；非管理员传该参数 → 403。"
    ),
)
async def upload_archive_entry(
    archive_id: int,
    request: Request,
    title: str | None = Query(None, max_length=200, description="材料名；留空取文件名"),
    owner_user_id: int | None = Query(
        None, description="代传：材料归属的负责人用户 id（仅管理员可传，Phase 88 §2.6）"
    ),
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    form_data = await request.form()
    upload = form_data.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise bad_request("缺少文件（multipart 字段名 file）", ErrorCode.INVALID_PARAMETER)
    data = await upload.read()
    data_result = await archive_entry_service.upload_archive_entry_with_file(
        session,
        principal=principal,
        archive_id=int(archive_id),
        file_name=getattr(upload, "filename", "") or "attachment",
        data=data,
        title=title,
        owner_user_id=owner_user_id,
        meta=request_meta(request.scope),
    )
    return success(data_result)


@router.post(
    "/archive-entries/{entry_id}/file",
    response_model=ApiResponse[dict],
    summary="替换文件材料的正文文件（Phase 154）",
    description=(
        "**仅文件材料**（`form_id IS NULL`）：原地换掉该材料的唯一正文文件 —— "
        "**不新建材料、不改 `entry_id`**，材料名默认不动（传 `title` 才改）。"
        "旧文件软删（不物理删、不回写历史附件快照），新文件落一条 `attachment` 版本。"
        "在线表格材料调用 → 400。审核中 / 已归档 / 已作废各自按状态闸拒绝。"
    ),
)
async def replace_material_file(
    entry_id: int,
    request: Request,
    title: str | None = Query(None, max_length=200, description="材料名（可选，留空不改）"),
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    form_data = await request.form()
    upload = form_data.get("file")
    if upload is None or not hasattr(upload, "read"):
        raise bad_request("缺少文件（multipart 字段名 file）", ErrorCode.INVALID_PARAMETER)
    data = await upload.read()
    result = await archive_entry_service.replace_material_file(
        session,
        principal=principal,
        entry_id=int(entry_id),
        file_name=getattr(upload, "filename", "") or "material",
        data=data,
        title=title,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/archives/{archive_id}/entries/ensure",
    response_model=ApiResponse[dict],
    summary="幂等补建年度记录",
    description="打开维护档案详情时调用：取或建当前年度记录，并补 `form_instance` 与初始 revision。"
    "**幂等**（重复调用不产生重复数据），无创建权限时只读返回已有年度记录、**不报错**；项目档案 → 400。",
)
async def ensure_archive_entry(
    archive_id: int,
    request: Request,
    payload: ArchiveEntryEnsure | None = None,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.ensure_archive_entry_for_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        year=payload.year if payload else None,
        term=payload.term if payload else None,
        meta=request_meta(request.scope),
    )
    return success(data)


# --- 单条年度记录 ------------------------------------------------------------- #
@router.get(
    "/archive-entries/{entry_id}",
    response_model=ApiResponse[dict],
    summary="年度记录详情",
    description="含当前版本信息、所属逻辑档案与 PDF 版本号。",
)
async def get_archive_entry(
    entry_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_entry_service.get_entry_detail(
        session, principal=principal, entry_id=entry_id
    )
    return success(data)


@router.patch(
    "/archive-entries/{entry_id}",
    response_model=ApiResponse[dict],
    summary="修改信息（Phase 73）",
    description=(
        "只改材料名等元数据：**不生成 revision、不出 PDF**、不改 `entry_no`。"
        "权限走 Phase 73 §5.2 状态矩阵——未归档负责人可改；已归档仅「修改中」申请人 / 超管。"
    ),
)
async def update_archive_entry_info(
    entry_id: int,
    payload: ArchiveEntryUpdateTitle,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.update_maintenance_material_info(
        session,
        principal=principal,
        entry_id=entry_id,
        title=payload.title,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.delete(
    "/archive-entries/{entry_id}",
    response_model=ApiResponse[dict],
    summary="删除材料（Phase 95 §3：超管真删 / 教研作废留档）",
    description=(
        "**分级**（Phase 95 §3）：超管 → 真删（不可恢复，连内容版本 archive_revision /"
        " 附件 / 归档 PDF archive_version · archive_file / 在线表格实例与物理文件一起删）；"
        "教研（本组织范围）→ 仅在档案「修改中」放行，**只作废留档**（status='cancelled'），"
        "审核通过才真删、退回保持作废；学院 / 教师 → 拒绝。"
        "**一个档案至少留 1 条未作废材料**（Phase 95 §4）：未作废计数 ≤1 时拒绝（400）。"
        "前端必须二次确认。"
    ),
)
async def delete_archive_entry(
    entry_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.delete_maintenance_material(
        session,
        principal=principal,
        entry_id=entry_id,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.put(
    "/archive-entries/{entry_id}",
    response_model=ApiResponse[dict],
    summary="直接保存材料（生成新版本，不出 PDF）",
    description=(
        "**不进审核、不出 PDF**（Phase 72：保存 ≠ 提交）：写内容 + 新增一条 `save` revision；"
        "`content` 留空则快照当前实例内容。归档 PDF 只在「提交」时生成。"
    ),
)
async def save_archive_entry(
    entry_id: int,
    payload: ArchiveEntrySave,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.save_archive_entry(
        session,
        principal=principal,
        entry_id=entry_id,
        content=payload.content,
        note=payload.note,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.post(
    "/archive-entries/{entry_id}/submit",
    response_model=ApiResponse[dict],
    summary="提交材料（Phase 72）",
    description=(
        "落一条 `submit` 内容版本 + **生成归档 PDF**；材料转 `finalized`。"
        "**可多次提交**（每次一份新 PDF，历史全留）；`title` 留空自动生成"
        "`{表名}-{工号}-{yyyyMMdd-HHmm}`。维护档案不走审核。"
    ),
)
async def submit_archive_entry(
    entry_id: int,
    payload: ArchiveEntrySubmit,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.submit_archive_entry(
        session,
        principal=principal,
        entry_id=entry_id,
        title=payload.title,
        note=payload.note,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.post(
    "/archive-entries/{entry_id}/finalize",
    response_model=ApiResponse[dict],
    summary="提交材料（兼容别名）",
    description="Phase 72 起等价于 `POST /submit`（可多次提交，生成归档 PDF）；保留旧路径兼容。",
)
async def finalize_archive_entry(
    entry_id: int,
    payload: ArchiveEntryFinalize,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.finalize_archive_entry(
        session,
        principal=principal,
        entry_id=entry_id,
        note=payload.note,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.post(
    "/archive-entries/{entry_id}/cancel",
    response_model=ApiResponse[dict],
    summary="作废年度记录",
    description="`draft/finalized/locked → cancelled`；负责人仅限 `draft`，管理员可作废已确认 / 已锁定。"
    "**只改状态**：不新增 revision、不删内容 / 版本 / 附件，也不删档案（可再 reopen 撤销取消）。",
)
async def cancel_archive_entry(
    entry_id: int,
    payload: ArchiveEntryCancel,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.cancel_archive_entry(
        session,
        principal=principal,
        entry_id=entry_id,
        reason=payload.reason,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.post(
    "/archive-entries/{entry_id}/reopen",
    response_model=ApiResponse[dict],
    summary="重新开放年度记录",
    description="仅管理员：`finalized / locked / cancelled → draft`（对 `cancelled` 即「撤销取消」）。",
)
async def reopen_archive_entry(
    entry_id: int,
    payload: ArchiveEntryReopen,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_reopen_checker),
) -> dict:
    data = await archive_entry_service.reopen_archive_entry(
        session,
        principal=principal,
        entry_id=entry_id,
        reason=payload.reason,
        meta=request_meta(request.scope),
    )
    return success(data)


# --- 内容版本 ----------------------------------------------------------------- #
@router.get(
    "/archive-entries/{entry_id}/revisions",
    response_model=ApiResponse[list],
    summary="历史版本列表",
    description="只返回元数据（不含内容），供历史版本页列出。",
)
async def list_entry_revisions(
    entry_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_entry_service.list_entry_revisions(
        session, principal=principal, entry_id=entry_id
    )
    return success(data)


@router.get(
    "/archive-entries/{entry_id}/revisions/{revision_id}",
    response_model=ApiResponse[dict],
    summary="单个历史版本（含内容）",
    description="返回该版本的完整 content 与附件快照，供历史版本页预览 / 对比。",
)
async def get_entry_revision(
    entry_id: int,
    revision_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_entry_service.get_entry_revision(
        session, principal=principal, entry_id=entry_id, revision_id=revision_id
    )
    return success(data)


@router.delete(
    "/archive-entries/{entry_id}/revisions/{revision_id}",
    response_model=ApiResponse[dict],
    summary="删除历史记录（非当前版本）",
    description=(
        "Phase 75 §2.5：删除某条历史 revision（**非当前版本**）及其归档 PDF 与文件；"
        "强制审计。当前版本需先回退到别的版本。"
    ),
)
async def delete_entry_revision(
    entry_id: int,
    revision_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.delete_entry_revision(
        session,
        principal=principal,
        entry_id=entry_id,
        revision_id=revision_id,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.post(
    "/archive-entries/{entry_id}/revisions/{revision_id}/restore",
    response_model=ApiResponse[dict],
    summary="回退到指定版本",
    description="**新增**一条 revision（内容取自目标版本），历史版本全部保留，不删除。",
)
async def restore_entry_revision(
    entry_id: int,
    revision_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_entry_write_checker),
) -> dict:
    data = await archive_entry_service.restore_entry_revision(
        session,
        principal=principal,
        entry_id=entry_id,
        revision_id=revision_id,
        meta=request_meta(request.scope),
    )
    return success(data)


# --- 文件材料正文（Phase 154：附件挂载下线，只留「一份材料 = 一个文件」） -------- #
@router.get(
    "/archive-entries/{entry_id}/material-file",
    summary="文件材料正文（预览 / 下载）",
    description=(
        "Phase 154 第 2 批：附件挂载已整体下线，本端点只服务**文件材料**"
        "（form_id IS NULL）的唯一正文文件。inline=true 走浏览器内联预览，默认下载。"
    ),
)
async def get_material_file(
    entry_id: int,
    inline: bool = Query(False),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> Response:
    from urllib.parse import quote

    row = await archive_entry_service.get_material_file(
        session, principal=principal, entry_id=entry_id
    )
    driver = get_storage_driver()
    if not driver.exists(row.storage_path):
        raise not_found("材料文件不存在", ErrorCode.FILE_NOT_FOUND)
    disposition = "inline" if inline else "attachment"
    return Response(
        content=b"".join(driver.open_stream(row.storage_path)),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(row.file_name)}",
            "X-Original-Filename": quote(row.file_name),
        },
    )


# --- 文件材料在线预览（Phase 155：Office / 图片 / 文本 → PDF） ----------------- #
@router.get(
    "/archive-entries/{entry_id}/material-preview",
    summary="文件材料在线预览（返回 PDF）",
    description=(
        "Phase 155：把文件材料唯一的正文文件转成 PDF 返回，供前端 `PdfViewer` 内联预览。"
        "**只服务文件材料**（form_id IS NULL）；在线表格材料 400。"
        "原始 PDF 校验后直传；Office / 图片 / 文本经 LibreOffice / Pillow 转换；"
        "其它类型 415。**不产生持久化 PDF**（只进 Redis 缓存），下载仍走 "
        "`GET /archive-entries/{id}/material-file` 拿原件。"
    ),
)
async def get_material_preview(
    entry_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> Response:
    from urllib.parse import quote

    from app.services import material_preview_service

    data, download_name, _hit = await material_preview_service.render_material_preview_pdf(
        session, principal=principal, entry_id=entry_id
    )
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(download_name)}",
            # 预览产物随原件变，但**不要让中间层缓存**（Redis 才是唯一缓存层，
            # 且权限判定必须每次走一遍 —— 缓存到 CDN 会把越权请求也命中）
            "Cache-Control": "private, no-store",
        },
    )
