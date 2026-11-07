"""审核授权端点（Phase 23 阶段二）。

权限：`review:grant:view` 可查看；`review:grant:manage` 才能建/改/撤（仅超管持有）。
非超管调用列表时只返回**自己**的授权（`GET /review-grants/mine` 同口径）。
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal, get_current_principal, require_permissions
from app.core.database import get_session
from app.core.request import request_meta
from app.core.response import ApiResponse, success
from app.models.enums import ReviewTargetType
from app.repositories import user_repository
from app.repositories import review_grant_repository as repo
from app.schemas.review import (
    ReviewGrantBatchCreate,
    ReviewGrantCreate,
    ReviewGrantRead,
    ReviewGrantUpdate,
    ReviewUserRightsUpdate,
    ReviewResolveRead,
    ReviewScopeRead,
)
from app.services import review_grant_service as service

router = APIRouter(prefix="/review-grants", tags=["审核授权"])

_view_checker = require_permissions("review:grant:view")
_manage_checker = require_permissions("review:grant:manage")


_ROLE_ORDER = {"SUPER_ADMIN": 4, "COLLEGE_ADMIN": 3, "DEPARTMENT_ADMIN": 2, "TEACHER": 1}


def _primary_role_code(roles) -> str | None:
    """同一人多角色时取权级最高的一个（与任务/档案列表口径一致）。"""
    if not roles:
        return None
    return max((str(role.code) for role in roles), key=lambda code: _ROLE_ORDER.get(code, 0))


async def _to_reads(session: AsyncSession, grants) -> list[ReviewGrantRead]:
    if not grants:
        return []
    people_ids = [g.grantee_user_id for g in grants] + [g.granted_by for g in grants]
    labels = await user_repository.user_labels(session, people_ids)
    roles_map = await user_repository.roles_for_users(session, people_ids)
    from app.models.department import Department

    org_ids = [g.org_id for g in grants]
    orgs = await session.execute(
        Department.__table__.select().where(Department.id.in_(org_ids))
    )
    org_by_id = {int(row.id): row for row in orgs}
    return [
        ReviewGrantRead(
            id=g.id,
            grantee_user_id=g.grantee_user_id,
            grantee_name=labels.get(g.grantee_user_id, (None, None))[1],
            grantee_role=_primary_role_code(roles_map.get(g.grantee_user_id, [])),
            org_id=g.org_id,
            org_name=org_by_id.get(g.org_id).name if org_by_id.get(g.org_id) else None,
            org_type=org_by_id.get(g.org_id).type if org_by_id.get(g.org_id) else None,
            parent_org_id=org_by_id.get(g.org_id).parent_id if org_by_id.get(g.org_id) else None,
            target_type=g.target_type,
            scope_level=g.scope_level,
            also_handles_lower=g.also_handles_lower,
            can_reject=g.can_reject,
            granted_by=g.granted_by,
            granted_by_name=labels.get(g.granted_by, (None, None))[1],
            granted_by_role=_primary_role_code(roles_map.get(g.granted_by, [])),
            effective_from=g.effective_from,
            effective_to=g.effective_to,
            status=int(g.status or 0),
            remark=g.remark,
            created_at=g.created_at,
        )
        for g in grants
    ]


@router.get("", response_model=ApiResponse[list[ReviewGrantRead]], summary="审核授权列表")
async def list_grants(
    org_id: Annotated[int | None, Query(ge=1)] = None,
    target_type: Annotated[str | None, Query(max_length=16)] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    # 非超管只看自己的授权（后端强制，前端隐藏不算权限控制）
    grantee = None if principal.is_super else principal.user_id
    grants = await repo.list_grants(
        session, org_id=org_id, grantee_user_id=grantee, target_type=target_type
    )
    return success([item.model_dump() for item in await _to_reads(session, grants)])


@router.post(
    "/batch",
    response_model=ApiResponse[list[ReviewGrantRead]],
    summary="批量新增审核配置（仅超管）",
)
async def create_grants_batch(
    payload: ReviewGrantBatchCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    grants = await service.create_grants_batch(
        session,
        principal=principal,
        grantee_user_id=payload.grantee_user_id,
        college_id=payload.college_id,
        scope_level=payload.scope_level,
        department_ids=payload.department_ids,
        can_reject=payload.can_reject,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        remark=payload.remark,
        meta=request_meta(request.scope),
    )
    return success([item.model_dump() for item in await _to_reads(session, grants)])


@router.post("", response_model=ApiResponse[ReviewGrantRead], summary="新增审核授权（仅超管）")
async def create_grant(
    payload: ReviewGrantCreate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    grant = await service.create_grant(
        session,
        principal=principal,
        grantee_user_id=payload.grantee_user_id,
        org_id=payload.org_id,
        target_type=payload.target_type,
        also_handles_lower=payload.also_handles_lower,
        can_reject=payload.can_reject,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        remark=payload.remark,
        meta=request_meta(request.scope),
    )
    reads = await _to_reads(session, [grant])
    return success(reads[0].model_dump())


@router.put(
    "/by-user/{user_id}",
    response_model=ApiResponse[list[ReviewGrantRead]],
    summary="替换审核人的学院审核权限",
)
async def replace_user_rights(
    user_id: int,
    payload: ReviewUserRightsUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    grants = await service.replace_user_rights(
        session,
        principal=principal,
        grantee_user_id=user_id,
        college_id=payload.college_id,
        college_admin=payload.college_admin,
        department_ids=payload.department_ids,
        can_reject=payload.can_reject,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        remark=payload.remark,
        meta=request_meta(request.scope),
    )
    return success(
        [item.model_dump() for item in await _to_reads(session, grants)]
    )


@router.put("/{grant_id}", response_model=ApiResponse[ReviewGrantRead], summary="修改审核授权（仅超管）")
async def update_grant(
    grant_id: int,
    payload: ReviewGrantUpdate,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    grant = await service.update_grant(
        session,
        principal=principal,
        grant_id=grant_id,
        org_id=payload.org_id,
        can_reject=payload.can_reject,
        also_handles_lower=payload.also_handles_lower,
        effective_from=payload.effective_from,
        effective_to=payload.effective_to,
        status=payload.status,
        remark=payload.remark,
        meta=request_meta(request.scope),
    )
    reads = await _to_reads(session, [grant])
    return success(reads[0].model_dump())


@router.delete("/{grant_id}", response_model=ApiResponse[dict], summary="撤销审核授权（仅超管）")
async def revoke_grant(
    grant_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_manage_checker),
) -> dict:
    await service.revoke_grant(
        session,
        principal=principal,
        grant_id=grant_id,
        now=dt.datetime.now(tz=dt.UTC),
        meta=request_meta(request.scope),
    )
    return success({"id": grant_id, "revoked": True})


@router.get("/mine", response_model=ApiResponse[list[ReviewScopeRead]], summary="我的审核范围")
async def my_scope(
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    grants = await repo.list_grants(session, grantee_user_id=principal.user_id)
    from app.models.department import Department

    orgs = await session.execute(
        Department.__table__.select().where(Department.id.in_([g.org_id for g in grants]))
    )
    org_names = {int(row.id): row.name for row in orgs}
    items = [
        ReviewScopeRead(
            org_id=g.org_id,
            org_name=org_names.get(g.org_id),
            target_type=g.target_type,
            can_reject=g.can_reject,
        )
        for g in grants
    ]
    return success([item.model_dump() for item in items])


@router.get(
    "/my-reviewers",
    response_model=ApiResponse[dict],
    summary="我的审核链（前端按钮文案用）",
    description="解析**当前登录用户**提交时的审核人：无审核人即免审直通（提交即归档），"
    "有审核人才走审核。任意登录用户可用（只查自己的链）。",
)
async def my_reviewers(
    target_type: Annotated[str, Query(max_length=16)] = str(ReviewTargetType.TASK_ITEM),
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(get_current_principal),
) -> dict:
    from app.services.notification_service import _roles_of

    roles = list(principal.roles) or await _roles_of(session, principal.user_id)
    reviewers = await service.resolve_reviewers(
        session,
        roles=roles,
        college_id=principal.college_id,
        department_id=principal.department_id,
        submitter_id=principal.user_id,
        responsible_user_id=None,
        target_type=target_type,
    )
    return success(
        {
            "has_reviewer": bool(reviewers),
            "reviewer_count": len(reviewers),
            "exempt": not reviewers,
            "target_type": target_type,
        }
    )


@router.get(
    "/resolve",
    response_model=ApiResponse[ReviewResolveRead],
    summary="解析审核人（排查用）",
)
async def resolve(
    college_id: Annotated[int | None, Query(ge=1)] = None,
    department_id: Annotated[int | None, Query(ge=1)] = None,
    target_type: Annotated[str, Query(max_length=16)] = str(ReviewTargetType.TASK_ITEM),
    submitter_id: Annotated[int | None, Query(ge=1)] = None,
    session: AsyncSession = Depends(get_session),
    principal: Principal = Depends(_view_checker),
) -> dict:
    """按提交人层级解析审核方与审核人；`submitter_id` 缺省用调用者自己。"""
    actor = submitter_id or principal.user_id
    principals_roles = list(principal.roles) if actor == principal.user_id else []
    if not principals_roles:
        from app.services.notification_service import _roles_of

        principals_roles = await _roles_of(session, actor)
    fallback_used = False

    async def _on_missing(*, org_id: int, target_type: str, fallback: list[int]) -> None:
        nonlocal fallback_used
        fallback_used = True

    reviewers = await service.resolve_reviewers(
        session,
        roles=principals_roles,
        college_id=college_id if college_id is not None else principal.college_id,
        department_id=department_id if department_id is not None else principal.department_id,
        submitter_id=actor,
        responsible_user_id=None,
        target_type=target_type,
        on_missing=_on_missing,
    )
    org = service.resolve_review_org(
        service.level_of(principals_roles),
        college_id,
        department_id,
    )
    return success(
        ReviewResolveRead(
            college_id=college_id,
            department_id=department_id,
            roles=principals_roles,
            target_type=target_type,
            review_org_id=None if org is None or org == service.SUPER_POOL else org,
            reviewer_ids=reviewers,
            exempt=org is None,
            fallback_used=fallback_used,
        ).model_dump()
    )
