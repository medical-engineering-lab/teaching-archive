"""档案栏目服务：栏目树、移动与循环检测、年度要求与负责人。

分层：`API -> Service -> Repository -> Model`。权限码在 API 层校验；本层负责
level 维护、循环检测、空栏目删除引用检查、年度要求解析与数据范围、负责人唯一性。
"""

from __future__ import annotations

from typing import Any, cast

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import ErrorCode, bad_request, conflict, forbidden, not_found
from app.models.category import ArchiveCategory, ArchiveCategoryAnnualRequirement
from app.models.enums import (
    DataScope,
    OperationType,
    RequiredCountMode,
    RequirementScopeType,
)
from app.repositories import (
    audit_repository,
    category_repository,
    organization_repository,
    user_repository,
)
from app.schemas.categories import (
    AnnualRequirementRead,
    AnnualRequirementUpsert,
    CategoryCreate,
    CategoryMove,
    CategoryRead,
    CategorySort,
    CategoryStatus,
    CategoryTreeNode,
    CategoryUpdate,
    EntryMode,
    FormFrequency,
    ResponsibleItem,
    ResponsibleRead,
    ResponsibleUpdate,
)
from app.services import category_template_service

MODULE = "archive_category"
TARGET_TYPE = "archive_category"


# --------------------------------------------------------------------------- #
# 纯函数（可单测）
# --------------------------------------------------------------------------- #
def compute_descendants(root_id: int, id_parent_pairs: list[tuple[int, int | None]]) -> set[int]:
    """返回 root 的全部后代 id（不含自身）。"""
    children_map: dict[int, list[int]] = {}
    for node_id, parent_id in id_parent_pairs:
        if parent_id is not None:
            children_map.setdefault(parent_id, []).append(node_id)
    descendants: set[int] = set()
    stack = list(children_map.get(root_id, []))
    while stack:
        current = stack.pop()
        if current in descendants:
            continue
        descendants.add(current)
        stack.extend(children_map.get(current, []))
    return descendants


def resolve_requirement(
    requirements: list[Any], *, college_id: int | None, department_id: int | None
) -> Any | None:
    """按 DEPARTMENT > COLLEGE > GLOBAL 解析最具体的年度要求。"""
    best: Any | None = None
    for req in requirements:
        scope = str(req.scope_type)
        if scope == "DEPARTMENT":
            if department_id is not None and req.department_id == department_id:
                return req
        elif scope == "COLLEGE":
            if (
                college_id is not None
                and req.college_id == college_id
                and (best is None or str(best.scope_type) == "GLOBAL")
            ):
                best = req
        elif scope == "GLOBAL" and best is None:
            best = req
    return best


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #
def _to_read(category: ArchiveCategory) -> CategoryRead:
    return CategoryRead(
        id=category.id,
        parent_id=category.parent_id,
        name=category.name,
        code=category.code,
        description=category.description,
        level=category.level,
        required=category.required,
        annual_required=category.annual_required,
        # DB CHECK 保证取值合法（annual/semester/on_change/first/na）
        form_frequency=cast(FormFrequency, category.form_frequency),
        allowed_extensions=category.allowed_extensions,
        entry_mode=cast(EntryMode, category.entry_mode),
        needs_evidence=bool(category.needs_evidence),
        status=category.status,
        sort_order=category.sort_order,
    )


def _require_read(
    requirement: ArchiveCategoryAnnualRequirement, dept_names: dict[int, str]
) -> AnnualRequirementRead:
    return AnnualRequirementRead(
        id=requirement.id,
        category_id=requirement.category_id,
        year=requirement.year,
        scope_type=RequirementScopeType(requirement.scope_type),
        college_id=requirement.college_id,
        college_name=dept_names.get(requirement.college_id) if requirement.college_id else None,
        department_id=requirement.department_id,
        department_name=(
            dept_names.get(requirement.department_id) if requirement.department_id else None
        ),
        required=requirement.required,
        required_count_mode=RequiredCountMode(requirement.required_count_mode),
        required_count=requirement.required_count,
        deadline=requirement.deadline,
        allowed_extensions=requirement.allowed_extensions,
        status=requirement.status,
    )


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation_type: OperationType,
    category: ArchiveCategory,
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
        target_id=category.id,
        target_name=category.name,
        detail=detail,
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


async def _get_category(session: AsyncSession, category_id: int) -> ArchiveCategory:
    category = await category_repository.get_by_id(session, category_id)
    if category is None:
        raise not_found("栏目不存在", ErrorCode.CATEGORY_NOT_FOUND)
    return category


