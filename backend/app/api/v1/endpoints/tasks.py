"""年度任务端点（15 个）。

静态路径 `/archive-tasks/my`、
`/archive-tasks/export` 必须先于 `/archive-tasks/{task_id}` 注册，
否则路径参数会吞掉静态段（`/generate` 已随 8.15 下线）。写请求经路由级依赖校验 Origin 与 CSRF。
"""

from __future__ import annotations

from io import BytesIO

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_session, pagination_params
from app.core.auth import (
    Principal,
    enforce_write_security,
    get_current_principal,
    require_permissions,
)
from app.core.request import request_meta
from app.core.response import ApiResponse, PagedResponse, paginated, success
from app.models.enums import OperationType
from app.schemas.tasks import (
    AnnualTaskPresetCreate,
    AnnualTaskPresetRead,
    AnnualTaskPresetUpdate,
    AssignRequest,
    AssignResult,
    MyTasksResult,
    PublishRequest,
    PublishResult,
    ChecklistPresetRead,
    RequiredFormRead,
    RequiredFormsUpdate,
    TaskItemCreate,
    TaskItemRead,
    TaskItemUpdate,
    TaskRead,
    TaskReviewRequest,
    TaskUpdate,
)
from app.services import task_service

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

router = APIRouter(tags=["archive-tasks"], dependencies=[Depends(enforce_write_security)])

_view_checker = require_permissions("task:view")
_manage_checker = require_permissions("task:manage")
_generate_checker = require_permissions("task:publish")
_review_checker = require_permissions("task:review")
_export_checker = require_permissions("task:view", "statistics:export")


