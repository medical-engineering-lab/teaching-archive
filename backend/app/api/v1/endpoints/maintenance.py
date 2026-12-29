"""教师档案维护链路端点（Phase 24）。

路由按角色切分（后端强制，不靠前端隐藏）：

- 表库词条：`form_entry:view` / `form_entry:manage`（manage 仅超管持有）
- 学院任务：`maintenance:batch:view` / `maintenance:batch:publish`
- 承接任务 / 维护配置：`department_task:view` / `maintenance:configure` / `maintenance:assign`
- 教师本人：`maintenance:self:view` / `maintenance:self:edit` / `maintenance:self:submit`

既有档案 / 审核接口（`POST /archives`、`/archives/{id}/submit` 等）一律不改；
维护项提交在本模块内复用它们。
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, require_permissions
from app.core.database import get_session
from app.core.errors import ErrorCode, bad_request
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.schemas.maintenance import (
    AssignmentReassign,
    DepartmentTaskAccept,
    FormEntryCreate,
    FormEntryRead,
    FormEntryUpdate,
    MaintenanceAssignmentCreate,
    MaintenanceItemRead,
    CollegeDirectCreate,
    MaintenanceItemOverride,
    MaintenanceConfigOptions,
    MaintenanceConfigUpdate,
    MaintenanceItemSubmit,
    MaintenanceSummary,
    MaintenanceVoidArchive,
    ProjectConfig,
    ProjectConfigPatch,
    ProjectCreate,
    ProjectMemberRead,
    ProjectReassign,
    ProjectSubmit,
    ProjectUpdate,
    ReopenMembers,
    SelfAssignmentCreate,
    TaskBatchCreate,
    TaskBatchPublish,
    TaskBatchRead,
    TaskBatchUpdate,
)
from app.services import maintenance_chain_service as service

router = APIRouter(prefix="/maintenance", tags=["教师档案维护"])

_entry_view = require_permissions("form_entry:view")
_entry_manage = require_permissions("form_entry:manage")
_batch_view = require_permissions("maintenance:batch:view")
_batch_publish = require_permissions("maintenance:batch:publish")
_dept_task_view = require_permissions("department_task:view")
_configure = require_permissions("maintenance:configure")
_assign = require_permissions("maintenance:assign")
_view_department = require_permissions("maintenance:view_department")
_self_view = require_permissions("maintenance:self:view")
_self_edit = require_permissions("maintenance:self:edit")
_self_submit = require_permissions("maintenance:self:submit")
_college_direct = require_permissions("maintenance:college_direct")
# Phase 49：维护档案配置面板 —— 教研室（configure）/ 学院（override）双路径
_config_panel = require_permissions(
    "maintenance:configure", "maintenance:override", require_all=False
)
_config_panel_write = require_permissions(
    "maintenance:assign", "maintenance:override", require_all=False
)




def _page_result(payload: dict[str, Any]) -> dict[str, Any]:
    """统一分页外壳：items + total（与既有任务/档案列表同构）。"""
    items = payload.get("items", [])
    return {
        "items": [item.model_dump() if hasattr(item, "model_dump") else item for item in items],
        "total": payload.get("total", 0),
    }


# --------------------------------------------------------------------------
# 表库词条
# --------------------------------------------------------------------------


@router.get(
    "/form-entries",
    response_model=ApiResponse[dict[str, Any]],
    summary="表格词条列表（维护口径唯一入口）",
)
async def list_form_entries(
    keyword: Annotated[str | None, Query(max_length=50)] = None,
    form_no: Annotated[str | None, Query(max_length=20)] = None,
    topic_id: Annotated[int | None, Query(ge=1)] = None,
    owner_level: Annotated[str | None, Query(pattern="^(TEACHER|DEPARTMENT|COLLEGE)$")] = None,
    mode: Annotated[str | None, Query(pattern="^(ONLINE|ATTACHMENT|MIXED)$")] = None,
    frequency: Annotated[str | None, Query(pattern="^(annual|semester|on_change|first|na)$")] = None,
    active_only: Annotated[bool, Query()] = False,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_entry_view),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    result = await service.list_entries(
        session,
        keyword=keyword,
        form_no=form_no,
        topic_id=topic_id,
        owner_level=owner_level,
        mode=mode,
        frequency=frequency,
        active_only=active_only,
        page=page,
        page_size=page_size,
    )
    return success(_page_result(result))


@router.get(
    "/form-entries/options",
    response_model=ApiResponse[list[FormEntryRead]],
    summary="配置用词条下拉（学院发布 / 教研室配置 / 学院直发个人共用）",
)
async def list_form_entry_options(
    owner_level: Annotated[str | None, Query(pattern="^(TEACHER|DEPARTMENT|COLLEGE)$")] = None,
    mode: Annotated[str | None, Query(pattern="^(ONLINE|ATTACHMENT|MIXED)$")] = None,
    active_only: Annotated[bool, Query()] = True,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_entry_view),
) -> dict:
    items = await service.list_entry_options(
        session, owner_level=owner_level, mode=mode, active_only=active_only
    )
    return success([i.model_dump() for i in items])


@router.post(
    "/form-entries",
    response_model=ApiResponse[FormEntryRead],
    summary="新增表库词条（仅超管）",
)
async def create_form_entry(
    payload: FormEntryCreate,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_entry_manage),
) -> dict:
    entry = await service.create_entry(session, payload)
    return success(FormEntryRead.model_validate(entry).model_dump())


@router.put(
    "/form-entries/{entry_id}",
    response_model=ApiResponse[FormEntryRead],
    summary="编辑表库词条（仅超管）",
)
async def update_form_entry(
    entry_id: int,
    payload: FormEntryUpdate,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_entry_manage),
) -> dict:
    entry = await service.get_entry(session, entry_id)
    entry = await service.update_entry(session, entry, payload)
    enriched = await service.enrich_entry(session, entry)
    return success(enriched.model_dump())


@router.delete(
    "/form-entries/{entry_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="停用 / 删除表格词条（有引用则拒绝删除）",
)
async def delete_form_entry(
    entry_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_entry_manage),
) -> dict:
    entry = await service.get_entry(session, entry_id)
    await service.delete_entry(session, entry)
    await session.flush()
    return success({"id": entry_id, "deleted": True})


# --------------------------------------------------------------------------
# 学院任务
# --------------------------------------------------------------------------


@router.post(
    "/batches",
    response_model=ApiResponse[TaskBatchRead],
    summary="新建学院任务",
)
async def create_task_batch(
    payload: TaskBatchCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_batch_publish),
) -> dict:
    batch = await service.create_batch(session, principal=principal, payload=payload)
    await session.flush()
    return success(TaskBatchRead.model_validate(batch).model_dump())


@router.get(
    "/batches",
    response_model=ApiResponse[dict[str, Any]],
    summary="学院任务列表",
)
async def list_task_batches(
    college_id: Annotated[int | None, Query(ge=1)] = None,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    keyword: Annotated[str | None, Query(max_length=50)] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_batch_view),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    result = await service.list_batches(
        session,
        principal=principal,
        college_id=college_id,
        year=year,
        status=status,
        keyword=keyword,
        page=page,
        page_size=page_size,
    )
    return success(_page_result(result))


@router.post(
    "/batches/{batch_id}/publish",
    response_model=ApiResponse[dict[str, Any]],
    summary="发布学院任务（下发教研室）",
)
async def publish_task_batch(
    batch_id: int,
    payload: TaskBatchPublish,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_batch_publish),
) -> dict:
    result = await service.publish_batch(
        session,
        principal=principal,
        batch_id=batch_id,
        department_ids=payload.department_ids,
    )
    return success(result)


@router.get(
    "/batches/{batch_id}/progress",
    response_model=ApiResponse[dict[str, Any]],
    summary="学院任务维护进度",
)
async def batch_progress(
    batch_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_batch_view),
) -> dict:
    return success(await service.batch_progress(session, principal=principal, batch_id=batch_id))


@router.patch(
    "/batches/{batch_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="编辑学院任务",
)
async def update_task_batch(
    batch_id: int,
    payload: TaskBatchUpdate,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_batch_publish),
) -> dict:
    batch = await service.get_batch(session, principal=principal, batch_id=batch_id)
    fields = {k: v for k, v in payload.model_dump(exclude_unset=True).items() if v is not None}
    for key, value in fields.items():
        setattr(batch, key, value)
    await session.flush()
    return success(TaskBatchRead.model_validate(batch).model_dump())


@router.post(
    "/college-direct",
    response_model=ApiResponse[dict[str, Any]],
    summary="学院直发个人（例外入口，方案第五章）",
)
async def college_direct(
    payload: CollegeDirectCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_college_direct),
) -> dict:
    result = await service.create_college_direct(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    await session.flush()
    return success(result)


# --------------------------------------------------------------------------
# 教研室任务
# --------------------------------------------------------------------------


@router.get(
    "/department-tasks",
    response_model=ApiResponse[dict[str, Any]],
    summary="承接任务列表（教研室/学院视角）",
)
async def list_department_tasks(
    batch_id: Annotated[int | None, Query(ge=1)] = None,
    department_id: Annotated[int | None, Query(ge=1)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_dept_task_view),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    result = await service.list_department_tasks(
        session,
        principal=principal,
        batch_id=batch_id,
        department_id=department_id,
        status=status,
        page=page,
        page_size=page_size,
    )
    return success(_page_result(result))


@router.post(
    "/department-tasks/{task_id}/accept",
    response_model=ApiResponse[dict[str, Any]],
    summary="教研室接收学院任务",
)
async def accept_department_task(
    task_id: int,
    payload: DepartmentTaskAccept,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_configure),
) -> dict:
    task = await service.accept_department_task(
        session, principal=principal, task_id=task_id, payload=payload
    )
    return success({"id": task.id, "status": task.status})


@router.get(
    "/department-tasks/{task_id}/progress",
    response_model=ApiResponse[dict[str, Any]],
    summary="本教研室维护进度",
)
async def department_task_progress(
    task_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_view_department),
) -> dict:
    return success(await service.department_task_progress(session, principal=principal, task_id=task_id))


# --------------------------------------------------------------------------
# 教师维护配置 / 维护项
# --------------------------------------------------------------------------


@router.post(
    "/assignments",
    response_model=ApiResponse[dict[str, Any]],
    summary="生成教师维护项（含新增通知）",
)
async def create_assignments(
    payload: MaintenanceAssignmentCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel_write),
) -> dict:
    result = await service.create_assignments(session, principal=principal, payload=payload)
    await session.flush()
    return success(result)


@router.get(
    "/assignments",
    response_model=ApiResponse[dict[str, Any]],
    summary="教师维护配置列表",
)
async def list_assignments(
    department_task_id: Annotated[int | None, Query(ge=1)] = None,
    user_id: Annotated[int | None, Query(ge=1)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    role_code: Annotated[str | None, Query(max_length=50)] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    result = await service.list_assignments(
        session,
        principal=principal,
        department_task_id=department_task_id,
        user_id=user_id,
        status=status,
        year=year,
        role_code=role_code,
        # Phase 171：本面板只管维护档案（项目档案在项目页签）
        maintenance_only=True,
        page=page,
        page_size=page_size,
    )
    return success(_page_result(result))


@router.get(
    "/assignments/config-options",
    response_model=ApiResponse[MaintenanceConfigOptions],
    summary="单教师维护档案批量配置器：状态快照",
    description=(
        "返回该教师在该组织下全部启用表的可配置状态（六态）、不可选原因与主题计数。"
        "判据复用 `maintenance_dedupe`，与下发接口同一口径；`ARCHIVED` / `VOID` 可选"
        "（开新周期），提交时后端会重新校验。"
    ),
)
async def get_config_options(
    teacher_id: Annotated[int, Query(ge=1)],
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    term: Annotated[int, Query(ge=0, le=2)] = 0,
    target_department_id: Annotated[int | None, Query(ge=1)] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    """⚠️ 必须声明在 `/assignments/{assignment_id}` **之前**，否则会被路径参数吞掉。"""
    result = await service.config_options(
        session,
        principal=principal,
        teacher_id=teacher_id,
        year=year,
        term=term,
        target_department_id=target_department_id,
    )
    return success(result)


# --------------------------------------------------------------------------
# Phase 53：「我维护的档案」—— 学院 / 教研室管理员配置**自己**的维护档案
#
# 与「维护档案配置」（配下级）严格分离：目标用户恒为当前登录人（服务端强制），
# 请求体不含任何 user 字段，无法代他人创建 / 修改 / 撤销。
# --------------------------------------------------------------------------


@router.get(
    "/self/assignments",
    response_model=ApiResponse[dict[str, Any]],
    summary="维护档案：列表（服务端强制 user_id = 本人）",
)
async def list_self_assignments(
    status: Annotated[str | None, Query(max_length=20)] = None,
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    term: Annotated[int | None, Query(ge=0, le=2)] = None,
    include_archived: Annotated[bool, Query()] = False,
    archive_scope: Annotated[str | None, Query(max_length=20)] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_view),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    result = await service.list_self_assignments(
        session,
        principal=principal,
        status=status,
        year=year,
        term=term,
        include_archived=include_archived,
        archive_scope=archive_scope,
        page=page,
        page_size=page_size,
    )
    return success(_page_result(result))


@router.post(
    "/self/assignments",
    response_model=ApiResponse[dict[str, Any]],
    summary="我维护的档案：新增（表格可留空 = 仅附件；截止留空按学年周期补默认）",
)
async def create_self_assignments(
    payload: SelfAssignmentCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_edit),
) -> dict:
    result = await service.create_self_assignments(
        session,
        principal=principal,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.get(
    "/self/assignments/{assignment_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="我维护的档案：详情（含审计历史；非本人 403）",
)
async def get_self_assignment_detail(
    assignment_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_view),
) -> dict:
    result = await service.get_self_assignment_detail(
        session, principal=principal, assignment_id=assignment_id
    )
    return success(result)


@router.put(
    "/self/assignments/{assignment_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="我维护的档案：修改配置（只改截止时间与说明；非本人 403）",
)
async def update_self_assignment(
    assignment_id: int,
    payload: MaintenanceConfigUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_edit),
) -> dict:
    result = await service.update_self_assignment(
        session,
        principal=principal,
        assignment_id=assignment_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/self/assignments/{assignment_id}/cancel",
    response_model=ApiResponse[dict[str, Any]],
    summary="我维护的档案：撤销（保留只读 void、审计与材料；含他人材料 403）",
)
async def cancel_self_assignment(
    assignment_id: int,
    request: Request,
    payload: MaintenanceVoidArchive | None = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    result = await service.cancel_self_assignment(
        session,
        principal=principal,
        assignment_id=assignment_id,
        reason=(payload.reason if payload is not None else None),
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/self/assignments/{assignment_id}/void-archive",
    response_model=ApiResponse[dict[str, Any]],
    summary="[deprecated] 我维护的档案：撤销整档（别名）",
    description="兼容旧调用；实际走撤销，档案保留为只读 void。",
)
async def void_self_maintenance_archive(
    assignment_id: int,
    request: Request,
    payload: MaintenanceVoidArchive | None = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    result = await service.void_self_maintenance_archive(
        session,
        principal=principal,
        assignment_id=assignment_id,
        reason=(payload.reason if payload is not None else None),
        meta=request_meta(request.scope),
    )
    return success(result)


@router.delete(
    "/self/assignments/{assignment_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="我维护的档案：删除已归档 / 已撤销记录",
    description="仅配置型管理员可清理本人终态记录；只删配置记录，已归档维护档案保留。",
)
async def delete_self_assignment_record(
    assignment_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_edit),
) -> dict:
    result = await service.delete_self_assignment_record(
        session,
        principal=principal,
        assignment_id=assignment_id,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.get(
    "/assignments/{assignment_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="维护配置详情（含历史记录；组织范围后端强制）",
)
async def get_assignment_detail(
    assignment_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    result = await service.get_assignment_detail(
        session, principal=principal, assignment_id=assignment_id
    )
    return success(result)


@router.delete(
    "/assignments/{assignment_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="[deprecated] 删除维护配置记录（业务已下线）",
    description="普通业务只能撤销；不再提供删除配置记录入口。",
)
async def delete_assignment_record(
    assignment_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel_write),
) -> dict:
    _ = (session, principal, assignment_id, request)
    raise bad_request("记录只能撤销，不能直接删除", ErrorCode.INVALID_PARAMETER)


@router.post(
    "/assignments/{assignment_id}/cancel",
    response_model=ApiResponse[dict[str, Any]],
    summary="撤销维护配置（维护档案转 void；项目只撤该配置）",
)
async def cancel_assignment(
    assignment_id: int,
    request: Request,
    payload: MaintenanceVoidArchive | None = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    result = await service.cancel_assignment(
        session,
        principal=principal,
        assignment_id=assignment_id,
        reason=(payload.reason if payload is not None else None),
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/assignments/{assignment_id}/void-archive",
    response_model=ApiResponse[dict[str, Any]],
    summary="[deprecated] 撤销整个维护档案（别名）",
    description="兼容旧调用；实际走撤销，档案保留为只读 void。",
)
async def void_maintenance_archive(
    assignment_id: int,
    request: Request,
    payload: MaintenanceVoidArchive | None = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    result = await service.void_maintenance_archive(
        session,
        principal=principal,
        assignment_id=assignment_id,
        reason=(payload.reason if payload is not None else None),
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/assignments/{assignment_id}/remind",
    response_model=ApiResponse[dict[str, Any]],
    summary="催办（通知未完成教师；按天去重）",
)
async def remind_assignment(
    assignment_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    result = await service.remind_assignment(
        session,
        principal=principal,
        assignment_id=assignment_id,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/assignments/{assignment_id}/reassign",
    response_model=ApiResponse[dict[str, Any]],
    summary="改派（mode=reset 重新指派进度重置 / keep_progress 保留改派）",
)
async def reassign_assignment(
    assignment_id: int,
    payload: AssignmentReassign,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    result = await service.reassign_assignment(
        session,
        principal=principal,
        assignment_id=assignment_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.put(
    "/assignments/{assignment_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="编辑维护配置",
)
async def update_assignment(
    assignment_id: int,
    payload: MaintenanceConfigUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_config_panel),
) -> dict:
    result = await service.update_assignment(
        session,
        principal=principal,
        assignment_id=assignment_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.get(
    "/mine",
    response_model=ApiResponse[dict[str, Any]],
    summary="我的档案维护列表（服务端强制只看本人）",
)
async def list_my_items(
    status: Annotated[str | None, Query(max_length=20)] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_view),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    result = await service.list_my_items(
        session, principal=principal, status=status, page=page, page_size=page_size
    )
    return success(_page_result(result))


@router.get(
    "/summary",
    response_model=ApiResponse[MaintenanceSummary],
    summary="我的维护汇总（工作台）",
)
async def my_summary(
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_view),
) -> dict:
    return success((await service.my_summary(session, principal=principal)).model_dump())


@router.get(
    "/items/{item_id}",
    response_model=ApiResponse[MaintenanceItemRead],
    summary="维护项详情",
)
async def get_item(
    item_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_view),
) -> dict:
    return success((await service.get_item(session, principal=principal, item_id=item_id)).model_dump())


@router.post(
    "/items/{item_id}/start-fill",
    response_model=ApiResponse[dict[str, Any]],
    summary="维护项填报（按需建档为草稿）",
    description=("维护档案不再人工提交：先填报（草稿可反复保存），"
                 "到期由定时任务自动归档。返回归档档案 id 与在线表格实例 id。"),
)
async def start_fill_item(
    item_id: int,
    request: Request,
    form_id: int | None = Query(None, ge=1),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_edit),
) -> dict:
    result = await service.start_fill_item(
        session,
        principal=principal,
        item_id=item_id,
        meta=request_meta(request.scope),
        form_id=form_id,
    )
    return success(result)


@router.post(
    "/items/{item_id}/ensure-archive",
    response_model=ApiResponse[dict[str, Any]],
    summary="孤儿维护项按需补建档案（幂等；返回 archive_id 与在线表格实例 id）",
    description=(
        "Phase 87 §2.5：`archive_id` 为空的维护项（历史孤儿）在列表点「材料/提交记录」时先补建 —— "
        "复用既有建档链（`series_key` 去重），**连调两次只建一条档案**；"
        "有表的项同时补 `form_instance_id`（否则进去没表可填）。"
    ),
)
async def ensure_item_archive(
    item_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_edit),
) -> dict:
    result = await service.ensure_archive_for_item(
        session,
        principal=principal,
        item_id=item_id,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/items/{item_id}/submit",
    response_model=ApiResponse[dict[str, Any]],
    summary="提交维护档案（免审直通：成功后档案直接归档，无审核中间态）",
)
async def submit_item(
    item_id: int,
    payload: MaintenanceItemSubmit,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_submit),
) -> dict:
    result = await service.submit_item(
        session, principal=principal, item_id=item_id, meta=request_meta(request.scope)
    )
    return success(result)


# --------------------------------------------------------------------------
# Phase 34：档案体系重构（维护档案管理员操作 + 项目档案）
# --------------------------------------------------------------------------

_override = require_permissions("maintenance:override")
_project_view = require_permissions("maintenance:project:view")
_project_config = require_permissions("maintenance:project:config")
_project_dispatch = require_permissions("maintenance:project:dispatch")
# Phase 50：项目档案直建 —— 学院（dispatch）与教研室（config）双路径
_project_create = require_permissions(
    "maintenance:project:dispatch", "maintenance:project:config", require_all=False
)
# Phase 50：项目档案编辑 / 变更人员 / 撤销 —— 学院 / 教研室 / override 三路径（范围服务层强制）
_project_admin_write = require_permissions(
    "maintenance:project:dispatch",
    "maintenance:project:config",
    "maintenance:override",
    require_all=False,
)
# Phase 47：成员附件通道 —— 协作人（教师，持 maintenance:self:*）/ 负责人（管理员，持 project:*）双路径
_self_or_project_view = require_permissions(
    "maintenance:self:view", "maintenance:project:view", require_all=False
)
_self_or_project_write = require_permissions(
    "maintenance:self:edit", "maintenance:project:config", require_all=False
)


@router.patch(
    "/items/{item_id}/override",
    response_model=ApiResponse[dict[str, Any]],
    summary="管理员延期 / 补交 / 重新开放维护档案（写日志 + 通知维护人）",
)
async def override_item(
    item_id: int,
    payload: MaintenanceItemOverride,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_override),
) -> dict:
    result = await service.override_item(
        session,
        principal=principal,
        item_id=item_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.get(
    "/projects",
    response_model=ApiResponse[dict[str, Any]],
    summary="项目档案列表（学院看本院 / 教研室看本室承接）",
)
async def list_projects(
    year: Annotated[int | None, Query(ge=2000, le=2100)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    keyword: Annotated[str | None, Query(max_length=50)] = None,
    published_by: Annotated[str | None, Query(pattern="^(me|others)$")] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_view),
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> dict:
    result = await service.list_projects(
        session,
        principal=principal,
        year=year,
        status=status,
        keyword=keyword,
        published_by=published_by,
        page=page,
        page_size=page_size,
    )
    return success(_page_result(result))


@router.post(
    "/projects",
    response_model=ApiResponse[dict[str, Any]],
    summary="新建项目档案（学院下发 / 教研室建项目 / 直建通道）",
)
async def create_project(
    payload: ProjectCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_create),
) -> dict:
    result = await service.create_project(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(result)


@router.get(
    "/projects/{archive_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="项目档案详情（行字段 + 全量成员维护状态）",
)
async def get_project_detail(
    archive_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_view),
) -> dict:
    result = await service.get_project_detail(
        session, principal=principal, archive_id=archive_id
    )
    return success(result)


@router.put(
    "/projects/{archive_id}",
    response_model=ApiResponse[dict[str, Any]],
    summary="项目档案编辑 / 变更人员（只改 人员 + 截止 + 说明；写审计 + 通知）",
)
async def update_project(
    archive_id: int,
    payload: ProjectUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_admin_write),
) -> dict:
    result = await service.update_project(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/projects/{archive_id}/cancel",
    response_model=ApiResponse[dict[str, Any]],
    summary="撤销项目档案（不是删除：状态改 void；审核中的拒绝，走审核退回）",
)
async def cancel_project(
    archive_id: int,
    request: Request,
    payload: MaintenanceVoidArchive | None = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_admin_write),
) -> dict:
    result = await service.cancel_project(
        session,
        principal=principal,
        archive_id=archive_id,
        reason=(payload.reason if payload is not None else None),
        meta=request_meta(request.scope),
    )
    return success(result)


@router.delete(
    "/projects/{archive_id}/record",
    response_model=ApiResponse[dict[str, Any]],
    summary="删除已归档 / 已撤销的项目记录",
    description="组织范围由服务层强制；永久删除档案、材料与关联项目壳，不可恢复。",
)
async def delete_project_record(
    archive_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_admin_write),
) -> dict:
    result = await service.delete_project_record(
        session,
        principal=principal,
        archive_id=archive_id,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/projects/{archive_id}/reassign",
    response_model=ApiResponse[dict[str, Any]],
    summary="项目档案改派负责人（mode=reset 重新指派 / keep_progress 保留改派；写审计 + 通知）",
)
async def reassign_project_owner(
    archive_id: int,
    payload: ProjectReassign,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_admin_write),
) -> dict:
    result = await service.reassign_project_owner(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.get(
    "/projects/{archive_id}/config",
    response_model=ApiResponse[dict[str, Any]],
    summary="Phase 69：读取项目字段级配置（当前值 + 字段来源 + 字段能力）",
)
async def get_project_config(
    archive_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_config),
) -> dict:
    result = await service.get_project_config(
        session, principal=principal, archive_id=archive_id
    )
    return success(result)


@router.patch(
    "/projects/{archive_id}/config",
    response_model=ApiResponse[dict[str, Any]],
    summary="Phase 69：部分更新项目配置（只改实际提交的字段；改学院已锁字段 → 403）",
)
async def patch_project_config(
    archive_id: int,
    payload: ProjectConfigPatch,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_config),
) -> dict:
    result = await service.patch_project_config(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/projects/{archive_id}/config",
    response_model=ApiResponse[dict[str, Any]],
    summary="项目配置：选表 + 选教师 → 生成教师维护项（旧全量通道，与 PATCH 共用 service）",
)
async def configure_project(
    archive_id: int,
    payload: ProjectConfig,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_config),
) -> dict:
    result = await service.configure_project(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.get(
    "/projects/{archive_id}/members",
    response_model=ApiResponse[list[ProjectMemberRead]],
    summary="项目档案成员与各自维护状态（负责人看全部，协作人只看自己）",
)
async def list_project_members(
    archive_id: int,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_or_project_view),
) -> dict:
    members = await service.list_project_members(
        session, principal=principal, archive_id=archive_id
    )
    return success([ProjectMemberRead(**m) for m in members])


@router.post(
    "/projects/{archive_id}/members/{member_id}/ready",
    response_model=ApiResponse[dict[str, Any]],
    summary="协作人标记自己那部分完成（不能提交审核）",
)
async def mark_member_ready(
    archive_id: int,
    member_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_edit),
) -> dict:
    result = await service.mark_member_ready(
        session,
        principal=principal,
        archive_id=archive_id,
        member_id=member_id,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/projects/{archive_id}/members/{member_id}/unconfirm",
    response_model=ApiResponse[dict[str, Any]],
    summary="协作人取消确认（自己的材料退回未确认，恢复编辑 / 删除）",
)
async def unconfirm_project_member(
    archive_id: int,
    member_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_edit),
) -> dict:
    result = await service.unconfirm_project_member(
        session,
        principal=principal,
        archive_id=archive_id,
        member_id=member_id,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/projects/{archive_id}/submit",
    response_model=ApiResponse[dict[str, Any]],
    summary="负责人最终提交（只审最终成果；无审核人时禁止提交）",
)
async def owner_submit_project(
    archive_id: int,
    payload: ProjectSubmit,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_view),
) -> dict:
    result = await service.owner_submit_project(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


@router.post(
    "/projects/{archive_id}/reopen",
    response_model=ApiResponse[dict[str, Any]],
    summary="审核退回后负责人重新开放协作人的维护权限",
)
async def reopen_project_members(
    archive_id: int,
    payload: ReopenMembers,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_project_view),
) -> dict:
    result = await service.reopen_project_members(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(result)


# --------------------------------------------------------------------------
# -------------------------------------------------------------------------- #
# Phase 154 第 2 批：**成员维度附件通道已整体下线**
#
# 旧链路（`archive_member_attachment`）自 Phase 106 起只读、生产 0 行；材料侧上传写的是
# 材料维度的 `archive_form_attachment`。三个端点（列表 / 上传 / 删除）连同服务函数一并删除，
# 成员「交没交东西」改由 `maintenance_chain_service._member_file_material_counts` 统计
# **文件材料**。表本身保留（只读历史），不迁移、不删。
# -------------------------------------------------------------------------- #


# --------------------------------------------------------------------------
# Phase 157：工作台页签计数汇总
# --------------------------------------------------------------------------
@router.get(
    "/workbench-summary",
    response_model=ApiResponse[dict[str, int]],
    summary="Phase 157：工作台页签计数汇总（待我审核 / 项目待配置 / 我待处理）",
)
async def workbench_summary(
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_self_or_project_view),
) -> dict:
    """页签红点用的**一组**计数（三项各自独立，**不要**合并成一个总数）。

    为什么要接口而不是让各页签各拉一次全量列表：

    - 「待我审核」复用 `list_reviewable_archives`（以**审核授权**为准，不是权限码）；
    - 「项目待配置」复用 `list_projects` 的数据范围（学院本院 / 教研室本室 / 超管全量）；
    - 「我待处理」复用 `list_assignments` 的本人通道与可见性口径。

    三套范围一旦让前端各算一遍，必然与列表本身漂 —— 这个接口是它们**唯一的**计数来源。

    **不新增权限码**：`maintenance:self:view` 或 `maintenance:project:view` 任一即可调
    （页签本来就按这两个权限显隐，能看见页签的人才需要这个数）。
    无相应授权时对应项自然为 0（纯教师没有项目/审核页签）。
    """
    counts = await service.workbench_summary(session, principal=principal)
    if principal.has_permission("maintenance:project:view"):
        from app.models.enums import ArchiveStatus
        from app.services import archive_service

        reviewable = await archive_service.list_reviewable_archives(
            session, principal=principal
        )
        # 与 `TaskCenterView.loadReview` 同口径：已归档的不进「待我审核」
        counts["pending_review"] = sum(
            1
            for row in reviewable
            if str(getattr(row, "status", "")) != str(ArchiveStatus.ARCHIVED)
        )
    return success(counts)