async def _ensure_code_unique(
    session: AsyncSession, code: str, *, exclude_id: int | None = None
) -> None:
    if await category_repository.get_by_code(session, code, exclude_id=exclude_id) is not None:
        raise conflict("栏目编码已存在", ErrorCode.DUPLICATE_KEY)


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
async def list_flat(
    session: AsyncSession,
    *,
    parent_id: int | None = None,
    roots_only: bool = False,
    status: int | None = None,
    keyword: str | None = None,
) -> list[CategoryRead]:
    items = await category_repository.list_categories(
        session, parent_id=parent_id, roots_only=roots_only, status=status, keyword=keyword
    )
    return [_to_read(item) for item in items]


async def get_category(session: AsyncSession, *, category_id: int) -> CategoryRead:
    category = await _get_category(session, category_id)
    return _to_read(category)


async def get_by_code(session: AsyncSession, code: str) -> ArchiveCategory | None:
    """按栏目编码取一行（模板下载要拿栏目名做文件名）。"""
    return await category_repository.get_by_code(session, code.strip().upper())


async def build_tree(session: AsyncSession) -> list[CategoryTreeNode]:
    items = await category_repository.list_all(session)
    # 2026-11-19：模板文件在磁盘上（`backend/templates/category/<code>.docx`），
    # 每次建树读一次目录即可 —— 80 个文件，比给归档表加一列「有没有模板」更省。
    template_codes = category_template_service.available_codes()
    nodes: dict[int, CategoryTreeNode] = {
        c.id: CategoryTreeNode(
            id=c.id,
            name=c.name,
            code=c.code,
            level=c.level,
            required=c.required,
            annual_required=c.annual_required,
            form_frequency=cast(FormFrequency, c.form_frequency),
            entry_mode=cast(EntryMode, c.entry_mode),
            needs_evidence=bool(c.needs_evidence),
            has_template=c.code.upper() in template_codes,
            status=c.status,
            sort_order=c.sort_order,
            children=[],
        )
        for c in items
    }
    roots: list[CategoryTreeNode] = []
    for c in items:
        node = nodes[c.id]
        if c.parent_id and c.parent_id in nodes:
            nodes[c.parent_id].children.append(node)
        else:
            roots.append(node)
    return roots


# --------------------------------------------------------------------------- #
# 写入
# --------------------------------------------------------------------------- #
async def create_category(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: CategoryCreate,
    meta: dict[str, Any],
) -> CategoryRead:
    await _ensure_code_unique(session, payload.code)
    level = 1
    if payload.parent_id is not None:
        parent = await _get_category(session, payload.parent_id)
        level = parent.level + 1
    category = await category_repository.create(
        session,
        parent_id=payload.parent_id,
        name=payload.name,
        code=payload.code,
        description=payload.description,
        level=level,
        required=payload.required,
        annual_required=payload.annual_required,
        form_frequency=payload.form_frequency,
        allowed_extensions=payload.allowed_extensions,
        entry_mode=payload.entry_mode,
        needs_evidence=payload.needs_evidence,
        status=1,
        sort_order=0,
    )
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        category,
        detail={"code": category.code, "level": level},
        meta=meta,
    )
    return _to_read(category)


async def update_category(
    session: AsyncSession,
    *,
    principal: Principal,
    category_id: int,
    payload: CategoryUpdate,
    meta: dict[str, Any],
) -> CategoryRead:
    category = await _get_category(session, category_id)
    data = payload.model_dump(exclude_unset=True)
    if "code" in data and data["code"] is not None:
        await _ensure_code_unique(session, data["code"], exclude_id=category.id)
    for key, value in data.items():
        setattr(category, key, value)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        category,
        detail={"fields": sorted(data.keys())},
        meta=meta,
    )
    return _to_read(category)