@router.get("/archive-tasks", response_model=PagedResponse[TaskRead], summary="任务列表")
async def list_tasks(
    year: int | None = Query(None, ge=2000, le=2100),
    term: int | None = Query(None, ge=0, le=2, description="学期：0 全学年 / 1 第一学期 / 2 第二学期"),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    topic_id: int | None = Query(None, ge=1, description="主题（6.4 层级管理筛选）"),
    responsible_user_id: int | None = Query(None, ge=1, description="任务项负责人"),
    overdue: bool | None = Query(None, description="仅看逾期任务"),
    needs_attention: bool = Query(False, description="只看需要处理（待审核/已退回/逾期）"),
    status: str | None = Query(None, max_length=20),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    page, page_size = page_info
    items, total = await task_service.list_tasks(
        session,
        principal=principal,
        year=year,
        term=term,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
        topic_id=topic_id,
        responsible_user_id=responsible_user_id,
        overdue_only=bool(overdue),
        needs_attention=needs_attention,
        status=status,
        page=page,
        page_size=page_size,
    )
    return paginated([item.model_dump() for item in items], total, page, page_size)


# --- 静态路径：必须早于 /archive-tasks/{task_id} ---------------------------- #
@router.post(
    "/archive-tasks/cleanup-empty",
    response_model=ApiResponse[dict],
    summary="批量清理空任务（无有效任务项）",
)
async def cleanup_empty_tasks(
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    removed = await task_service.cleanup_empty_tasks(
        session, principal=principal, meta=request_meta(request.scope)
    )
    return success({"removed": removed}, message=f"已清理 {removed} 条空任务")


@router.delete(
    "/archive-tasks/{task_id}",
    response_model=ApiResponse[None],
    summary="删除空任务（无有效任务项）",
)
async def delete_task(
    task_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    await task_service.delete_task(
        session, principal=principal, task_id=task_id, meta=request_meta(request.scope)
    )
    return success(None, message="任务已删除")


@router.post(
    "/archive-tasks/recalculate-all",
    response_model=ApiResponse[dict],
    summary="统计自检：一键重算全部任务汇总",
)
async def recalculate_all(
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    """把任务汇总（应提交/已完成/待审核/已退回/待提交/逾期/完成率）按任务项明细重算。"""
    count = await task_service.recalculate_all_tasks(session)
    await task_service._audit(
        session,
        principal,
        OperationType.UPDATE,
        target_id=None,
        target_name=f"统计自检：重算 {count} 条任务",
        detail={"recalculated": count},
        meta=request_meta(request.scope),
    )
    return success({"recalculated": count}, message=f"已重算 {count} 条任务")


@router.get("/archive-tasks/my", response_model=ApiResponse[MyTasksResult], summary="我的任务与待办")
async def my_tasks(
    year: int | None = Query(None, ge=2000, le=2100),
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await task_service.my_tasks(session, principal=principal, year=year)
    return success(data.model_dump())


# 8.15/8.11：`POST /archive-tasks/generate` 已下线——任务创建统一走
# `POST /archive-tasks/publish`（发布向导，topic 键），消除新旧双写风险；


@router.post(
    "/archive-tasks/publish",
    response_model=ApiResponse[PublishResult],
    summary="发布任务（8.5 向导，阶段六 6.5）",
    description=(
        "每个「主题 × 组织」1 个任务（幂等键：学年+学期+主题+组织），任务项按去重成员生成；"
        "主题须为未停用顶层栏目；成员须在操作者数据范围内。"
    ),
)
async def publish_tasks(
    payload: PublishRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_generate_checker),
) -> dict:
    data = await task_service.publish_tasks(
        session,
        principal=principal,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.get("/archive-tasks/export", summary="导出任务")
async def export_tasks(
    year: int | None = Query(None, ge=2000, le=2100),
    college_id: int | None = Query(None, ge=1),
    department_id: int | None = Query(None, ge=1),
    category_id: int | None = Query(None, ge=1),
    status: str | None = Query(None, max_length=20),
    session=Depends(get_session),
    principal: Principal = Depends(_export_checker),
) -> StreamingResponse:
    content = await task_service.export_tasks(
        session,
        principal=principal,
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
        status=status,
    )
    return StreamingResponse(
        BytesIO(content),
        media_type=_XLSX,
        headers={"Content-Disposition": 'attachment; filename="archive_tasks.xlsx"'},
    )


# --- 任务项批量操作（独立前缀） --------------------------------------------- #
@router.post(
    "/archive-task-items/assign",
    response_model=ApiResponse[AssignResult],
    summary="批量分配/改派任务项负责人",
    description="append 仅填充未提交任务项；replace 覆盖指定任务项。目标用户须在操作者数据范围内。",
)
async def assign_task_items(
    payload: AssignRequest,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await task_service.assign_items(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


@router.post(
    "/archive-task-items/{item_id}/submit",
    response_model=ApiResponse[TaskItemRead],
    summary="提交任务项进入审核",
    description=(
        "提交 ≠ 完成：状态置为 submitted（已提交），需审核通过才计入完成率。"
        "仅负责人本人或 task:manage 管理员可提交；需已有有效档案；"
        "仅 pending/overdue/rejected 可提交。"
    ),
)
async def submit_task_item(
    item_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await task_service.submit_item(
        session, principal=principal, item_id=item_id, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


@router.post(
    "/archive-task-items/{item_id}/review",
    response_model=ApiResponse[TaskItemRead],
    summary="审核任务项（受理/通过/退回）",
    description=(
        "action=start 受理（submitted→reviewing）、approve 通过（→completed）、"
        "reject 退回（→rejected，必须填写 reject_reason）。"
        "SELF 数据范围不可审核，且不得审核本人负责的任务项；通过不自动归档档案。"
    ),
)
async def review_task_item(
    item_id: int,
    payload: TaskReviewRequest,
    request: Request,
    session=Depends(get_session),
    # 2026-10-01：审核权由「审核授权」决定（与职务/权限码无关）；
    # 路由只校验登录，能否审由 task_service.review_item 的审核链判定。
    principal: Principal = Depends(get_current_principal),
) -> dict:
    data = await task_service.review_item(
        session,
        principal=principal,
        item_id=item_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archive-task-items/{item_id}/withdraw",
    response_model=ApiResponse[TaskItemRead],
    summary="撤回任务项（6.4 层级管理）",
    description=(
        "管理动作（task:manage）：仅已提交/待审核可撤回 → pending，可重新填报提交。"
        "与审核退回的区别：退回是审核动作（task:review、必填原因、进 rejected）。"
    ),
)
async def withdraw_task_item(
    item_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await task_service.withdraw_item(
        session,
        principal=principal,
        item_id=item_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.get(
    "/annual-task-presets",
    response_model=ApiResponse[list[AnnualTaskPresetRead]],
    summary="年度任务预设列表",
)
async def list_annual_task_presets(
    session=Depends(get_session),
    principal: Principal = Depends(_generate_checker),
) -> dict:
    data = await task_service.list_annual_presets(session, principal=principal)
    return success([item.model_dump() for item in data])


@router.post(
    "/annual-task-presets",
    response_model=ApiResponse[AnnualTaskPresetRead],
    summary="新增年度任务预设",
)
async def create_annual_task_preset(
    payload: AnnualTaskPresetCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_generate_checker),
) -> dict:
    data = await task_service.create_annual_preset(
        session, principal=principal, payload=payload, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


@router.put(
    "/annual-task-presets/{preset_id}",
    response_model=ApiResponse[AnnualTaskPresetRead],
    summary="更新年度任务预设",
)
async def update_annual_task_preset(
    preset_id: int,
    payload: AnnualTaskPresetUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_generate_checker),
) -> dict:
    data = await task_service.update_annual_preset(
        session,
        principal=principal,
        preset_id=preset_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete(
    "/annual-task-presets/{preset_id}",
    response_model=ApiResponse[None],
    summary="删除年度任务预设",
)
async def delete_annual_task_preset(
    preset_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_generate_checker),
) -> dict:
    await task_service.delete_annual_preset(
        session,
        principal=principal,
        preset_id=preset_id,
        meta=request_meta(request.scope),
    )
    return success(None)


@router.get(
    "/archive-tasks/required-form-presets",
    response_model=PagedResponse[ChecklistPresetRead],
    summary="清单预设（8.12 增补）",
    description=(
        "历史绑表任务的清单按**整套清单**指纹聚合去重；**先过滤再分页**"
        "（topic_id=任务主题，keyword=表号/表名），排序=使用次数 DESC、最近使用 DESC。"
    ),
)
async def list_required_form_presets(
    topic_id: int | None = Query(None, ge=1),
    keyword: str | None = Query(None, max_length=50),
    page_info: tuple[int, int] = Depends(pagination_params),
    session=Depends(get_session),
    principal: Principal = Depends(_generate_checker),
) -> dict:
    page, page_size = page_info
    data = await task_service.list_checklist_presets(
        session, topic_id=topic_id, keyword=keyword, page=page, page_size=page_size
    )
    return paginated(data["items"], data["total"], page, page_size)


@router.get(
    "/archive-tasks/{task_id}/required-forms",
    response_model=ApiResponse[list[RequiredFormRead]],
    summary="任务的应提交清单（6.8② 供导入/查看）",
    description="管理/查看动作：返回任务当前清单（done 恒 false，与任务项无关）。",
)
async def get_task_required_forms(
    task_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    task = await task_service.get_task(session, principal=principal, task_id=task_id)
    data = await task_service.list_required_forms_for_task(session, task_id=task.id, item_id=None)
    return success([item.model_dump() for item in data])


@router.get(
    "/archive-task-items/{item_id}/required-forms",
    response_model=ApiResponse[list[RequiredFormRead]],
    summary="任务项的应提交清单（6.6）",
    description="绑表模式下每项含 done（该任务项上此表已有非空内容实例）；复用任务数据范围。",
)
async def list_required_forms(
    item_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await task_service.list_required_forms(session, principal=principal, item_id=item_id)
    return success([item.model_dump() for item in data])


@router.put(
    "/archive-tasks/{task_id}/required-forms",
    response_model=ApiResponse[list[RequiredFormRead]],
    summary="替换应提交清单（6.6 管理动作）",
    description=(
        "8.12 调整规则：已有实例的项不可删除（需先撤回对应提交）；可新增/改份数；写审计。"
    ),
)
async def replace_required_forms(
    task_id: int,
    payload: RequiredFormsUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await task_service.replace_required_forms(
        session,
        principal=principal,
        task_id=task_id,
        items=payload.items,
        meta=request_meta(request.scope),
    )
    return success([item.model_dump() for item in data])


@router.post(
    "/archive-task-items/{item_id}/cancel",
    response_model=ApiResponse[TaskItemRead],
    summary="撤销已发布任务项",
    description="仅发布人或超管；未提交且未关联档案时置为 cancelled。",
)
async def cancel_task_item(
    item_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await task_service.cancel_item(
        session,
        principal=principal,
        item_id=item_id,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete(
    "/archive-task-items/{item_id}/record",
    response_model=ApiResponse[None],
    summary="删除我发布的任务记录",
    description="仅发布人或超管；已提交、审核中、已完成或有关联档案时拒绝。",
)
async def delete_published_record(
    item_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    await task_service.delete_published_record(
        session,
        principal=principal,
        item_id=item_id,
        meta=request_meta(request.scope),
    )
    return success(None)


@router.put(
    "/archive-task-items/{item_id}",
    response_model=ApiResponse[TaskItemRead],
    summary="编辑任务项",
    description="编辑标题、负责人、截止日期与豁免；负责人变化时移动到其任务并重算两侧。",
)
async def update_task_item(
    item_id: int,
    payload: TaskItemUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await task_service.update_item(
        session,
        principal=principal,
        item_id=item_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.delete(
    "/archive-task-items/{item_id}",
    response_model=ApiResponse[None],
    summary="删除任务项",
    description="已关联有效档案时拒绝，显式 force=true 才解除关联并重算。",
)
async def delete_task_item(
    item_id: int,
    request: Request,
    force: bool = Query(False, description="显式解除已关联档案后删除"),
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    await task_service.delete_item(
        session,
        principal=principal,
        item_id=item_id,
        force=force,
        meta=request_meta(request.scope),
    )
    return success(None)


# --- 动态任务路径 ----------------------------------------------------------- #
@router.get("/archive-tasks/{task_id}", response_model=ApiResponse[TaskRead], summary="任务详情")
async def get_task(
    task_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    data = await task_service.get_task(session, principal=principal, task_id=task_id)
    return success(data.model_dump())


@router.patch("/archive-tasks/{task_id}", response_model=ApiResponse[TaskRead], summary="编辑任务")
async def update_task(
    task_id: int,
    payload: TaskUpdate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await task_service.update_task(
        session,
        principal=principal,
        task_id=task_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())


@router.post(
    "/archive-tasks/{task_id}/recalculate",
    response_model=ApiResponse[TaskRead],
    summary="重算任务汇总",
    description="幂等：重新统计任务项状态、有效档案数与完成率。",
)
async def recalculate_task(
    task_id: int,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await task_service.recalculate(
        session, principal=principal, task_id=task_id, meta=request_meta(request.scope)
    )
    return success(data.model_dump())


@router.get(
    "/archive-tasks/{task_id}/items",
    response_model=ApiResponse[list[TaskItemRead]],
    summary="任务项与缺失明细",
)
async def list_task_items(
    task_id: int,
    session=Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    items = await task_service.list_task_items(session, principal=principal, task_id=task_id)
    return success([item.model_dump() for item in items])


@router.post(
    "/archive-tasks/{task_id}/items",
    response_model=ApiResponse[TaskItemRead],
    summary="新增任务项",
)
async def create_task_item(
    task_id: int,
    payload: TaskItemCreate,
    request: Request,
    session=Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    data = await task_service.create_item(
        session,
        principal=principal,
        task_id=task_id,
        payload=payload,
        meta=request_meta(request.scope),
    )
    return success(data.model_dump())
