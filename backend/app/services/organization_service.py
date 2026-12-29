"""组织服务：学院与教研室的业务规则、数据范围与审计。

分层：`API -> Service -> Repository -> Model`。权限码校验在 API 层完成；本层负责
数据范围判定、业务规则、唯一性、删除引用检查，以及在同一事务内写入操作日志。
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.events import queue_event
from app.core.errors import (
    BusinessError,
    ErrorCode,
    bad_request,
    conflict,
    forbidden,
    not_found,
)
from app.models.department import Department
from app.models.enums import DataScope, DepartmentType, OperationType, OrgPosition
from app.repositories import audit_repository, organization_repository
from app.schemas.organization import (
    CollegeCreate,
    CollegeUpdate,
    OrgPositionRead,
    OrgPositionsUpdate,
    OrgRead,
    OrgSortUpdate,
    OrgStatusUpdate,
    OrgTreeNode,
    RoomCreate,
    RoomUpdate,
)

MODULE = "organization"
TARGET_TYPE = "department"


# --------------------------------------------------------------------------- #
# 数据范围
# --------------------------------------------------------------------------- #
def _scope_candidates(principal: Principal) -> list[int]:
    """默认范围节点 + 数据扩充节点（去重）。

    组织树是两级结构：学院命中后可见其下教研室；具体教研室命中后，
    仓库查询会同时带回其父学院，避免树里出现孤立节点。
    """
    ids: list[int] = []
    for org_id in (principal.college_id, principal.department_id):
        if org_id and org_id not in ids:
            ids.append(org_id)
    for org_id in principal.scope_exception_org_ids:
        if org_id not in ids:
            ids.append(org_id)
    return ids


def college_read_filter(principal: Principal) -> dict[str, Any]:
    """学院列表/树的读取过滤参数（默认范围 + 数据扩充只读范围）。"""
    if principal.data_scope == DataScope.ALL:
        return {"allowed_ids": None}
    return {"scope_org_ids": _scope_candidates(principal)}


def room_read_filter(principal: Principal, *, college_id: int | None = None) -> dict[str, Any]:
    """教研室列表/树的读取过滤参数；`college_id` 为可选的显式筛选条件。

    显式筛选与默认/扩充范围取交集；范围外筛选项自然得到空结果。
    """
    if principal.data_scope == DataScope.ALL:
        return {"parent_id": college_id} if college_id is not None else {"allowed_ids": None}
    filters: dict[str, Any] = {"scope_org_ids": _scope_candidates(principal)}
    if college_id is not None:
        filters["parent_id"] = college_id
    return filters


def _ensure_read_scope(principal: Principal, node: Department) -> None:
    """读取单个组织的数据范围判定（含**数据范围例外**）。"""
    if principal.data_scope == DataScope.ALL:
        return
    if principal.allows_org(org_id=node.id, parent_id=node.parent_id):
        return
    if principal.data_scope == DataScope.COLLEGE:
        if node.id == principal.college_id or node.parent_id == principal.college_id:
            return
    else:  # DEPARTMENT / SELF：仅本人教研室及其所属学院
        if node.id == principal.department_id or node.id == principal.college_id:
            return
    raise forbidden("超出数据范围，无法查看该组织", ErrorCode.DATA_SCOPE_DENIED)


def _ensure_manage_scope(principal: Principal, node: Department) -> None:
    """写操作只认**默认范围**；数据扩充是只读，不允许修改扩充组织。"""
    if principal.data_scope == DataScope.ALL:
        return
    if (
        principal.data_scope == DataScope.COLLEGE
        and principal.college_id is not None
        and (node.id == principal.college_id or node.parent_id == principal.college_id)
    ):
        return
    raise forbidden("超出数据范围，无法修改该组织", ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #
def _to_read(node: Department, leader_names: dict[int, str]) -> OrgRead:
    return OrgRead(
        id=node.id,
        type=DepartmentType(node.type),
        kind=getattr(node, "kind", None),
        parent_id=node.parent_id,
        name=node.name,
        code=node.code,
        leader_id=node.leader_id,
        leader_name=leader_names.get(node.leader_id) if node.leader_id else None,
        phone=node.phone,
        description=node.description,
        status=node.status,
        sort_order=node.sort_order,
    )


async def _leader_names_for(session: AsyncSession, nodes: list[Department]) -> dict[int, str]:
    leader_ids = [n.leader_id for n in nodes if n.leader_id]
    return await organization_repository.get_usernames(session, leader_ids)


# 组织编码规则（Phase 23 阶段四 4.2）：以字母开头、2–50 位、仅限字母/数字/下划线/连字符。
# 例：C-JX-01 / CS / CS-SE。用于阻断「A/G/1111111/0000000」这类脏值（整改方案 6.1）。
_ORG_CODE_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{1,49}$")


def validate_org_code(code: str) -> str:
    """校验并返回组织编码（纯函数，便于单测）。非法时抛 400。"""
    normalized = code.strip()
    if not _ORG_CODE_PATTERN.match(normalized):
        raise bad_request(
            "组织编码须以字母开头，2–50 位，仅限字母、数字、下划线或连字符",
            ErrorCode.INVALID_PARAMETER,
        )
    return normalized


async def _ensure_code_unique(
    session: AsyncSession, code: str, *, exclude_id: int | None = None
) -> None:
    existing = await organization_repository.get_active_by_code(
        session, code, exclude_id=exclude_id
    )
    if existing is not None:
        raise conflict("组织编码已存在", ErrorCode.DUPLICATE_KEY)


async def _validate_leader(
    session: AsyncSession, principal: Principal, leader_id: int | None
) -> None:
    """负责人必须存在、启用，且落在操作者数据范围内。"""
    if leader_id is None:
        return
    user = await organization_repository.get_user_by_id(session, leader_id)
    if user is None:
        raise bad_request("负责人不存在", ErrorCode.USER_NOT_FOUND)
    if user.status != 1:
        raise bad_request("负责人已被禁用", ErrorCode.RESOURCE_DISABLED)
    if principal.data_scope == DataScope.ALL:
        return
    if principal.data_scope == DataScope.COLLEGE and user.college_id == principal.college_id:
        return
    if principal.data_scope == DataScope.DEPARTMENT and user.department_id == principal.department_id:
        return
    raise forbidden("负责人超出数据范围", ErrorCode.DATA_SCOPE_DENIED)


async def _get_node(
    session: AsyncSession, org_id: int, *, expected_type: DepartmentType | None = None
) -> Department:
    node = await organization_repository.get_by_id(session, org_id)
    if node is None or (expected_type is not None and node.type != str(expected_type)):
        raise not_found("组织不存在", ErrorCode.NOT_FOUND)
    return node


_ORG_ACTION_BY_OPERATION = {
    str(OperationType.CREATE): "created",
    str(OperationType.UPDATE): "updated",
    str(OperationType.DELETE): "deleted",
}


def _emit_org_users(session: AsyncSession, *, node: Department, action: str) -> None:
    """组织/人员变更信号（Phase 60 / P2-2）。

    学院节点播给本院（含下级教研室范围的管理员可见性由前端重拉时按权限决定）；
    教研室节点同时带上 `college_id`（本院管理员也要刷新）与 `department_id`（本室管理员）。
    不推明细，只推「哪个组织变了」。
    """
    is_college = str(node.type) == str(DepartmentType.COLLEGE)
    queue_event(
        session,
        topic="org-users",
        action=action,
        entity="organization",
        entity_id=node.id,
        college_id=node.id if is_college else node.parent_id,
        department_id=None if is_college else node.id,
    )


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation_type: OperationType,
    node: Department,
    *,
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
        target_id=node.id,
        target_name=node.name,
        detail=detail,
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )
    # 所有组织的增删改都经过这里 → 一处埋点覆盖全部变更（Phase 60 / P2-2）
    _emit_org_users(
        session,
        node=node,
        action=_ORG_ACTION_BY_OPERATION.get(str(operation_type), "updated"),
    )


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
async def list_colleges(
    session: AsyncSession,
    *,
    principal: Principal,
    keyword: str | None = None,
    status: int | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[OrgRead], int]:
    filters = college_read_filter(principal)
    items, total = await organization_repository.list_organizations(
        session,
        DepartmentType.COLLEGE,
        keyword=keyword,
        status=status,
        page=page,
        page_size=page_size,
        **filters,
    )
    names = await _leader_names_for(session, items)
    return [_to_read(node, names) for node in items], total


async def list_rooms(
    session: AsyncSession,
    *,
    principal: Principal,
    keyword: str | None = None,
    status: int | None = None,
    college_id: int | None = None,
    kind: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[OrgRead], int]:
    filters = room_read_filter(principal, college_id=college_id)
    items, total = await organization_repository.list_organizations(
        session,
        DepartmentType.ROOM,
        keyword=keyword,
        status=status,
        kind=kind,
        page=page,
        page_size=page_size,
        **filters,
    )
    names = await _leader_names_for(session, items)
    return [_to_read(node, names) for node in items], total


async def get_organization(
    session: AsyncSession, *, principal: Principal, org_id: int
) -> OrgRead:
    node = await _get_node(session, org_id)
    _ensure_read_scope(principal, node)
    names = await _leader_names_for(session, [node])
    return _to_read(node, names)


async def build_tree(session: AsyncSession, *, principal: Principal) -> list[OrgTreeNode]:
    colleges = await organization_repository.list_scoped(
        session, DepartmentType.COLLEGE, **college_read_filter(principal)
    )
    rooms = await organization_repository.list_scoped(
        session, DepartmentType.ROOM, **room_read_filter(principal)
    )
    nodes: dict[int, OrgTreeNode] = {
        c.id: OrgTreeNode(
            id=c.id,
            type=DepartmentType(c.type),
            name=c.name,
            code=c.code,
            status=c.status,
            sort_order=c.sort_order,
            leader_id=c.leader_id,
            children=[],
        )
        for c in colleges
    }
    for room in rooms:
        parent = nodes.get(room.parent_id) if room.parent_id else None
        if parent is None:
            continue
        parent.children.append(
            OrgTreeNode(
                id=room.id,
                # 2026-10-05 修复：子节点原来丢了 parent_id（默认 None）→ 前端点教研室算不出
                # 所属学院（拿教研室 id 当 college_id），「所属组织 → 人员」恒为「共 0 条」。
                parent_id=int(room.parent_id) if room.parent_id else None,
                type=DepartmentType(room.type),
                name=room.name,
                code=room.code,
                status=room.status,
                sort_order=room.sort_order,
                leader_id=room.leader_id,
                children=[],
            )
        )
    return list(nodes.values())


# --------------------------------------------------------------------------- #
# 写入
# --------------------------------------------------------------------------- #
async def create_college(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: CollegeCreate,
    meta: dict[str, Any],
) -> OrgRead:
    if not principal.is_super:
        raise forbidden("只有超级管理员可以新增学院", ErrorCode.DATA_SCOPE_DENIED)
    code = validate_org_code(payload.code)
    await _ensure_code_unique(session, code)
    await _validate_leader(session, principal, payload.leader_id)
    node = await organization_repository.create(
        session,
        parent_id=None,
        type=str(DepartmentType.COLLEGE),
        name=payload.name,
        code=code,
        phone=payload.phone,
        description=payload.description,
        leader_id=payload.leader_id,
        status=1,
        sort_order=0,
    )
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        node,
        detail={"code": node.code, "name": node.name},
        meta=meta,
    )
    names = await _leader_names_for(session, [node])
    return _to_read(node, names)


async def create_room(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: RoomCreate,
    meta: dict[str, Any],
) -> OrgRead:
    college = await _get_node(session, payload.college_id, expected_type=DepartmentType.COLLEGE)
    if college.status != 1:
        raise bad_request("所属学院已禁用", ErrorCode.RESOURCE_DISABLED)
    _ensure_manage_scope(principal, college)
    code = validate_org_code(payload.code)
    await _ensure_code_unique(session, code)
    await _validate_leader(session, principal, payload.leader_id)
    node = await organization_repository.create(
        session,
        parent_id=college.id,
        type=str(DepartmentType.ROOM),
        name=payload.name,
        code=code,
        phone=payload.phone,
        description=payload.description,
        leader_id=payload.leader_id,
        status=1,
        sort_order=0,
    )
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        node,
        detail={"code": node.code, "name": node.name, "college_id": college.id},
        meta=meta,
    )
    names = await _leader_names_for(session, [node])
    return _to_read(node, names)


async def update_college(
    session: AsyncSession,
    *,
    principal: Principal,
    college_id: int,
    payload: CollegeUpdate,
    meta: dict[str, Any],
) -> OrgRead:
    node = await _get_node(session, college_id, expected_type=DepartmentType.COLLEGE)
    _ensure_manage_scope(principal, node)
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"] is not None:
        data["code"] = validate_org_code(data["code"])
        await _ensure_code_unique(session, data["code"], exclude_id=node.id)
    if "leader_id" in data:
        await _validate_leader(session, principal, data["leader_id"])
    for key, value in data.items():
        setattr(node, key, value)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        node,
        detail={"fields": sorted(data.keys())},
        meta=meta,
    )
    names = await _leader_names_for(session, [node])
    return _to_read(node, names)


async def update_room(
    session: AsyncSession,
    *,
    principal: Principal,
    room_id: int,
    payload: RoomUpdate,
    meta: dict[str, Any],
) -> OrgRead:
    node = await _get_node(session, room_id, expected_type=DepartmentType.ROOM)
    _ensure_manage_scope(principal, node)
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"] is not None:
        data["code"] = validate_org_code(data["code"])
        await _ensure_code_unique(session, data["code"], exclude_id=node.id)
    if "leader_id" in data:
        await _validate_leader(session, principal, data["leader_id"])
    if "college_id" in data and data["college_id"] is not None:
        college = await _get_node(
            session, data["college_id"], expected_type=DepartmentType.COLLEGE
        )
        _ensure_manage_scope(principal, college)
        node.parent_id = college.id
        data.pop("college_id")
    for key, value in data.items():
        setattr(node, key, value)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        node,
        detail={"fields": sorted(payload.model_dump(exclude_unset=True).keys())},
        meta=meta,
    )
    names = await _leader_names_for(session, [node])
    return _to_read(node, names)


async def delete_organization(
    session: AsyncSession, *, principal: Principal, org_id: int, meta: dict[str, Any]
) -> None:
    node = await _get_node(session, org_id)
    _ensure_manage_scope(principal, node)
    if principal.data_scope == DataScope.COLLEGE and node.type != str(DepartmentType.ROOM):
        raise forbidden("学院管理员只能删除本学院教研室", ErrorCode.DATA_SCOPE_DENIED)
    references = await organization_repository.count_references(session, org_id)
    blocked = {key: value for key, value in references.items() if value > 0}
    if blocked:
        # 2026-10-01：消息里带上明细，避免只报“仍被引用”看不出原因
        labels = {
            "children": "下级组织",
            "users": "人员",
            "archives": "档案",
            "tasks": "任务",
            "requirements": "年度要求",
        }
        detail = "、".join(
            f"{labels.get(key, key)} {value} 个" for key, value in blocked.items()
        )
        raise BusinessError(
            ErrorCode.CONFLICT,
            f"组织仍被引用，无法删除（{detail}）。请先处理这些数据后再删除。",
            409,
            data={"references": references},
        )
    await organization_repository.soft_delete(session, node)
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        node,
        detail={"code": node.code, "name": node.name},
        meta=meta,
    )


async def set_status(
    session: AsyncSession,
    *,
    principal: Principal,
    org_id: int,
    payload: OrgStatusUpdate,
    meta: dict[str, Any],
) -> OrgRead:
    node = await _get_node(session, org_id)
    _ensure_manage_scope(principal, node)
    node.status = payload.status
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        node,
        detail={"status": payload.status},
        meta=meta,
    )
    names = await _leader_names_for(session, [node])
    return _to_read(node, names)


async def set_sort_order(
    session: AsyncSession,
    *,
    principal: Principal,
    org_id: int,
    payload: OrgSortUpdate,
    meta: dict[str, Any],
) -> OrgRead:
    node = await _get_node(session, org_id)
    _ensure_manage_scope(principal, node)
    node.sort_order = payload.sort_order
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        node,
        detail={"sort_order": payload.sort_order},
        meta=meta,
    )
    names = await _leader_names_for(session, [node])
    return _to_read(node, names)


# --------------------------------------------------------------------------- #
# 组织节点岗位（Phase 23 阶段四 4.2b）
# --------------------------------------------------------------------------- #
async def _position_reads(
    session: AsyncSession, department_id: int
) -> list[OrgPositionRead]:
    rows = await organization_repository.list_positions(session, department_id)
    names = await organization_repository.get_usernames(session, [r.user_id for r in rows])
    return [
        OrgPositionRead(
            position=OrgPosition(row.position),
            user_id=row.user_id,
            user_name=names.get(row.user_id),
            is_agent=row.is_agent,
            remark=row.remark,
        )
        for row in rows
    ]


async def get_positions(
    session: AsyncSession, *, principal: Principal, org_id: int
) -> list[OrgPositionRead]:
    node = await _get_node(session, org_id)
    _ensure_read_scope(principal, node)
    return await _position_reads(session, org_id)


async def replace_positions(
    session: AsyncSession,
    *,
    principal: Principal,
    org_id: int,
    payload: OrgPositionsUpdate,
    meta: dict[str, Any],
) -> list[OrgPositionRead]:
    """整体替换组织节点岗位（Phase 23 阶段四 4.2b）。

    声明性元数据；**审核人实际来源仍是 `review_grant`**。同岗位同一用户去重；
    用户须存在且未删除。
    """
    node = await _get_node(session, org_id)
    _ensure_manage_scope(principal, node)

    seen: set[tuple[str, int]] = set()
    for item in payload.items:
        key = (str(item.position), item.user_id)
        if key in seen:
            raise bad_request("同一岗位下用户重复", ErrorCode.INVALID_PARAMETER)
        seen.add(key)
        if await organization_repository.get_user_by_id(session, item.user_id) is None:
            raise bad_request(f"用户不存在：{item.user_id}", ErrorCode.INVALID_PARAMETER)

    await organization_repository.clear_positions(session, org_id)
    for item in payload.items:
        await organization_repository.add_position(
            session,
            department_id=org_id,
            position=str(item.position),
            user_id=item.user_id,
            is_agent=item.is_agent,
            remark=item.remark,
        )
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        node,
        detail={"positions": len(payload.items)},
        meta=meta,
    )
    return await _position_reads(session, org_id)