async def move_category(
    session: AsyncSession,
    *,
    principal: Principal,
    category_id: int,
    payload: CategoryMove,
    meta: dict[str, Any],
) -> CategoryRead:
    category = await _get_category(session, category_id)
    new_parent_id = payload.parent_id
    if new_parent_id is not None:
        if new_parent_id == category.id:
            raise bad_request("不能将栏目移动到自身", ErrorCode.INVALID_PARAMETER)
        pairs = await category_repository.list_id_parent(session)
        if new_parent_id in compute_descendants(category.id, pairs):
            raise bad_request("不能将栏目移动到其后代节点下", ErrorCode.INVALID_PARAMETER)
        parent = await _get_category(session, new_parent_id)
        new_level = parent.level + 1
    else:
        new_level = 1

    category.parent_id = new_parent_id
    category.level = new_level
    await session.flush()

    # 递归更新后代 level
    all_items = await category_repository.list_all(session)
    by_id = {c.id: c for c in all_items}
    children_map: dict[int, list[int]] = {}
    for c in all_items:
        if c.parent_id is not None:
            children_map.setdefault(c.parent_id, []).append(c.id)
    stack = [(category.id, new_level)]
    while stack:
        node_id, node_level = stack.pop()
        for child_id in children_map.get(node_id, []):
            child = by_id.get(child_id)
            if child is not None:
                child.level = node_level + 1
                stack.append((child_id, child.level))
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        category,
        detail={"moved_to": new_parent_id, "level": new_level},
        meta=meta,
    )
    return _to_read(category)


async def set_sort(
    session: AsyncSession,
    *,
    principal: Principal,
    category_id: int,
    payload: CategorySort,
    meta: dict[str, Any],
) -> CategoryRead:
    category = await _get_category(session, category_id)
    category.sort_order = payload.sort_order
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        category,
        detail={"sort_order": payload.sort_order},
        meta=meta,
    )
    return _to_read(category)


async def set_status(
    session: AsyncSession,
    *,
    principal: Principal,
    category_id: int,
    payload: CategoryStatus,
    meta: dict[str, Any],
) -> CategoryRead:
    category = await _get_category(session, category_id)
    category.status = payload.status
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        category,
        detail={"status": payload.status},
        meta=meta,
    )
    return _to_read(category)


async def delete_category(
    session: AsyncSession, *, principal: Principal, category_id: int, meta: dict[str, Any]
) -> None:
    category = await _get_category(session, category_id)
    refs = await category_repository.count_references(session, category_id)
    blocked = {k: v for k, v in refs.items() if v > 0}
    if blocked:
        from app.core.errors import BusinessError

        raise BusinessError(
            ErrorCode.CONFLICT,
            "栏目仍被引用，无法删除",
            409,
            data={"references": refs},
        )
    await category_repository.soft_delete(session, category)
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        category,
        detail={"code": category.code},
        meta=meta,
    )


# --------------------------------------------------------------------------- #
# 负责人
# --------------------------------------------------------------------------- #
async def _validate_responsible_users(
    session: AsyncSession, principal: Principal, items: list[ResponsibleItem]
) -> None:
    primaries = [item for item in items if item.is_primary]
    if len(primaries) > 1:
        raise bad_request("一个栏目最多一个主负责人", ErrorCode.INVALID_PARAMETER)
    for item in items:
        user = await user_repository.get_by_id(session, item.user_id)
        if user is None:
            raise bad_request("负责人不存在", ErrorCode.USER_NOT_FOUND)
        if user.status != 1:
            raise bad_request("负责人已被禁用", ErrorCode.RESOURCE_DISABLED)
        if principal.data_scope == DataScope.ALL:
            continue
        if principal.data_scope == DataScope.COLLEGE and user.college_id == principal.college_id:
            continue
        if (
            principal.data_scope == DataScope.DEPARTMENT
            and user.department_id == principal.department_id
        ):
            continue
        raise forbidden("负责人超出数据范围", ErrorCode.DATA_SCOPE_DENIED)


async def list_responsibles(
    session: AsyncSession, *, category_id: int
) -> list[ResponsibleRead]:
    await _get_category(session, category_id)
    records = await category_repository.list_responsibles(session, category_id)
    labels = await user_repository.user_labels(session, [r.user_id for r in records])
    return [
        ResponsibleRead(
            id=r.id,
            user_id=r.user_id,
            username=labels.get(r.user_id, (None, None))[0],
            real_name=labels.get(r.user_id, (None, None))[1],
            is_primary=r.is_primary,
            start_date=r.start_date,
            end_date=r.end_date,
        )
        for r in records
    ]


async def replace_responsibles(
    session: AsyncSession,
    *,
    principal: Principal,
    category_id: int,
    payload: ResponsibleUpdate,
    meta: dict[str, Any],
) -> list[ResponsibleRead]:
    category = await _get_category(session, category_id)
    await _validate_responsible_users(session, principal, payload.responsibles)
    items = [
        {
            "user_id": item.user_id,
            "is_primary": item.is_primary,
            "start_date": item.start_date,
            "end_date": item.end_date,
        }
        for item in payload.responsibles
    ]
    await category_repository.replace_responsibles(session, category_id, items)
    await _audit(
        session,
        principal,
        OperationType.ASSIGN,
        category,
        detail={"responsibles": len(items)},
        meta=meta,
    )
    return await list_responsibles(session, category_id=category_id)


