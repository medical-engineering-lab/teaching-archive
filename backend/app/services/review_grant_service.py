"""审核授权服务（Phase 23 阶段二，整改方案 v5 第 4 章）。

核心：`resolve_reviewers` —— **谁提交，就由他的上一级单位审**；
未配审核人时超管兜底，但**必须告警**（绝不静默丢件）。

```
教师            → 教研室节点上的授权
教研室管理员     → 学院节点上的授权
学院管理员       → 超管池
超级管理员       → 免审直通（不告警）
```
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode, forbidden
from app.core.events import queue_event
from app.models.department import Department
from app.models.enums import (
    DepartmentType,
    NotificationLevel,
    NotificationType,
    OperationType,
    ReviewTargetType,
    ReviewerLevel,
)
from app.models.review import ReviewGrant
from app.models.user import Role, UserRole
from app.repositories import review_grant_repository as repo
from app.services import system_config_service

# 角色 → 层级（多角色取最高）
_ROLE_LEVEL: dict[str, int] = {
    str(ReviewerLevel.TEACHER): 1,
    str(ReviewerLevel.DEPARTMENT_ADMIN): 2,
    str(ReviewerLevel.COLLEGE_ADMIN): 3,
    str(ReviewerLevel.SUPER_ADMIN): 4,
}

SUPER_POOL = -1  # 哨兵：超管审核池（学院管理员提交）

_TARGET_TASK = str(ReviewTargetType.TASK_ITEM)
_COLLEGE_SCOPE = "COLLEGE_ADMIN"
_ROOM_SCOPE = "ROOM_TEACHER"


def level_of(roles: list[str]) -> int:
    """多角色取最高层级；无已知角色按教师（1）处理。"""
    best = 1
    for role in roles:
        best = max(best, _ROLE_LEVEL.get(role, 1))
    return best


async def super_admin_ids(session: AsyncSession) -> list[int]:
    stmt = (
        select(UserRole.user_id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.code == str(ReviewerLevel.SUPER_ADMIN))
    )
    return [int(row[0]) for row in (await session.execute(stmt)).all()]


def resolve_review_org(level: int, college_id: int | None, department_id: int | None) -> int | None:
    """提交人层级 → 审核方组织；None 表示免审，SUPER_POOL 表示超管池。"""
    if level >= 4:
        return None
    if level == 3:
        return SUPER_POOL
    if level == 2:
        return college_id
    return department_id


async def resolve_reviewers(
    session: AsyncSession,
    *,
    roles: list[str],
    college_id: int | None,
    department_id: int | None,
    submitter_id: int,
    responsible_user_id: int | None,
    target_type: str = _TARGET_TASK,
    today: dt.date | None = None,
    on_missing: Any | None = None,
) -> list[int]:
    """按实际提交人层级解析审核人（**审核链规则 v2，2026-10-02**）。

    - 超管（4）／**学院管理员（3）**：免审直通，返回空（院系管理员具终审权，不再上交超管）；
    - 教研室管理员（2）：学院级授权；未设 → 免审（**不兜底**）；
    - 教师/其他（≤1）：教研室级授权 → 空则**上溯学院级** → 两级都空 → 免审。

    硬规则：**取消超管兜底**——解析不到审核人即视为「无人审核」，调用方按免审直通处理。
    """
    day = today or await system_config_service.business_today(session)
    level = level_of(roles)
    if level >= 3:
        # 超管与学院管理员：终审权，不再往上交
        return []

    if level == 2:
        org_id = college_id
        if org_id is None:
            return []
        hits = await _grantees(
            session,
            org_id=org_id,
            scope_level=_COLLEGE_SCOPE,
            target_type=target_type,
            day=day,
            submitter_id=submitter_id,
            responsible_user_id=responsible_user_id,
        )
        if not hits and on_missing is not None:
            await on_missing(org_id=org_id, target_type=target_type, fallback=[])
        return hits

    # 教师/其他：先教研室级，未设则上溯学院级
    if department_id is not None:
        hits = await _grantees(
            session,
            org_id=department_id,
            scope_level=_ROOM_SCOPE,
            target_type=target_type,
            day=day,
            submitter_id=submitter_id,
            responsible_user_id=responsible_user_id,
        )
        if hits:
            return hits
    if college_id is not None:
        hits = await _grantees(
            session,
            org_id=college_id,
            scope_level=_COLLEGE_SCOPE,
            target_type=target_type,
            day=day,
            submitter_id=submitter_id,
            responsible_user_id=responsible_user_id,
        )
        if hits:
            return hits
    if on_missing is not None:
        await on_missing(
            org_id=department_id if department_id is not None else college_id,
            target_type=target_type,
            fallback=[],
        )
    return []


async def _grantees(
    session: AsyncSession,
    *,
    org_id: int,
    scope_level: str,
    target_type: str,
    day: dt.date,
    submitter_id: int,
    responsible_user_id: int | None,
) -> list[int]:
    """取某组织 + 某范围的生效审核人（剔除自审与负责人本人）。"""
    hits = await repo.active_scope_grantee_ids(
        session, org_id=org_id, scope_level=scope_level, today=day
    )
    if not hits:
        # 公下前的旧授权兼容；迁移完成后一般不会走到。
        hits = await repo.active_grantee_ids(
            session, org_id=org_id, target_type=target_type, today=day
        )
    hits = [uid for uid in hits if uid != submitter_id and uid != responsible_user_id]
    return sorted(set(hits))


async def active_grants_for_user(session: AsyncSession, *, user_id: int):
    """当前用户生效的审核授权列表（纯配置驱动的权限判定入口）。"""
    day = await system_config_service.business_today(session)
    return await repo.list_active_for_user(session, user_id=user_id, today=day)


async def _role_codes_of_user(session: AsyncSession, user_id: int) -> list[str]:
    stmt = (
        select(Role.code)
        .join(UserRole, UserRole.role_id == Role.id)
        .where(UserRole.user_id == user_id)
    )
    return [str(row[0]) for row in (await session.execute(stmt)).all()]


async def _department_type(session: AsyncSession, org_id: int) -> str | None:
    value = await session.scalar(
        select(Department.type).where(
            Department.id == org_id,
            Department.deleted_at.is_(None),
            Department.status == 1,
        )
    )
    return str(value) if value is not None else None


async def _validate_grant_org(
    session: AsyncSession,
    *,
    grantee_user_id: int,
    org_id: int,
    scope_level: str | None = None,
) -> None:
    """按审核层级校验组织；审核人只能是学院管理员或教研室管理员。"""
    org_type = await _department_type(session, org_id)
    if org_type is None:
        raise BusinessError(ErrorCode.NOT_FOUND, "组织不存在", 404)
    roles = await _role_codes_of_user(session, grantee_user_id)
    level = level_of(roles)
    if level >= 4:
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "超级管理员无需审核授权", 422)
    if not ({"COLLEGE_ADMIN", "DEPARTMENT_ADMIN"} & set(roles)):
        raise BusinessError(
            ErrorCode.INVALID_PARAMETER,
            "审核人只能是学院管理员或教研室管理员",
            422,
        )
    if scope_level == _COLLEGE_SCOPE:
        # 2026-10-19：审核人限定为学院管理员 / 教研室管理员；「学院层级」用于
        # 审该学院下教研室管理员的提交，仍只校验组织节点类型。
        if org_type != str(DepartmentType.COLLEGE):
            raise BusinessError(
                ErrorCode.INVALID_PARAMETER,
                "「学院层级」审核权的审核范围必须是学院节点",
                422,
            )
        return
    if scope_level == _ROOM_SCOPE:
        if org_type != str(DepartmentType.ROOM):
            raise BusinessError(
                ErrorCode.INVALID_PARAMETER,
                "「教研室层级」审核权的审核范围必须是教研室节点",
                422,
            )
        return
    if level >= 3 and org_type != str(DepartmentType.COLLEGE):
        raise BusinessError(
            ErrorCode.INVALID_PARAMETER, "院系管理员的审核授权组织必须选择学院", 422
        )
    if level < 3 and org_type != str(DepartmentType.ROOM):
        raise BusinessError(
            ErrorCode.INVALID_PARAMETER, "教研室管理员的审核授权组织必须选择教研室，不能选学院", 422
        )


async def create_grant(
    session: AsyncSession,
    *,
    principal: Principal,
    grantee_user_id: int,
    org_id: int,
    target_type: str,
    scope_level: str | None = None,
    also_handles_lower: bool = False,
    can_reject: bool = True,
    effective_from: dt.date | None = None,
    effective_to: dt.date | None = None,
    remark: str | None = None,
    meta: dict[str, Any] | None = None,
) -> ReviewGrant:
    """新增授权：仅超管；同人同组织同对象唯一；有效期自洽。"""
    _ensure_super_admin(principal)
    if target_type not in {
        str(ReviewTargetType.TASK_ITEM),
        str(ReviewTargetType.ARCHIVE),
        str(ReviewTargetType.BOTH),
    }:
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "target_type 非法", 422)
    if effective_from and effective_to and effective_from > effective_to:
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "有效期起止倒置", 422)
    if await repo.exists_active(
        session,
        grantee_user_id=grantee_user_id,
        org_id=org_id,
        target_type=target_type,
    ):
        raise BusinessError(
            ErrorCode.CONFLICT, "该用户在此组织上已有同类审核授权", 409
        )
    await _validate_grant_org(
        session, grantee_user_id=grantee_user_id, org_id=org_id, scope_level=scope_level
    )
    # 2026-10-01：**允许多人多学院**——同一个人可在多个学院持有审核权
    # （前端「+ 新增学院」按学院分块配置）。故此处不做单学院限制。

    grant = await repo.create(
        session,
        grantee_user_id=grantee_user_id,
        org_id=org_id,
        target_type=target_type,
        scope_level=scope_level,
        also_handles_lower=also_handles_lower,
        can_reject=can_reject,
        granted_by=principal.user_id,
        effective_from=effective_from,
        effective_to=effective_to,
        status=1,
        remark=remark,
    )
    await _audit(session, principal, OperationType.CREATE, grant.id, meta)
    await _emit_review_grants(
        session, org_id=org_id, action="created", user_ids=(grantee_user_id,)
    )
    return grant


async def create_grants_batch(
    session: AsyncSession,
    *,
    principal: Principal,
    grantee_user_id: int,
    college_id: int,
    scope_level: str,
    department_ids: list[int],
    can_reject: bool = True,
    effective_from: dt.date | None = None,
    effective_to: dt.date | None = None,
    remark: str | None = None,
    meta: dict[str, Any] | None = None,
) -> list[ReviewGrant]:
    """按学院或多个教研室批量新增审核配置。"""
    _ensure_super_admin(principal)
    college = await session.get(Department, college_id)
    if college is None or college.type != str(DepartmentType.COLLEGE):
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "学院不存在", 422)
    if scope_level == _COLLEGE_SCOPE:
        org_ids = [college_id]
        also_handles_lower = True
    elif scope_level == _ROOM_SCOPE:
        if not department_ids:
            raise BusinessError(ErrorCode.INVALID_PARAMETER, "请至少选择一个教研室", 422)
        rooms = (
            await session.execute(
                select(Department).where(Department.id.in_(department_ids))
            )
        ).scalars().all()
        if len(rooms) != len(set(department_ids)):
            raise BusinessError(ErrorCode.INVALID_PARAMETER, "存在无效教研室", 422)
        if any(room.type != str(DepartmentType.ROOM) or room.parent_id != college_id for room in rooms):
            raise BusinessError(ErrorCode.INVALID_PARAMETER, "教研室不属于所选学院", 422)
        org_ids = [room.id for room in rooms]
        also_handles_lower = False
    else:
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "scope_level 非法", 422)

    created: list[ReviewGrant] = []
    for org_id in org_ids:
        if await repo.exists_scope_active(
            session,
            grantee_user_id=grantee_user_id,
            org_id=org_id,
            scope_level=scope_level,
        ):
            continue
        created.append(
            await create_grant(
                session,
                principal=principal,
                grantee_user_id=grantee_user_id,
                org_id=org_id,
                target_type=str(ReviewTargetType.BOTH),
                scope_level=scope_level,
                also_handles_lower=also_handles_lower,
                can_reject=can_reject,
                effective_from=effective_from,
                effective_to=effective_to,
                remark=remark,
                meta=meta,
            )
        )
    if not created:
        raise BusinessError(ErrorCode.CONFLICT, "该范围已配置该审核人", 409)
    return created


async def replace_user_rights(
    session: AsyncSession,
    *,
    principal: Principal,
    grantee_user_id: int,
    college_id: int,
    college_admin: bool,
    department_ids: list[int],
    can_reject: bool = True,
    effective_from: dt.date | None = None,
    effective_to: dt.date | None = None,
    remark: str | None = None,
    meta: dict[str, Any] | None = None,
) -> list[ReviewGrant]:
    """替换某人在一个学院下的全部审核权限。"""
    _ensure_super_admin(principal)
    college = await session.get(Department, college_id)
    if college is None or college.type != str(DepartmentType.COLLEGE):
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "学院不存在", 422)
    if not college_admin and not department_ids:
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "至少保留一项审核权限", 422)
    rooms = (
        await session.execute(
            select(Department).where(
                Department.parent_id == college_id,
                Department.type == str(DepartmentType.ROOM),
            )
        )
    ).scalars().all()
    room_by_id = {int(room.id): room for room in rooms}
    selected_ids = set(department_ids)
    if not selected_ids.issubset(room_by_id):
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "教研室不属于所选学院", 422)

    old_grants = (
        await session.execute(
            select(ReviewGrant).where(
                ReviewGrant.grantee_user_id == grantee_user_id,
                ReviewGrant.deleted_at.is_(None),
                ReviewGrant.org_id.in_([college_id, *room_by_id.keys()]),
            )
        )
    ).scalars().all()
    when = dt.datetime.now(tz=dt.UTC)
    for grant in old_grants:
        grant.deleted_at = when
    await session.flush()

    created: list[ReviewGrant] = []
    if college_admin:
        created.append(
            await create_grant(
                session,
                principal=principal,
                grantee_user_id=grantee_user_id,
                org_id=college_id,
                target_type=str(ReviewTargetType.BOTH),
                scope_level=_COLLEGE_SCOPE,
                also_handles_lower=True,
                can_reject=can_reject,
                effective_from=effective_from,
                effective_to=effective_to,
                remark=remark,
                meta=meta,
            )
        )
    for department_id in selected_ids:
        created.append(
            await create_grant(
                session,
                principal=principal,
                grantee_user_id=grantee_user_id,
                org_id=int(department_id),
                target_type=str(ReviewTargetType.BOTH),
                scope_level=_ROOM_SCOPE,
                also_handles_lower=False,
                can_reject=can_reject,
                effective_from=effective_from,
                effective_to=effective_to,
                remark=remark,
                meta=meta,
            )
        )
    return created


async def update_grant(
    session: AsyncSession,
    *,
    principal: Principal,
    grant_id: int,
    org_id: int | None = None,
    can_reject: bool | None = None,
    also_handles_lower: bool | None = None,
    effective_from: dt.date | None = None,
    effective_to: dt.date | None = None,
    status: int | None = None,
    remark: str | None = None,
    meta: dict[str, Any] | None = None,
) -> ReviewGrant:
    _ensure_super_admin(principal)
    grant = await repo.get(session, grant_id)
    if grant is None:
        raise BusinessError(ErrorCode.NOT_FOUND, "审核授权不存在", 404)
    if org_id is not None:
        await _validate_grant_org(session, grantee_user_id=grant.grantee_user_id, org_id=org_id)
        grant.org_id = org_id
    if can_reject is not None:
        grant.can_reject = can_reject
    if also_handles_lower is not None:
        grant.also_handles_lower = also_handles_lower
    if effective_from is not None:
        grant.effective_from = effective_from
    if effective_to is not None:
        grant.effective_to = effective_to
    if (grant.effective_from and grant.effective_to) and grant.effective_from > grant.effective_to:
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "有效期起止倒置", 422)
    if status is not None:
        grant.status = status
    if remark is not None:
        grant.remark = remark
    session.add(grant)
    await session.flush()
    await _audit(session, principal, OperationType.UPDATE, grant.id, meta)
    await _emit_review_grants(
        session, org_id=grant.org_id, action="updated", user_ids=(grant.grantee_user_id,)
    )
    return grant


async def revoke_grant(
    session: AsyncSession,
    *,
    principal: Principal,
    grant_id: int,
    now: dt.datetime,
    meta: dict[str, Any] | None = None,
) -> None:
    """撤销授权（软删）；在途待审的重新解析由调用方触发（任务侧补发通知）。

    ⚠️ **先存 `grantee_user_id` 再软删**：`repo.soft_delete` 只写 `deleted_at`，实体本身
    还能读；但顺序颠倒（先 soft_delete 再读）在别的仓储实现里很容易变成「读到已失效对象」，
    而这个 id 正是「点名通知被撤权的那个人」的唯一依据 —— 丢了就静默失效，没人会发现。
    """
    _ensure_super_admin(principal)
    grant = await repo.get(session, grant_id)
    if grant is None:
        raise BusinessError(ErrorCode.NOT_FOUND, "审核授权不存在", 404)
    grantee_user_id = int(grant.grantee_user_id)
    await repo.soft_delete(session, grant, now)
    await _audit(session, principal, OperationType.DELETE, grant.id, meta)
    await _emit_review_grants(
        session, org_id=grant.org_id, action="deleted", user_ids=(grantee_user_id,)
    )


async def missing_reviewer_orgs(
    session: AsyncSession, target_type: str = _TARGET_TASK
) -> list[dict[str, Any]]:
    """审核链体检：未配置审核人的组织清单（学院 + 教研室）。"""
    orgs = (
        await session.execute(
            select(Department.id, Department.name, Department.type, Department.parent_id).where(
                Department.deleted_at.is_(None), Department.status == 1
            )
        )
    ).all()
    ids = [int(row[0]) for row in orgs]
    configured = await repo.grants_for_orgs(session, ids, target_type)
    missing: list[dict[str, Any]] = []
    for org_id, name, org_type, parent_id in orgs:
        if configured.get(int(org_id)):
            continue
        # 上级声明了代审下级 → 视为已覆盖
        covered = False
        if parent_id:
            parent_grants = await repo.list_grants(session, org_id=int(parent_id))
            covered = any(g.also_handles_lower for g in parent_grants)
        if covered:
            continue
        missing.append(
            {
                "org_id": int(org_id),
                "org_name": name,
                "org_type": str(org_type),
                "target_type": target_type,
            }
        )
    return missing


async def notify_missing_reviewer(
    session: AsyncSession,
    *,
    org_id: int,
    target_type: str,
    fallback: list[int],
    item_id: int | None = None,
) -> int:
    """兜底告警：审核链缺人 → 通知全部超管（绝不静默）。"""
    from app.repositories import notification_repository

    if not fallback:
        return 0
    rows = [
        {
            "user_id": uid,
            "type": str(NotificationType.REVIEW_CHAIN_MISSING),
            "level": str(NotificationLevel.WARNING),
            "title": "审核链缺少审核人",
            "message": f"组织 #{org_id} 未配置审核人，该项已转由超级管理员兜底审核，请尽快补齐授权。",
            "ref_type": "review_chain",
            "ref_id": item_id or org_id,
            "dedup_key": f"review_chain_missing:{org_id}:{target_type}",
        }
        for uid in fallback
    ]
    return await notification_repository.create_many(session, rows)


def _ensure_super_admin(principal: Principal) -> None:
    if not principal.is_super:
        raise forbidden("仅超级管理员可配置审核授权", ErrorCode.PERMISSION_DENIED)


async def _emit_review_grants(
    session: AsyncSession,
    *,
    org_id: int | None,
    action: str,
    user_ids: Iterable[int] | None = None,
) -> None:
    """审核授权变更信号（Phase 60 / P2-1；**Phase 161 补点名**）。

    授权变更影响「**谁能审**」，比列表刷新更要紧：本组织管理员下一次进页面就会看到变化。

    ## 为什么还要 `user_ids`（Phase 161）

    早先只带 `college_id` / `department_id` —— 等于只通知「本组织的管理员」。可是
    `event_visible_to` 对**教师**（`DataScope.SELF`）只下发点名事件，组织广播一律不发，
    于是**被授权的那个人自己**收不到任何信号：

    ```text
    超管给教师甲配了教研室审核人 → 甲的填报页仍显示「提交」（免审）
    超管撤销了教师甲的审核人     → 甲的页面仍显示「提交审核」
    ```

    受害者正是「刚被改动的那个人」，而这类改动只有超管在「审核授权」页做，教师本人
    没有任何入口去发现它变了。所以这里把 `grantee_user_id` 一并点名下发
    （组织范围仍保留：本组织管理员照样要刷新）。

    ⚠️ 载荷仍**只带 id**：不推姓名、不推授权明细，前端按自己的权限重拉接口。

    `org_id` 指向学院或教研室节点：**教研室**要同时告诉本院管理员（`college_id=parent_id`）
    与本站管理员（`department_id=org_id`）；**学院**只填 `college_id`。节点查不到时保守两填。
    """
    if not org_id:
        return
    node: Any = None
    try:
        node = await session.get(Department, int(org_id))
    except Exception:  # noqa: BLE001 - 埋点失败不影响业务
        node = None
    is_college = node is not None and str(node.type) == str(DepartmentType.COLLEGE)
    queue_event(
        session,
        topic="review-grants",
        action=action,
        entity="review_grant",
        entity_id=int(org_id),
        college_id=int(org_id) if is_college or node is None else node.parent_id,
        department_id=None if is_college or node is None else int(org_id),
        user_ids=frozenset(user_ids or ()),
    )


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation: OperationType,
    grant_id: int,
    meta: dict[str, Any] | None,
) -> None:
    from app.repositories import audit_repository

    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module="review_grant",
        operation_type=operation,
        target_type="review_grant",
        target_id=grant_id,
        target_name=None,
        detail={"grant_id": grant_id, **(meta or {})},
        request_ip=(meta or {}).get("request_ip"),
        user_agent=(meta or {}).get("user_agent"),
    )
