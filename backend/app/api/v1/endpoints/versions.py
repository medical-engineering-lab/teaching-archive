"""档案版本端点（Phase 9；Phase 82 §2.4 增删版本）。

- `GET/POST /archives/{archive_id}/versions`：历史版本列表、上传新版本（multipart）。
- `GET /archive-versions/{version_id}`：版本详情。
- `GET /archive-versions/{version_id}/download`：下载指定原始版本。
- `DELETE /archives/{archive_id}/versions/{version_id}`：删版本（软删，Phase 82）。

`preview-ticket` 与 `print` 依赖票据链路，随 Phase 11 交付（见 `docs/api.md` §2.8）。
版本相关的可见性判定全部复用 `archive_service` 的同一套规则，不单独实现过滤。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response

from app.api.deps import get_session
from app.core.auth import Principal, enforce_write_security, require_permissions
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.schemas.previews import PreviewTicketRead, PrintTicketRead
from app.schemas.versions import VersionCreated, VersionDetail, VersionListResult
from app.services import archive_entry_service, archive_service, file_service, preview_service

router = APIRouter(tags=["archive-versions"], dependencies=[Depends(enforce_write_security)])

_view_checker = require_permissions("archive:version:view")
_create_checker = require_permissions("archive:version:create")
_download_checker = require_permissions("archive:download")
_preview_checker = require_permissions("archive:preview")
_print_checker = require_permissions("archive:print")
# Phase 82 §2.4：删版本的路由层闸门只验「有任一相关权限码」——
# 真正的判据是 `can_delete_project_version`（单一真源，服务层调用），
# 避免把「负责人 / 管理员」的细分口径在路由层重写一遍（见 skill §3「权限闸门三处」）。
_delete_checker = require_permissions(
    "archive:version:create", "archive:update", "archive:delete", require_all=False
)


@router.get(
    "/archives/{archive_id}/versions",
    response_model=ApiResponse[VersionListResult],
    summary="档案历史版本列表",
)
async def list_versions(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_service.list_versions(
        session, principal=principal, archive_id=archive_id
    )
    return success(data.model_dump())


@router.post(
    "/archives/{archive_id}/versions",
    response_model=ApiResponse[VersionCreated],
    summary="上传档案新版本",
    description="行锁分配版本号，旧版本对象永不覆盖；版本号冲突返回 409 VERSION_CONFLICT。",
)
async def create_version(
    archive_id: int,
    request: Request,
    file: UploadFile = File(...),
    remark: str | None = Form(None, max_length=2000),
    session=Depends(get_session),
    principal: Principal = Depends(_create_checker),
) -> dict:
    data = await archive_service.create_version(
        session,
        principal=principal,
        archive_id=archive_id,
        file=file,
        remark=remark,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.get(
    "/archive-versions/{version_id}",
    response_model=ApiResponse[VersionDetail],
    summary="版本详情",
)
async def get_version(
    version_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await archive_service.get_version(
        session, principal=principal, version_id=version_id
    )
    return success(data.model_dump())


@router.get("/archive-versions/{version_id}/download", summary="下载指定版本")
async def download_version(
    version_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_download_checker),
) -> Response:
    file_record, file_name = await archive_service.download_version(
        session,
        principal=principal,
        version_id=version_id,
        meta=request_meta(request.scope),
    )
    return file_service.build_download_response(
        storage_path=file_record.storage_path,
        file_name=file_name,
        media_type=file_record.mime_type,
    )


@router.post(
    "/archive-versions/{version_id}/preview-ticket",
    response_model=ApiResponse[PreviewTicketRead],
    summary="指定版本预览票据",
)
async def version_preview_ticket(
    version_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_preview_checker),
) -> dict:
    data = await preview_service.issue_preview_ticket(
        session,
        principal=principal,
        version_id=version_id,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.post(
    "/archive-versions/{version_id}/print",
    response_model=ApiResponse[PrintTicketRead],
    summary="指定版本打印审计与票据",
)
async def version_print(
    version_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_print_checker),
) -> dict:
    data = await preview_service.issue_print_ticket(
        session,
        principal=principal,
        version_id=version_id,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.delete(
    "/archives/{archive_id}/versions/{version_id}",
    response_model=ApiResponse[dict],
    summary="删除档案文件版本（Phase 97 §3.6 分级）",
    description=(
        "权限由 `archive_entry_service.material_delete_mode` 单一真源判定："
        "超管（可跨院）/ 学院（本院）→ 立即真删；教研（本院本室 + 档案已归档）→ "
        "标记待删（随「提交审核档案」送审，通过才真删、退回则撤销）；教师 → 403。"
        "返回体 `pending=true` = 已登记待删。当前版本不可删。"
    ),
)
async def delete_version(
    archive_id: int,
    version_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_delete_checker),
) -> dict:
    data = await archive_service.delete_version(
        session,
        principal=principal,
        archive_id=archive_id,
        version_id=version_id,
        meta=request_meta(request.scope),
    )
    return success(data)


# --- Phase 93：档案级内容版本（项目档案「历史记录」） --------------------------- #
# 与「归档文件」(archive_version) 并存的内容快照链：一次保存/提交/回退/附件增删 =
# 一条档案级 revision（maintenance_item_id=NULL，content = 全实例聚合）。
_rev_view_checker = require_permissions("archive:view")
# 路由层只验「有任一相关权限码」；真正判据 = `can_administer_project_revision`
# （超管 / 学院档直通，教研档须「修改中」，教师只读）—— 单一真源，服务层调用。
_rev_write_checker = require_permissions(
    "maintenance:override",
    "maintenance:configure",
    "maintenance:project:dispatch",
    "archive:update",
    require_all=False,
)


@router.get(
    "/archives/{archive_id}/archive-revisions",
    response_model=ApiResponse[dict],
    summary="档案级历史版本列表（Phase 93）",
    description="项目档案的内容快照（回退/删除能力位随行）；维护档案走材料维度既有端点。",
)
async def list_archive_revisions(
    archive_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_rev_view_checker),
) -> dict:
    data = await archive_entry_service.list_archive_revisions(
        session, principal=principal, archive_id=archive_id
    )
    return success(data)


@router.get(
    "/archives/{archive_id}/archive-revisions/{revision_id}",
    response_model=ApiResponse[dict],
    summary="单个档案级历史版本（含聚合内容，Phase 93）",
)
async def get_archive_revision(
    archive_id: int,
    revision_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_rev_view_checker),
) -> dict:
    data = await archive_entry_service.get_archive_revision(
        session, principal=principal, archive_id=archive_id, revision_id=revision_id
    )
    return success(data)


@router.post(
    "/archives/{archive_id}/archive-revisions/{revision_id}/restore",
    response_model=ApiResponse[dict],
    summary="整档回退到指定版本（Phase 93）",
    description=(
        "**新增**一条 `restore` revision（内容 = 被恢复版本），历史全留；"
        "只改内容、不动归档 PDF。权限：超管 / 学院 / 教研（须「修改中」），教师只读。"
    ),
)
async def restore_archive_revision(
    archive_id: int,
    revision_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_rev_write_checker),
) -> dict:
    data = await archive_entry_service.restore_archive_revision(
        session,
        principal=principal,
        archive_id=archive_id,
        revision_id=revision_id,
        meta=request_meta(request.scope),
    )
    return success(data)


@router.delete(
    "/archives/{archive_id}/archive-revisions/{revision_id}",
    response_model=ApiResponse[dict],
    summary="删除档案级历史记录（非当前版本，Phase 93）",
    description=(
        "当前版本 400 拒删（明确文案，不撞外键）；该版本关联的归档 PDF / 文件版本"
        "保留不动（「归档文件」是另一条链）。强制审计。"
    ),
)
async def delete_archive_revision(
    archive_id: int,
    revision_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_rev_write_checker),
) -> dict:
    data = await archive_entry_service.delete_archive_revision(
        session,
        principal=principal,
        archive_id=archive_id,
        revision_id=revision_id,
        meta=request_meta(request.scope),
    )
    return success(data)