# --------------------------------------------------------------------------- #
# 年度要求
# --------------------------------------------------------------------------- #
async def list_requirements(
    session: AsyncSession, *, category_id: int, year: int | None = None
) -> list[AnnualRequirementRead]:
    await _get_category(session, category_id)
    records = await category_repository.list_requirements(session, category_id, year=year)
    dept_names = await user_repository.names_for_departments(
        session,
        [
            i
            for r in records
            for i in (r.college_id or 0, r.department_id or 0)
        ],
    )
    return [_require_read(r, dept_names) for r in records]


async def _validate_requirement(
    session: AsyncSession,
    principal: Principal,
    category_id: int,
    year: int,
    payload: AnnualRequirementUpsert,
) -> None:
    scope = payload.scope_type
    college_id = payload.college_id
    department_id = payload.department_id
    # 字段一致性（与数据库 CHECK 对齐）
    if scope == RequirementScopeType.GLOBAL:
        if college_id is not None or department_id is not None:
            raise bad_request("全局要求不能指定学院或教研室", ErrorCode.INVALID_PARAMETER)
    elif scope == RequirementScopeType.COLLEGE:
        if college_id is None or department_id is not None:
            raise bad_request("学院要求必须且只能指定学院", ErrorCode.INVALID_PARAMETER)
    else:
        if college_id is None or department_id is None:
            raise bad_request("教研室要求必须指定学院与教研室", ErrorCode.INVALID_PARAMETER)
        room = await organization_repository.get_by_id(session, department_id)
        if room is None or room.parent_id != college_id:
            raise bad_request("教研室不属于所选学院", ErrorCode.INVALID_PARAMETER)

    if principal.is_super:
        return
    if principal.data_scope == DataScope.COLLEGE:
        if scope == RequirementScopeType.GLOBAL:
            raise forbidden("学院管理员不能配置全局要求", ErrorCode.DATA_SCOPE_DENIED)
        if college_id != principal.college_id:
            raise forbidden("学院超出数据范围", ErrorCode.DATA_SCOPE_DENIED)
        return
    if principal.data_scope == DataScope.DEPARTMENT:
        if scope != RequirementScopeType.DEPARTMENT or department_id != principal.department_id:
            raise forbidden("教研室管理员只能配置本教研室要求", ErrorCode.DATA_SCOPE_DENIED)
        return
    raise forbidden("无权配置年度要求", ErrorCode.PERMISSION_DENIED)


async def upsert_requirement(
    session: AsyncSession,
    *,
    principal: Principal,
    category_id: int,
    year: int,
    payload: AnnualRequirementUpsert,
    meta: dict[str, Any],
) -> AnnualRequirementRead:
    if not (2000 <= year <= 2100):
        raise bad_request("学年起始年超出范围", ErrorCode.INVALID_PARAMETER)
    category = await _get_category(session, category_id)
    await _validate_requirement(session, principal, category_id, year, payload)

    record = await category_repository.get_requirement(
        session,
        category_id=category_id,
        year=year,
        scope_type=payload.scope_type.value,
        college_id=payload.college_id,
        department_id=payload.department_id,
    )
    if record is None:
        record = await category_repository.create_requirement(
            session,
            category_id=category_id,
            year=year,
            scope_type=payload.scope_type.value,
            college_id=payload.college_id,
            department_id=payload.department_id,
            required=payload.required,
            required_count_mode=payload.required_count_mode.value,
            required_count=payload.required_count,
            deadline=payload.deadline,
            allowed_extensions=payload.allowed_extensions,
            status=payload.status,
        )
    else:
        record.required = payload.required
        record.required_count_mode = payload.required_count_mode.value
        record.required_count = payload.required_count
        record.deadline = payload.deadline
        record.allowed_extensions = payload.allowed_extensions
        record.status = payload.status
        await session.flush()

    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        category,
        detail={"year": year, "scope_type": payload.scope_type.value},
        meta=meta,
    )
    dept_names = await user_repository.names_for_departments(
        session, [record.college_id or 0, record.department_id or 0]
    )
    return _require_read(record, dept_names)
