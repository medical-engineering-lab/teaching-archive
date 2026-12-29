"""人员服务：CRUD、启停、角色分配、重置密码与 Excel 导入/导出。

分层：`API -> Service -> Repository -> Model`。权限码在 API 层校验；本层负责数据范围、
组织归属、唯一性、角色分配越权、导入行级错误与操作日志。所有写操作在同一事务内完成。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from enum import Enum
from io import BytesIO
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet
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
from app.core.security import hash_password
from app.models.department import Department
from app.models.enums import DataScope, DepartmentType, Gender, OperationType
from app.models.user import Role, User
from app.repositories import (
    archive_repository,
    audit_repository,
    identity_repository,
    organization_repository,
    review_grant_repository,
    role_repository,
    task_repository,
    user_repository,
)
from app.schemas.users import (
    EffectiveGrantRead,
    EffectivePermissionRead,
    EffectivePermissionsRead,
    EffectiveScopeRead,
    PasswordResetRequest,
    ResolvedDataScopeRead,
    RoleBrief,
    UserCreate,
    UserImportError,
    UserImportPreviewRow,
    UserImportResult,
    UserRead,
    UserRolesUpdate,
    UserScopeRead,
    UserScopesUpdate,
    UserStatusUpdate,
    UserUpdate,
)
from app.services import system_config_service

MODULE = "user"
TARGET_TYPE = "user"
SUPER_ROLE = "SUPER_ADMIN"

#: 内置角色的管理等级。写操作只允许“严格管理更低等级”的人员；同级/更高级一律拒绝。
#: 自定义角色不在表内，仍回退到原有“权限集合子集”判断。
ROLE_MANAGE_RANK: dict[str, int] = {
    SUPER_ROLE: 100,
    "COLLEGE_ADMIN": 80,
    # Phase 346：档案检查取 70（**高于教研室管理员 60**）。
    # 它本身没有人员管理权限，但数据范围是 COLLEGE —— 若降级到 60 以下，
    # 教研室主任就能把「档案检查」授给自己教研室的人，等于绕过学院管理员把
    # 一个教师账号的可见范围放大到全院，属于提权。分级到 70 后只有
    # 学院管理员（80）与超管（100）能授予。
    "ARCHIVE_INSPECTOR": 70,
    "DEPARTMENT_ADMIN": 60,
    "TEACHER": 10,
}

#: 导出列（Phase 186）—— 不再是一张固定的 12 列大表，而是**按数据范围**给列。
#:
#: 为什么删掉那 5 列（性别 / 手机号 / 邮箱 / 职称 / 职务）：线上 11 名有效人员实测
#: 这 5 列**全是空值**（性别恒为 `UNKNOWN`），导出文件里只是干扰项；字段本身仍在库里，
#: 只是不放进清单。教研管理员看不到别的教研室，学院/教研室是常量，所以也不给「归属」。
EXPORT_COLUMNS_DEPARTMENT: tuple[str, ...] = ("工号", "姓名", "用户名", "角色", "状态")
EXPORT_COLUMNS_ORG: tuple[str, ...] = ("工号", "姓名", "用户名", "归属", "角色", "状态")

#: 列宽（字符单位）：按内容长度定的固定值，不开自动列宽 —— 自动列宽依赖字体度量，
#: 服务端算不准，导出的文件在不同机器上会一列宽一列窄。
EXPORT_COLUMN_WIDTHS: dict[str, int] = {
    "工号": 16,
    "姓名": 12,
    "用户名": 18,
    "归属": 30,
    "角色": 16,
    "状态": 10,
}

#: 空值的显示：**不要留空单元格**（空单元格和「值为空字符串」在 Excel 里看不出区别，
#: 核对的人会以为是导出漏了）。
EXPORT_EMPTY = "—"
#: 多角色连接符（与列表页、导入预览的「归属/角色」列保持一致）
EXPORT_ROLE_SEPARATOR = "、"
IMPORT_HEADERS = [
    "工号",
    "姓名",
    "用户名",
    "性别",
    "手机号",
    "邮箱",
    "职称",
    "职务",
    "学院编码",
    "教研室编码",
    "角色编码",
]
#: Phase 179：教研管理员的精简模板 —— 学院 / 教研室 / 角色由操作者身份决定，只填三列。
#: **旧 11 列模板继续可用**，解析器两种表头都认（后端兼容是硬要求）。
SLIM_IMPORT_HEADERS = ["工号", "姓名", "用户名"]
#: Phase 181：学院 / 超管的「可读名称」模板 —— 组织与角色一个都不丢，只是把编码换成下拉选。
#: **不是把 11 列删成 5 列**：11 列模板与 `IMPORT_HEADERS` 原样保留。
ORG_IMPORT_HEADERS = ["工号", "姓名", "用户名", "归属", "角色"]

#: 下拉有效期覆盖的行数上限（够填，不会把 sheet 撑大）。
_DROPDOWN_MAX_ROW = 500
#: 校验预览最多回传多少行（再多就只回错误明细，避免响应膨胀）。
_IMPORT_PREVIEW_LIMIT = 200


class ImportLayout(str, Enum):
    """导入文件用的是完整模板、精简模板，还是「可读名称」模板（决定校验分支与默认值）。"""

    FULL = "FULL"
    SLIM = "SLIM"
    #: Phase 181：5 列（工号/姓名/用户名/归属/角色）。
    ORG_AWARE = "ORG_AWARE"
_GENDER_TEXT = {
    "男": Gender.MALE.value,
    "女": Gender.FEMALE.value,
    "未知": Gender.UNKNOWN.value,
    "MALE": Gender.MALE.value,
    "FEMALE": Gender.FEMALE.value,
    "UNKNOWN": Gender.UNKNOWN.value,
}


# --------------------------------------------------------------------------- #
# 数据范围
# --------------------------------------------------------------------------- #
def user_scope_filter(principal: Principal) -> dict[str, Any]:
    """人员列表/导出的数据范围过滤参数（默认范围 + 数据扩充只读范围）。"""
    if principal.data_scope == DataScope.ALL:
        return {}
    default_ids: list[int] = []
    if principal.data_scope == DataScope.COLLEGE and principal.college_id:
        default_ids.append(principal.college_id)
    elif principal.data_scope == DataScope.DEPARTMENT and principal.department_id:
        default_ids.append(principal.department_id)
    elif principal.has_permission("user:view") and principal.department_id is not None:
        default_ids.append(principal.department_id)
    else:
        return {"user_id": principal.user_id}

    ids = list(dict.fromkeys([*default_ids, *principal.scope_exception_org_ids]))
    return {"scope_org_ids": ids} if ids else {"user_id": -1}


def _ensure_user_manage_scope(principal: Principal, user: User) -> None:
    """写操作只认**默认范围**；数据扩充是只读，不能修改扩充组织内人员。"""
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
    raise forbidden("超出数据范围，无法操作该人员", ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 装配
# --------------------------------------------------------------------------- #
def _role_briefs(roles: list[Role]) -> list[RoleBrief]:
    return [RoleBrief(id=r.id, code=r.code, name=r.name) for r in roles]


def _to_read(user: User, roles: list[Role], dept_names: dict[int, str]) -> UserRead:
    return UserRead(
        id=user.id,
        username=user.username,
        employee_no=user.employee_no,
        real_name=user.real_name,
        gender=Gender(user.gender),
        phone=user.phone,
        email=user.email,
        title=user.title,
        position=user.position,
        college_id=user.college_id,
        college_name=dept_names.get(user.college_id) if user.college_id else None,
        department_id=user.department_id,
        department_name=dept_names.get(user.department_id) if user.department_id else None,
        status=user.status,
        must_change_password=user.must_change_password,
        last_login_at=user.last_login_at,
        roles=_role_briefs(roles),
    )


async def _read_one(session: AsyncSession, user: User) -> UserRead:
    roles_map = await user_repository.roles_for_users(session, [user.id])
    names = await user_repository.names_for_departments(
        session, [user.college_id or 0, user.department_id or 0]
    )
    return _to_read(user, roles_map.get(user.id, []), names)


_ORG_ACTION_BY_OPERATION = {
    str(OperationType.CREATE): "created",
    str(OperationType.UPDATE): "updated",
    str(OperationType.DELETE): "deleted",
}


async def _emit_users_org_changed(
    session: AsyncSession,
    *,
    department_id: int | None,
    action: str,
    entity_id: int | None = None,
) -> None:
    """按「组织 id」推 `org-users` 信号（人员单条变更 / 批量导入共用）。

    学院节点 → 本院；教研室节点 → 同时带 `college_id`（本院管理员）与 `department_id`
    （本室管理员）。查不到组织节点或没有组织（如超管）时静默跳过。
    只推「哪个组织的人变了」，不带姓名与角色明细。
    """
    if not department_id:
        return
    node: Any = None
    try:
        node = await session.get(Department, int(department_id))
    except Exception:  # noqa: BLE001 - 埋点失败不影响业务
        node = None
    if node is None:
        return
    is_college = str(node.type) == str(DepartmentType.COLLEGE)
    queue_event(
        session,
        topic="org-users",
        action=action,
        entity="user",
        entity_id=entity_id,
        college_id=node.id if is_college else node.parent_id,
        department_id=None if is_college else node.id,
    )


async def _emit_users_changed(
    session: AsyncSession, *, user: User, action: str
) -> None:
    """人员变更信号（Phase 60 / P2-2）：按该用户所属组织播。"""
    await _emit_users_org_changed(
        session,
        department_id=getattr(user, "department_id", None),
        action=action,
        entity_id=getattr(user, "id", None),
    )


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation_type: OperationType,
    user: User,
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
        target_id=user.id,
        target_name=user.real_name,
        detail=detail,
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )
    # 人员增删改/角色/数据范围都经过这里 → 一处埋点覆盖（Phase 60 / P2-2）
    await _emit_users_changed(
        session,
        user=user,
        action=_ORG_ACTION_BY_OPERATION.get(str(operation_type), "updated"),
    )


# --------------------------------------------------------------------------- #
# 校验
# --------------------------------------------------------------------------- #
async def _validate_org_assignment(
    session: AsyncSession, principal: Principal, college_id: int | None, department_id: int | None
) -> None:
    """校验学院/教研室存在、类型正确、层级一致，并落在操作者数据范围内。"""
    college: Department | None = None
    if college_id is not None:
        college = await organization_repository.get_by_id(session, college_id)
        if college is None or college.type != str(DepartmentType.COLLEGE):
            raise bad_request("学院不存在或类型不正确", ErrorCode.INVALID_PARAMETER)
    if department_id is not None:
        room = await organization_repository.get_by_id(session, department_id)
        if room is None or room.type != str(DepartmentType.ROOM):
            raise bad_request("教研室不存在或类型不正确", ErrorCode.INVALID_PARAMETER)
        if college_id is None:
            raise bad_request("指定教研室时必须同时指定学院", ErrorCode.INVALID_PARAMETER)
        if room.parent_id != college_id:
            raise bad_request("教研室不属于所选学院", ErrorCode.INVALID_PARAMETER)
    # 数据范围：组织必须落在操作者范围内
    if principal.data_scope == DataScope.ALL:
        return
    if principal.data_scope == DataScope.COLLEGE:
        if college_id is not None and college_id != principal.college_id:
            raise forbidden("学院超出数据范围", ErrorCode.DATA_SCOPE_DENIED)
    elif principal.data_scope == DataScope.DEPARTMENT:
        if principal.department_id is None or department_id != principal.department_id:
            raise forbidden("教研室超出数据范围", ErrorCode.DATA_SCOPE_DENIED)
        if college_id != principal.college_id:
            raise forbidden("学院超出数据范围", ErrorCode.DATA_SCOPE_DENIED)


def _check_role_assignment(principal: Principal, roles: list[Role]) -> None:
    """角色分配越权判定（纯函数，便于单测）。

    - 超管：不限。
    - 学院管理员：可分配权限范围内的非超管角色。
    - 教研室管理员：仅可授予 TEACHER。
    - 其他（SELF）：无权分配。
    """
    codes = {r.code for r in roles}
    if principal.is_super:
        return
    if SUPER_ROLE in codes:
        raise forbidden("不能授予超级管理员角色", ErrorCode.PERMISSION_DENIED)
    if principal.data_scope == DataScope.COLLEGE:
        return
    if principal.data_scope == DataScope.DEPARTMENT:
        if codes - {"TEACHER"}:
            raise forbidden("教研室管理员只能授予教师角色", ErrorCode.PERMISSION_DENIED)
        return
    raise forbidden("无权分配角色", ErrorCode.PERMISSION_DENIED)


async def _ensure_assignable(
    session: AsyncSession, principal: Principal, roles: list[Role]
) -> None:
    """操作者能否分配这些角色（Phase 23 阶段四 4.1）。

    ① 角色码规则（`_check_role_assignment`，行为不变）；② 权限集合子集检查
    （防自定义角色越权：非超管只能授予权限 ⊆ 自己权限集合的角色）。
    """
    _check_role_assignment(principal, roles)
    if principal.is_super:
        return
    own = set(principal.permissions)
    # Phase 308（2026-12-04 用户口径「需要各院系管理员改角色的权限」）：
    # 内置角色按**等级**判断 —— 能授予比自己低一级的（学院管理员 → 教研室管理员 / 教师），
    # 不再用"权限必须是我子集"卡住：教研室管理员有几个职责专属权限
    # （`maintenance:assign` / `maintenance:configure` / `archive:amend` …）学院管理员没有，
    # 子集校验会把正常授权误判成越权。
    principal_rank = max(
        (ROLE_MANAGE_RANK[code] for code in set(principal.roles) if code in ROLE_MANAGE_RANK),
        default=None,
    )
    for role in roles:
        # 2026-10-05：最低权限角色（TEACHER）是**基线角色** —— 上级管理员
        # 本就应该能给自己管理下的人建教师账号，不应因个别码（如 notification:view）不在自己集合里而被拦。
        if str(role.code) == "TEACHER":
            continue
        target_rank = ROLE_MANAGE_RANK.get(str(role.code))
        if principal_rank is not None and target_rank is not None:
            if target_rank >= principal_rank:
                # 平级/更高级内置角色一律不给（防平级提权：学院管理员不能互相授「学院管理员」）
                raise forbidden(
                    "不能授予同级或更高权限的角色", ErrorCode.PERMISSION_DENIED
                )
            continue
        for permission in await role_repository.permissions_for_role(session, role.id):
            if permission.code not in own:
                raise forbidden("不能授予超出自己权限范围的角色", ErrorCode.PERMISSION_DENIED)


async def _assignable_role_ids(
    session: AsyncSession, principal: Principal, roles: list[Role]
) -> set[int] | None:
    """导入用：把「操作者能分配哪些角色」预先算成集合（Phase 179 §3.4）。

    **复用 `_ensure_assignable()` 本体**，不另写一份规则 —— 它同时覆盖
    ① `_check_role_assignment` 的角色码规则；② 自定义角色的权限子集检查。

    返回 `None` = 不限制（超管）。其余情况返回「通过校验的角色 id 集合」，
    由 `validate_import_row()` 逐行做集合判断，从而把越权做成**行级错误**
    （校验预览即可标红，不会「预览通过、确认导入才炸」）。
    """
    if principal.is_super:
        return None
    principal_rank = max(
        (ROLE_MANAGE_RANK[code] for code in set(principal.roles) if code in ROLE_MANAGE_RANK),
        default=None,
    )
    allowed: set[int] = set()
    for role in roles:
        target_rank = ROLE_MANAGE_RANK.get(str(role.code))
        # 导入模板与正常人员管理采用同一等级边界：不能授予同级 / 更高级内置角色。
        # 自定义角色没有固定等级，继续走下面的权限子集校验。
        if principal_rank is not None and target_rank is not None and target_rank >= principal_rank:
            continue
        try:
            await _ensure_assignable(session, principal, [role])
        except BusinessError:
            # 只吞业务性拒绝；DB 等异常必须继续上抛，不能被误判成「不可分配」。
            continue
        allowed.add(int(role.id))
    return allowed


#: 公开别名：模板下载端点需要「可分配角色」来生成下拉，不该 import 私有名。
assignable_role_ids_for = _assignable_role_ids


async def _user_roles(session: AsyncSession, user: User) -> list[Role]:
    roles_map = await user_repository.roles_for_users(session, [user.id])
    return roles_map.get(user.id, [])


async def _ensure_not_higher_privilege(
    session: AsyncSession, principal: Principal, user: User
) -> None:
    """不能操作权限高于自己的人员（含不能操作超级管理员）；超管豁免。

    判定用**权限集合**（同权限的平级可互管），与角色码规则解耦。
    """
    if principal.is_super:
        return
    roles = await _user_roles(session, user)
    target_codes = {str(role.code) for role in roles}
    if SUPER_ROLE in target_codes:
        raise forbidden("不能操作超级管理员", ErrorCode.PERMISSION_DENIED)

    # 内置角色按明确等级判断。不能继续用“目标权限 ⊆ 操作者权限”：
    # 普通教师持有 notification:view，而学院/教研室管理员不一定持有，
    # 那会把正常教师误判成“权限更高”，导致本院成员无法编辑/删除/重置密码。
    principal_rank = max(
        (ROLE_MANAGE_RANK[code] for code in set(principal.roles) if code in ROLE_MANAGE_RANK),
        default=None,
    )
    target_rank = max(
        (ROLE_MANAGE_RANK[code] for code in target_codes if code in ROLE_MANAGE_RANK),
        default=None,
    )
    if principal_rank is not None and target_codes and target_codes <= ROLE_MANAGE_RANK.keys():
        if target_rank is None or target_rank >= principal_rank:
            raise forbidden("不能操作同级或更高级权限的人员", ErrorCode.PERMISSION_DENIED)
        return

    # 自定义角色没有固定层级，保守回退到权限集合子集判断。
    own = set(principal.permissions)
    for role in roles:
        for permission in await role_repository.permissions_for_role(session, role.id):
            if permission.code not in own:
                raise forbidden("不能操作权限高于自己的人员", ErrorCode.PERMISSION_DENIED)


async def _validate_roles(
    session: AsyncSession, principal: Principal, role_ids: list[int]
) -> list[Role]:
    """校验角色存在且不越权分配。"""
    roles = await role_repository.list_roles_by_ids(session, role_ids)
    if len({r.id for r in roles}) != len(set(role_ids)):
        raise bad_request("存在无效角色", ErrorCode.INVALID_PARAMETER)
    await _ensure_assignable(session, principal, roles)
    return roles


async def _get_user(session: AsyncSession, user_id: int) -> User:
    user = await user_repository.get_by_id(session, user_id)
    if user is None:
        raise not_found("人员不存在", ErrorCode.USER_NOT_FOUND)
    return user


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
async def list_users(
    session: AsyncSession,
    *,
    principal: Principal,
    keyword: str | None = None,
    status: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    role_id: int | None = None,
    role_code: str | None = None,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "id",
    sort_order: str = "asc",
) -> tuple[list[UserRead], int]:
    scope = user_scope_filter(principal)
    # 显式组织筛选与数据范围取交集：范围外的筛选结果为空。
    if college_id is not None and "college_id" in scope and scope["college_id"] != college_id:
        return [], 0
    if department_id is not None and "department_id" in scope and scope["department_id"] != department_id:
        return [], 0
    filters: dict[str, Any] = dict(scope)
    if college_id is not None:
        filters["college_id"] = college_id
    if department_id is not None:
        filters["department_id"] = department_id
    items, total = await user_repository.list_users(
        session,
        keyword=keyword,
        status=status,
        role_id=role_id,
        role_code=role_code,
        page=page,
        page_size=page_size,
        sort_by=sort_by,
        sort_order=sort_order,
        **filters,
    )
    roles_map = await user_repository.roles_for_users(session, [u.id for u in items])
    names = await user_repository.names_for_departments(
        session,
        [i for u in items for i in (u.college_id or 0, u.department_id or 0)],
    )
    reads = [_to_read(u, roles_map.get(u.id, []), names) for u in items]
    return reads, total


async def get_user(session: AsyncSession, *, principal: Principal, user_id: int) -> UserRead:
    user = await _get_user(session, user_id)
    scope = user_scope_filter(principal)
    if scope and not _user_matches_scope(user, scope):
        raise forbidden("超出数据范围，无法查看该人员", ErrorCode.DATA_SCOPE_DENIED)
    return await _read_one(session, user)


def _user_matches_scope(user: User, scope: dict[str, Any]) -> bool:
    if "scope_org_ids" in scope:
        ids = scope["scope_org_ids"]
        return user.college_id in ids or user.department_id in ids
    if "college_id" in scope:
        return user.college_id == scope["college_id"]
    if "department_id" in scope:
        return user.department_id == scope["department_id"]
    if "user_id" in scope:
        return user.id == scope["user_id"]
    return True


# --------------------------------------------------------------------------- #
# 写入
# --------------------------------------------------------------------------- #
async def create_user(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: UserCreate,
    meta: dict[str, Any],
) -> UserRead:
    if await user_repository.get_active_by_username(session, payload.username) is not None:
        raise conflict("用户名已存在", ErrorCode.DUPLICATE_KEY)
    if await user_repository.get_active_by_employee_no(session, payload.employee_no) is not None:
        raise conflict("工号已存在", ErrorCode.DUPLICATE_KEY)
    await _validate_org_assignment(
        session, principal, payload.college_id, payload.department_id
    )
    role_ids = list(payload.role_ids)
    # 2026-10-05（需求）：学院 / 教研室管理员新建人员默认授予**教师角色**
    # （不再只有教研室路径；超管保持不自动默认，避免误建高权账号）。
    if not role_ids and not principal.is_super:
        teacher_role = await role_repository.get_by_code(session, "TEACHER")
        if teacher_role is not None:
            role_ids = [teacher_role.id]
    await _validate_roles(session, principal, role_ids)
    min_length = await system_config_service.password_min_length(session)
    raw_password = (payload.password or "").strip()
    if raw_password and len(raw_password) < min_length:
        raise bad_request(
            f"初始密码长度不能少于 {min_length} 位", ErrorCode.INVALID_PARAMETER
        )

    user = await user_repository.create_user(
        session,
        username=payload.username,
        employee_no=payload.employee_no,
        real_name=payload.real_name,
        gender=payload.gender.value,
        phone=payload.phone,
        email=payload.email,
        title=payload.title,
        position=payload.position,
        college_id=payload.college_id,
        department_id=payload.department_id,
        password_hash=hash_password(raw_password or "123456"),
        status=1,
        must_change_password=True,
    )
    if role_ids:
        await user_repository.set_roles(session, user.id, role_ids)
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        user,
        detail={"username": user.username, "employee_no": user.employee_no},
        meta=meta,
    )
    return await _read_one(session, user)


async def _is_college_level_user(session: AsyncSession, user: User) -> bool:
    """该用户是否为**学院级职责**（学院管理员 / 超管）——这类人不挂教研室。"""
    roles = await _user_roles(session, user)
    return any(str(role.code) in {SUPER_ROLE, "COLLEGE_ADMIN"} for role in roles)


async def update_user(
    session: AsyncSession,
    *,
    principal: Principal,
    user_id: int,
    payload: UserUpdate,
    meta: dict[str, Any],
) -> UserRead:
    user = await _get_user(session, user_id)
    _ensure_user_manage_scope(principal, user)
    await _ensure_not_higher_privilege(session, principal, user)
    data = payload.model_dump(exclude_unset=True)
    # Phase 284：用户名（登录名）也可改 —— 改之前先做唯一性校验，撞了直接 409
    if "username" in data and data.get("username") is not None:
        new_username = str(data["username"]).strip()
        if not new_username:
            data.pop("username")
        elif new_username != user.username:
            existing = await user_repository.get_active_by_username(session, new_username)
            if existing is not None and int(existing.id) != int(user.id):
                raise conflict("用户名已存在", ErrorCode.DUPLICATE_KEY)
            data["username"] = new_username
        else:
            data.pop("username")
    if "employee_no" in data and data["employee_no"] is not None:
        existing = await user_repository.get_active_by_employee_no(
            session, data["employee_no"], exclude_id=user.id
        )
        if existing is not None:
            raise conflict("工号已存在", ErrorCode.DUPLICATE_KEY)
    college_id = data.get("college_id", user.college_id)
    department_id = data.get("department_id", user.department_id)
    # 2026-10-01：学院管理员 / 超管属于学院级职责，不挂教研室。
    # （否则会被算进该教研室人员列表，数据范围也会被误判为“本教研室”）
    if await _is_college_level_user(session, user):
        department_id = None
        data["department_id"] = None
    if "college_id" in data or "department_id" in data:
        await _validate_org_assignment(session, principal, college_id, department_id)
    for key, value in data.items():
        if key == "gender" and value is not None:
            value = value.value if isinstance(value, Gender) else value
        setattr(user, key, value)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        user,
        detail={"fields": sorted(data.keys())},
        meta=meta,
    )
    return await _read_one(session, user)


async def set_status(
    session: AsyncSession,
    *,
    principal: Principal,
    user_id: int,
    payload: UserStatusUpdate,
    meta: dict[str, Any],
) -> UserRead:
    user = await _get_user(session, user_id)
    _ensure_user_manage_scope(principal, user)
    if user.id == principal.user_id:
        raise forbidden("不能修改自己的状态", ErrorCode.PERMISSION_DENIED)
    await _ensure_not_higher_privilege(session, principal, user)
    user.status = payload.status
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        user,
        detail={"status": payload.status},
        meta=meta,
    )
    return await _read_one(session, user)


async def delete_user(
    session: AsyncSession, *, principal: Principal, user_id: int, meta: dict[str, Any]
) -> None:
    """软删除人员（Phase 23 阶段四 4.1）：校验自己/超管/更高权限/未完成工作。"""
    user = await _get_user(session, user_id)
    _ensure_user_manage_scope(principal, user)
    if user.id == principal.user_id:
        raise bad_request("不能删除当前登录账号", ErrorCode.INVALID_PARAMETER)
    await _ensure_not_higher_privilege(session, principal, user)
    unfinished = await task_repository.count_unfinished_items_for_user(session, user.id)
    unarchived = await archive_repository.count_unarchived_for_user(session, user.id)
    if unfinished or unarchived:
        raise conflict(
            # Phase 31：档案侧只说人话——草稿 / 审核中 / 已退回（合起来才是「未归档」）
            f"该人员名下仍有 {unfinished} 个未完成任务项、{unarchived} 份"
            "草稿、审核中或已退回档案，请先完成交接再删除",
            ErrorCode.CONFLICT,
        )
    await user_repository.soft_delete(session, user)
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        user,
        detail={"username": user.username},
        meta=meta,
    )


async def set_roles(
    session: AsyncSession,
    *,
    principal: Principal,
    user_id: int,
    payload: UserRolesUpdate,
    meta: dict[str, Any],
) -> UserRead:
    user = await _get_user(session, user_id)
    _ensure_user_manage_scope(principal, user)
    if user.id == principal.user_id:
        raise forbidden("不能修改自己的角色", ErrorCode.PERMISSION_DENIED)
    await _ensure_not_higher_privilege(session, principal, user)
    await _validate_roles(session, principal, payload.role_ids)
    await user_repository.set_roles(session, user.id, payload.role_ids)
    # 2026-10-01：一旦变成学院管理员/超管，清空教研室归属（学院级职责不挂教研室）
    await session.flush()
    if await _is_college_level_user(session, user):
        user.department_id = None
        await session.flush()
    await _audit(
        session,
        principal,
        OperationType.ROLE_CHANGE,
        user,
        detail={"role_ids": payload.role_ids},
        meta=meta,
    )
    return await _read_one(session, user)


async def reset_password(
    session: AsyncSession,
    *,
    principal: Principal,
    user_id: int,
    payload: PasswordResetRequest,
    meta: dict[str, Any],
) -> None:
    """管理员重置他人密码：置新密码、强制下次登录修改并撤销全部会话。"""
    min_length = await system_config_service.password_min_length(session)
    if len(payload.new_password) < min_length:
        raise bad_request(
            f"新密码长度不能少于 {min_length} 位", ErrorCode.INVALID_PARAMETER
        )
    user = await _get_user(session, user_id)
    _ensure_user_manage_scope(principal, user)
    await _ensure_not_higher_privilege(session, principal, user)
    user.password_hash = hash_password(payload.new_password)
    user.password_changed_at = datetime.now(tz=UTC)  # 版本变化使旧 Access 令牌失效
    user.must_change_password = True
    await session.flush()
    await identity_repository.revoke_all_user_refresh_tokens(session, user.id)
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.PASSWORD_CHANGE,
        target_type=TARGET_TYPE,
        target_id=user.id,
        target_name=user.real_name,
        detail={"reset_by_admin": True},
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


# --------------------------------------------------------------------------- #
# 导出
# --------------------------------------------------------------------------- #
def export_columns_for(principal: Principal) -> list[str]:
    """按数据范围给导出列（Phase 186）。

    ```text
    DEPARTMENT         → 工号 / 姓名 / 用户名 / 角色 / 状态          （5 列）
    COLLEGE / ALL      → 工号 / 姓名 / 用户名 / 归属 / 角色 / 状态    （6 列）
    ```

    判定只看 `data_scope`，不看角色名：自定义角色给了 `user:export` 也应当拿到
    与其范围匹配的列，而不是靠 `roles` 里有没有 `COLLEGE_ADMIN` 猜。
    """
    if principal.data_scope == DataScope.DEPARTMENT:
        return list(EXPORT_COLUMNS_DEPARTMENT)
    return list(EXPORT_COLUMNS_ORG)


def _export_org_path(user: User, org_names: dict[int, str]) -> str:
    """归属文案：`学院 / 教研室` → `学院` → `教研室`（异常兜底）→ `—`。

    与列表页 `orgPath()` 同一套数据来源（`college_name` / `department_name`），
    但**只有学院时不再补 `/ —`**：导出是给人核对的清单，尾部悬空的分隔符比留白更碍眼。
    """
    college = (org_names.get(user.college_id) or "").strip() if user.college_id else ""
    department = (org_names.get(user.department_id) or "").strip() if user.department_id else ""
    if college and department:
        return f"{college} / {department}"
    if college:
        return college
    if department:
        return department
    return EXPORT_EMPTY


def build_export_row(
    user: User,
    roles: list[Role],
    org_names: dict[int, str],
    columns: list[str],
) -> list[str]:
    """按列定义取一行值。列名即契约 —— 加列只改 `EXPORT_COLUMNS_*`，不用重排下标。"""
    role_text = EXPORT_ROLE_SEPARATOR.join(
        str(role.name).strip() for role in roles if str(role.name or "").strip()
    )
    values = {
        "工号": user.employee_no or EXPORT_EMPTY,
        "姓名": user.real_name or EXPORT_EMPTY,
        "用户名": user.username or EXPORT_EMPTY,
        "归属": _export_org_path(user, org_names),
        "角色": role_text or "未分配",
        "状态": "启用" if user.status == 1 else "禁用",
    }
    return [values[column] for column in columns]


def export_scope_label(principal: Principal, org_names: dict[int, str]) -> str:
    """文件名里的范围标签：教研室名 / 学院名 / 全校。"""
    if principal.data_scope == DataScope.DEPARTMENT:
        name = (org_names.get(principal.department_id) or "").strip() if principal.department_id else ""
        return name or "本教研室"
    if principal.data_scope == DataScope.COLLEGE:
        name = (org_names.get(principal.college_id) or "").strip() if principal.college_id else ""
        return name or "本学院"
    return "全校"


def export_filename(principal: Principal, org_names: dict[int, str], *, today: date) -> str:
    """规范文件名：`人员清单_计算机应用教研室_20261023.xlsx`。

    文件名里带范围与日期，是为了让下载目录里同时躺着几个导出时不用打开就知道谁是谁
    （旧名固定 `users.xlsx`，第二次下载直接变成 `users (1).xlsx`）。
    """
    return f"人员清单_{export_scope_label(principal, org_names)}_{today:%Y%m%d}.xlsx"


def _format_export_sheet(ws: Worksheet, columns: list[str], last_row: int) -> None:
    """表头样式 + 冻结首行 + 自动筛选 + 固定列宽 + 状态居中。

    这几项都不影响数据正确性，但没有它们这份文件就只是「一堆格子」：
    列宽不够要横向拖着看、翻页之后不知道哪列是什么、筛选还得自己开。
    """
    header_fill = PatternFill(fill_type="solid", fgColor="F2F2F2")
    center = Alignment(horizontal="center", vertical="center")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
        cell.alignment = center
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{max(last_row, 1)}"
    for index, column in enumerate(columns, start=1):
        ws.column_dimensions[get_column_letter(index)].width = EXPORT_COLUMN_WIDTHS.get(column, 14)
    if "状态" in columns:
        status_column = get_column_letter(columns.index("状态") + 1)
        for row in range(2, last_row + 1):
            ws[f"{status_column}{row}"].alignment = center


async def export_users(
    session: AsyncSession,
    *,
    principal: Principal,
    keyword: str | None = None,
    status: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    role_id: int | None = None,
    today: date | None = None,
) -> tuple[bytes, str]:
    """按当前筛选导出人员（受数据范围限制），返回 `(xlsx 字节, 规范文件名)`。

    筛选条件与 `list_users` **完全一致**（显式组织条件与数据范围同时生效），
    否则会出现「列表是筛选后的、导出是整个学院」的错位。
    范围外组织（如教研管理员传了别的教研室 id）不需要特判：两个条件同时下推，
    查询自然是空集 —— 与列表返回空页同语义。
    `today` 只为测试可注入，生产用本地当天日期。
    """
    scope = user_scope_filter(principal)
    filters: dict[str, Any] = dict(scope)
    if college_id is not None:
        filters["college_id"] = college_id
    if department_id is not None:
        filters["department_id"] = department_id
    users = await user_repository.list_all_users(
        session, keyword=keyword, status=status, role_id=role_id, **filters
    )
    roles_map = await user_repository.roles_for_users(session, [u.id for u in users])
    names = await user_repository.names_for_departments(
        session,
        [
            *(i for u in users for i in (u.college_id or 0, u.department_id or 0)),
            principal.college_id or 0,
            principal.department_id or 0,
        ],
    )
    columns = export_columns_for(principal)
    wb = Workbook()
    ws = wb.active
    ws.title = "人员"
    ws.append(columns)
    for user in users:
        ws.append(build_export_row(user, roles_map.get(user.id, []), names, columns))
    _format_export_sheet(ws, columns, ws.max_row)
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue(), export_filename(principal, names, today=today or date.today())


def _template_layout(principal: Principal | None) -> ImportLayout:
    """模板档位：无参 → 11 列；教研 → 3 列；其余 → 5 列。"""
    if principal is None:
        return ImportLayout.FULL
    if principal.data_scope == DataScope.DEPARTMENT:
        return ImportLayout.SLIM
    return ImportLayout.ORG_AWARE


def _is_active(record: Any) -> bool:
    """组织 / 角色是否启用（下拉只放启用项）。"""
    return int(getattr(record, "status", 1) or 0) == 1


def _org_option_paths(colleges: list[Department], rooms: list[Department]) -> list[str]:
    """归属下拉候选：先列学院名，再列每间室的「学院 / 教研室」完整路径。

    只列启用中的组织；停用组织不进下拉，但手工填写仍按原有规则解析
    （解析侧不额外拦停用组织，避免与改前行为产生差异）。
    """
    active_colleges = [c for c in colleges if _is_active(c)]
    active_rooms = [r for r in rooms if _is_active(r)]
    paths: list[str] = []
    for college in active_colleges:
        paths.append(str(college.name).strip())
        for room in active_rooms:
            if room.parent_id == college.id:
                paths.append(f"{college.name} / {room.name}")
    return paths


def _role_option_names(
    roles: list[Role], assignable_role_ids: set[int] | None
) -> list[str]:
    """角色下拉候选：**只放内置角色**（v1 不放自定义），再过启用与可分配。"""
    candidates = [
        role
        for role in roles
        if _is_active(role)
        and bool(getattr(role, "is_system", False))
        and (assignable_role_ids is None or int(role.id) in assignable_role_ids)
    ]
    candidates.sort(key=lambda r: (-ROLE_MANAGE_RANK.get(str(r.code), 0), str(r.name)))
    return [str(role.name).strip() for role in candidates]


def _append_org_template_extras(
    wb: Workbook,
    ws: Worksheet,
    *,
    colleges: list[Department],
    rooms: list[Department],
    roles: list[Role],
    assignable_role_ids: set[int] | None,
) -> None:
    """给 5 列模板补「示例」「选项」两个 sheet，并给「归属 / 角色」挂下拉。

    ⚠️ 示例**必须**放独立 sheet：塞进「人员导入」的话，用户忘删示例行就会建出
    工号 `E00000` 的假账号 —— 这正是本方案要避免的脏数据。
    """
    sample = wb.create_sheet("示例")
    sample.append(list(ORG_IMPORT_HEADERS))
    for cell in sample[1]:
        cell.font = Font(bold=True)
    sample.append(
        [
            "E00000",
            "张三（示例，请删除整行）",
            "zhangsan",
            "计算机学院 / 计算机应用教研室",
            "教师",
        ]
    )
    for column, width in zip("ABCDE", (16, 24, 20, 40, 20), strict=True):
        sample.column_dimensions[column].width = width

    college_names = [str(c.name).strip() for c in colleges if _is_active(c)]
    org_paths = _org_option_paths(colleges, rooms)
    role_names = _role_option_names(roles, assignable_role_ids)
    if not org_paths and not role_names:
        return

    opts = wb.create_sheet("选项")
    opts.append(["学院", "归属路径", "角色"])
    for cell in opts[1]:
        cell.font = Font(bold=True)
    for index in range(max(len(college_names), len(org_paths), len(role_names))):
        opts.append(
            [
                college_names[index] if index < len(college_names) else None,
                org_paths[index] if index < len(org_paths) else None,
                role_names[index] if index < len(role_names) else None,
            ]
        )
    for column, width in zip("ABC", (22, 42, 24), strict=True):
        opts.column_dimensions[column].width = width
    opts.sheet_state = "hidden"

    # 跨 sheet 的 list 验证必须走「定义名称」（直接写 ='选项'!$B$2:$B$9 部分版本会报错）；
    # showDropDown 语义是反的：False 才显示下拉箭头。
    if org_paths:
        wb.defined_names["归属选项"] = DefinedName(
            "归属选项", attr_text=f"'选项'!$B$2:$B${len(org_paths) + 1}"
        )
        org_validation = DataValidation(
            type="list", formula1="=归属选项", allow_blank=True, showDropDown=False
        )
        org_validation.errorTitle = "归属不合法"
        org_validation.error = "请从下拉列表中选择，或按「学院 / 教研室」格式填写"
        ws.add_data_validation(org_validation)
        org_validation.add(f"D2:D{_DROPDOWN_MAX_ROW}")

    if role_names:
        wb.defined_names["角色选项"] = DefinedName(
            "角色选项", attr_text=f"'选项'!$C$2:$C${len(role_names) + 1}"
        )
        role_validation = DataValidation(
            type="list", formula1="=角色选项", allow_blank=True, showDropDown=False
        )
        role_validation.errorTitle = "角色不合法"
        role_validation.error = "请从下拉列表中选择角色"
        ws.add_data_validation(role_validation)
        role_validation.add(f"E2:E{_DROPDOWN_MAX_ROW}")


def build_template(
    principal: Principal | None = None,
    *,
    roles: list[Role] | None = None,
    colleges: list[Department] | None = None,
    rooms: list[Department] | None = None,
    assignable_role_ids: set[int] | None = None,
) -> bytes:
    """生成导入模板，按操作者身份分三档（Phase 181）。

    | principal | 表头 | 下拉 |
    |---|---|---|
    | `None`（老调用兜底） | 11 列 | 无 |
    | `data_scope == DEPARTMENT` | 3 列 | 无 |
    | 其他（学院 / 超管） | 5 列（工号/姓名/用户名/归属/角色） | 归属 + 角色 |

    候选数据由**端点注入**（`roles` / `colleges` / `rooms` / `assignable_role_ids`），
    本函数保持**同步纯函数**：既保住 `build_template()` 的无参老签名与既有测试，
    也让新测试能用手搓列表覆盖下拉逻辑，无需数据库。

    保留无参默认行为是硬要求：`build_template()` 仍返回完整 11 列模板。
    """
    layout = _template_layout(principal)
    wb = Workbook()
    ws = wb.active
    ws.title = "人员导入"

    if layout is ImportLayout.SLIM:
        ws.append(list(SLIM_IMPORT_HEADERS))
    elif layout is ImportLayout.ORG_AWARE:
        ws.append(list(ORG_IMPORT_HEADERS))
    else:
        ws.append(list(IMPORT_HEADERS))
    for cell in ws[1]:
        cell.font = Font(bold=True)
    ws.freeze_panes = "A2"

    if layout is ImportLayout.ORG_AWARE:
        for column, width in zip("ABCDE", (16, 24, 20, 40, 24), strict=True):
            ws.column_dimensions[column].width = width
    elif layout is ImportLayout.SLIM:
        for column, width in zip("ABC", (16, 24, 20), strict=True):
            ws.column_dimensions[column].width = width
    else:
        for column, width in zip(
            "ABCDEFGHIJK", (16, 16, 20, 10, 18, 26, 16, 16, 18, 20, 24), strict=True
        ):
            ws.column_dimensions[column].width = width

    guide = wb.create_sheet("填写说明")
    guide.append(["字段", "说明"])
    for cell in guide[1]:
        cell.font = Font(bold=True)
    guide.append(["工号 / 姓名 / 用户名", "必填，工号与用户名在活动数据内唯一"])
    if layout is ImportLayout.SLIM:
        guide.append(["归属", "无需填写：导入的人员自动落在本人所属学院与教研室"])
        guide.append(["角色", "无需填写：导入的人员统一为教师（TEACHER）"])
    elif layout is ImportLayout.ORG_AWARE:
        guide.append(
            [
                "归属",
                "必填，从下拉选择。可只选学院，也可选「学院 / 教研室」，"
                "例：计算机学院 / 计算机应用教研室",
            ]
        )
        guide.append(
            [
                "角色",
                "选填，从下拉选择；留空视为「教师」，多个角色用英文逗号分隔。"
                "下拉里只列出你有权分配的角色",
            ]
        )
    else:
        guide.append(["性别", "男 / 女 / 未知，留空视为未知"])
        guide.append(["学院编码 / 教研室编码", "选填，填写学院/教研室的组织编码"])
        guide.append(["角色编码", "选填，多个用英文逗号分隔，如 TEACHER,COLLEGE_ADMIN"])
    guide.append(["密码", "不在此模板填写；导入时由操作者提供统一初始密码，首次登录强制修改"])
    guide.column_dimensions["A"].width = 28
    guide.column_dimensions["B"].width = 64

    if layout is ImportLayout.ORG_AWARE:
        _append_org_template_extras(
            wb,
            ws,
            colleges=colleges or [],
            rooms=rooms or [],
            roles=roles or [],
            assignable_role_ids=assignable_role_ids,
        )

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# --------------------------------------------------------------------------- #
# 导入
# --------------------------------------------------------------------------- #
@dataclass
class ImportContext:
    """导入校验上下文：把解析出的组织/角色按编码索引，避免逐行查库。"""

    college_by_code: dict[str, Department] = field(default_factory=dict)
    room_by_code: dict[str, Department] = field(default_factory=dict)
    role_by_code: dict[str, Role] = field(default_factory=dict)
    existing_usernames: set[str] = field(default_factory=set)
    existing_employee_nos: set[str] = field(default_factory=set)
    allowed_college_ids: set[int] | None = None
    allowed_department_ids: set[int] | None = None
    # Phase 179：只有教研管理员会填这三项，其余角色保持 None / 空 —— 语义与改前一致。
    default_college_id: int | None = None
    default_department_id: int | None = None
    default_role_ids: list[int] = field(default_factory=list)
    #: None = 不限制（超管）；否则为「可分配角色 id 集合」。
    assignable_role_ids: set[int] | None = None
    # Phase 181：可读名称索引 —— 5 列模板的「归属 / 角色」按名字解析，避免逐行查库。
    college_by_name: dict[str, Department] = field(default_factory=dict)
    #: 重名学院：命中即报错，绝不随便挑一个（`Department.name` 没有唯一约束）。
    duplicate_college_names: set[str] = field(default_factory=set)
    room_by_college_and_name: dict[tuple[str, str], Department] = field(
        default_factory=dict
    )
    #: 同学院下重名的 (学院名, 室名)，同样视为歧义。
    duplicate_room_keys: set[tuple[str, str]] = field(default_factory=set)
    #: 教研室名 → 所属学院名集合（只写室名时用来提示完整路径）。
    room_college_names: dict[str, set[str]] = field(default_factory=dict)
    role_by_name: dict[str, list[Role]] = field(default_factory=dict)
    #: id → 名称，用于生成校验预览里的「归属 / 角色」展示。
    college_name_by_id: dict[int, str] = field(default_factory=dict)
    room_name_by_id: dict[int, str] = field(default_factory=dict)
    role_name_by_id: dict[int, str] = field(default_factory=dict)
    #: 5 列模板「角色」留空时的兜底（教师）。11 列布局不使用它。
    org_layout_fallback_role_ids: list[int] = field(default_factory=list)


def parse_import_sheet(
    content: bytes,
) -> tuple[ImportLayout, list[tuple[int, dict[str, Any]]]]:
    """解析 xlsx，返回 (采用的模板布局, [(行号, 字段字典)])。

    三种表头都收：完整 11 列、5 列「可读名称」（Phase 181）、精简 3 列（Phase 179）。
    三种行都会被**归一化成 11 个键**（缺的列补 `None`），于是 `validate_import_row()`
    里那些 `values.get("邮箱")` 一行都不用改，三条模板共用同一份校验逻辑。

    ⚠️ 表头识别**必须先判 5 列再判 3 列**：5 列表头前三个就是「工号/姓名/用户名」，
    先判 3 列会把 5 列文件误认成精简模板，丢掉归属与角色。

    ⚠️ sheet **按名字取**（`人员导入`），取不到才回退 `active`：模板里多了「示例」sheet，
    用户停在示例页保存后，回退 active 会把示例行当成人员导入。

    行号从 1 开始并包含表头行。
    """
    try:
        wb = load_workbook(BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - 用户上传任意文件
        raise bad_request("无法读取 Excel 文件", ErrorCode.FILE_TYPE_NOT_ALLOWED) from exc
    ws = wb["人员导入"] if "人员导入" in wb.sheetnames else wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return ImportLayout.FULL, []
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    if header[: len(IMPORT_HEADERS)] == IMPORT_HEADERS:
        layout = ImportLayout.FULL
    elif header[: len(ORG_IMPORT_HEADERS)] == ORG_IMPORT_HEADERS:
        layout = ImportLayout.ORG_AWARE
    elif header[: len(SLIM_IMPORT_HEADERS)] == SLIM_IMPORT_HEADERS:
        layout = ImportLayout.SLIM
    else:
        raise bad_request(
            "模板表头不匹配，请下载最新模板", ErrorCode.INVALID_PARAMETER
        )
    if layout is ImportLayout.FULL:
        columns = list(IMPORT_HEADERS)
    elif layout is ImportLayout.ORG_AWARE:
        columns = list(ORG_IMPORT_HEADERS)
    else:
        columns = list(SLIM_IMPORT_HEADERS)
    parsed: list[tuple[int, dict[str, Any]]] = []
    for idx, raw in enumerate(rows[1:], start=2):
        if raw is None or all(c is None or str(c).strip() == "" for c in raw):
            continue
        values: dict[str, Any] = {name: None for name in IMPORT_HEADERS}
        for i, name in enumerate(columns):
            values[name] = raw[i] if i < len(raw) else None
        parsed.append((idx, values))
    return layout, parsed


def parse_import_rows(content: bytes) -> list[tuple[int, dict[str, Any]]]:
    """兼容包装：只要行，不关心布局（既有调用方与既有测试签名不变）。"""
    return parse_import_sheet(content)[1]


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


#: 「归属」允许的分隔写法（全角斜杠、竖线都当斜杠）。
_AFFILIATION_SEPARATORS = str.maketrans({"／": "/", "｜": "/"})
#: 「角色」多个值之间的分隔符（比现状只认英文逗号宽松，从下拉多选粘贴也能过）。
_ROLE_SEPARATORS = re.compile(r"[,，、;；\s]+")


def resolve_affiliation(
    text: str, ctx: ImportContext
) -> tuple[Department | None, Department | None, str | None]:
    """把「学院」或「学院 / 教研室」解析成组织，返回 (学院, 教研室, 错误文案)。

    只做**精确名称匹配**：`Department.name` 没有唯一约束，模糊匹配（包含、拼音、简称）
    会把老师导进错误的教研室，比报错更糟。重名一律报错要求改走编码模板。
    """
    parts = [
        part.strip()
        for part in text.translate(_AFFILIATION_SEPARATORS).split("/")
        if part.strip()
    ]
    if not parts:
        return None, None, "归属不能为空"
    if len(parts) > 2:
        return None, None, "「归属」格式应为「学院」或「学院 / 教研室」"

    college_name = parts[0]
    if college_name in ctx.duplicate_college_names:
        return None, None, f"存在多个同名学院「{college_name}」，请改用完整模板按编码导入"
    college = ctx.college_by_name.get(college_name)
    if college is None:
        if len(parts) == 1 and college_name in ctx.room_college_names:
            parents = sorted(ctx.room_college_names[college_name])
            example = f"{parents[0]} / {college_name}" if parents else "计算机学院 / 计算机应用教研室"
            return None, None, f"「{college_name}」是教研室，请写成「学院 / 教研室」，例如：{example}"
        return None, None, f"归属中的学院不存在：{college_name}"

    if len(parts) == 1:
        return college, None, None

    room_name = parts[1]
    key = (college_name, room_name)
    if key in ctx.duplicate_room_keys:
        return None, None, f"「{college_name}」下存在多个「{room_name}」教研室，请联系管理员"
    room = ctx.room_by_college_and_name.get(key)
    if room is None:
        return None, None, f"「{college_name}」下没有教研室「{room_name}」"
    return college, room, None


def resolve_roles(
    text: str, ctx: ImportContext
) -> tuple[list[Role], list[tuple[str, str]]]:
    """把「角色」列解析成角色列表，返回 (角色, [(字段, 错误文案)])。

    先按中文名精确匹配，名称没命中再按编码（容错老习惯）。`Role.name` 也没有唯一约束，
    所以重名时**只有「同名里恰好一个内置角色」才被采用**，否则报错 —— 随便挑一个
    等于随机篡改权限。
    """
    resolved: list[Role] = []
    errors: list[tuple[str, str]] = []
    for token in (t for t in _ROLE_SEPARATORS.split(text) if t):
        hits = ctx.role_by_name.get(token)
        if hits:
            if len(hits) == 1:
                resolved.append(hits[0])
                continue
            system_hits = [role for role in hits if role.is_system]
            if len(system_hits) == 1:
                resolved.append(system_hits[0])
                continue
            errors.append(("角色", f"角色名称「{token}」不唯一，请改填角色编码"))
            continue
        by_code = ctx.role_by_code.get(token)
        if by_code is None:
            errors.append(("角色", f"角色不存在：{token}"))
        else:
            resolved.append(by_code)

    unique: list[Role] = []
    seen: set[int] = set()
    for role in resolved:
        if int(role.id) in seen:
            continue
        seen.add(int(role.id))
        unique.append(role)
    return unique, errors


def validate_import_row(
    row_no: int,
    values: dict[str, Any],
    ctx: ImportContext,
    seen_usernames: set[str],
    seen_employee_nos: set[str],
    *,
    layout: ImportLayout = ImportLayout.FULL,
) -> tuple[dict[str, Any] | None, list[UserImportError]]:
    """校验单行；返回 (规范化数据, 错误列表)。有错误时数据为 None。

    `layout` 只影响两处：5 列模板走「归属 / 角色」名称解析并强制归属非空；
    其余布局完全走原逻辑（11 列行为逐字段不变，含「角色留空 = 无角色」）。
    """
    errors: list[UserImportError] = []

    def _err(fld: str | None, msg: str) -> None:
        errors.append(UserImportError(row=row_no, field=fld, message=msg))

    employee_no = _as_text(values.get("工号"))
    real_name = _as_text(values.get("姓名"))
    username = _as_text(values.get("用户名"))
    if not employee_no:
        _err("工号", "不能为空")
    if not real_name:
        _err("姓名", "不能为空")
    if not username:
        _err("用户名", "不能为空")
    if employee_no and (employee_no in ctx.existing_employee_nos or employee_no in seen_employee_nos):
        _err("工号", "工号已存在")
    if username and (username in ctx.existing_usernames or username in seen_usernames):
        _err("用户名", "用户名已存在")

    gender_raw = _as_text(values.get("性别")) or "未知"
    gender = _GENDER_TEXT.get(gender_raw)
    if gender is None:
        _err("性别", "性别取值为 男/女/未知")

    email = _as_text(values.get("邮箱")) or None
    if email is not None and "@" not in email:
        _err("邮箱", "邮箱格式不正确")

    college_code = _as_text(values.get("学院编码"))
    room_code = _as_text(values.get("教研室编码"))
    affiliation = _as_text(values.get("归属")) if layout is ImportLayout.ORG_AWARE else ""
    college: Department | None = None
    room: Department | None = None
    if affiliation:
        if college_code or room_code:
            _err("归属", "「归属」与「学院编码 / 教研室编码」不能同时填写")
        college, room, affiliation_error = resolve_affiliation(affiliation, ctx)
        if affiliation_error:
            _err("归属", affiliation_error)
    else:
        college = ctx.college_by_code.get(college_code) if college_code else None
        room = ctx.room_by_code.get(room_code) if room_code else None
        if college_code and college is None:
            _err("学院编码", "学院编码不存在")
        if room_code and room is None:
            _err("教研室编码", "教研室编码不存在")
    if layout is ImportLayout.ORG_AWARE and not affiliation:
        _err("归属", "归属不能为空")
    # Phase 179：列留空时补默认值（只有教研管理员的 ctx 有默认值；其余角色仍是 None）。
    effective_college_id = (
        college.id if college is not None else (ctx.default_college_id if not college_code else None)
    )
    effective_department_id = (
        room.id if room is not None else (ctx.default_department_id if not room_code else None)
    )
    # 5 列模板的错误该落在「归属」列上，别让用户去 11 列模板里找「学院编码」。
    college_field = "归属" if affiliation else "学院编码"
    room_field = "归属" if affiliation else "教研室编码"
    if room is not None and effective_college_id is None:
        _err(college_field, "填写教研室时必须填写其所属学院编码")
    if room is not None and effective_college_id is not None and room.parent_id != effective_college_id:
        _err(room_field, "教研室不属于所选学院")
    if college is not None and ctx.allowed_college_ids is not None:
        if college.id not in ctx.allowed_college_ids:
            _err(college_field, "学院超出数据范围")
    if room is not None and ctx.allowed_department_ids is not None:
        if room.id not in ctx.allowed_department_ids:
            _err(room_field, "教研室超出数据范围")

    roles: list[Role] = []
    if layout is ImportLayout.ORG_AWARE:
        roles, role_errors = resolve_roles(_as_text(values.get("角色")), ctx)
        for field, message in role_errors:
            _err(field, message)
    else:
        role_codes = [
            code.strip() for code in _as_text(values.get("角色编码")).split(",") if code.strip()
        ]
        for code in role_codes:
            role = ctx.role_by_code.get(code)
            if role is None:
                _err("角色编码", f"角色编码不存在：{code}")
            else:
                roles.append(role)

    # Phase 179 §3.4（P0）：导入必须与正常建人走**同一条**角色分配校验，否则持 `user:import`
    # 的教研管理员能在表格里写 `SUPER_ADMIN` / `COLLEGE_ADMIN` 直接提权。
    if ctx.assignable_role_ids is not None:
        role_field = "角色" if layout is ImportLayout.ORG_AWARE else "角色编码"
        for role in roles:
            if int(role.id) not in ctx.assignable_role_ids:
                shown = str(role.name) if layout is ImportLayout.ORG_AWARE else str(role.code)
                _err(role_field, f"不能分配高于自己权限的角色：{shown}")

    if errors:
        return None, errors
    # Phase 181：5 列模板「角色」留空兜底教师（不留无角色账号）；
    # 教研管理员（ctx 有 `default_role_ids`）任何布局都补齐 —— 这是 Phase 179 的既有行为，
    # 11 列模板给学院 / 超管判时仍保持「留空 = 无角色」，一个字不改。
    role_ids = [r.id for r in roles]
    if not role_ids:
        if ctx.default_role_ids:
            role_ids = list(ctx.default_role_ids)
        elif layout is ImportLayout.ORG_AWARE:
            role_ids = list(ctx.org_layout_fallback_role_ids)
    return (
        {
            "username": username,
            "employee_no": employee_no,
            "real_name": real_name,
            "gender": gender,
            "phone": _as_text(values.get("手机号")) or None,
            "email": email,
            "title": _as_text(values.get("职称")) or None,
            "position": _as_text(values.get("职务")) or None,
            "college_id": effective_college_id,
            "department_id": effective_department_id,
            "role_ids": role_ids,
        },
        [],
    )


async def _build_import_context(
    session: AsyncSession, principal: Principal
) -> ImportContext:
    colleges = await organization_repository.list_scoped(
        session, DepartmentType.COLLEGE
    )
    rooms = await organization_repository.list_scoped(session, DepartmentType.ROOM)
    roles = await role_repository.list_roles(session)
    allowed_colleges: set[int] | None = None
    allowed_departments: set[int] | None = None
    if principal.data_scope == DataScope.COLLEGE:
        allowed_colleges = {principal.college_id} if principal.college_id else set()
    elif principal.data_scope == DataScope.DEPARTMENT:
        allowed_colleges = {principal.college_id} if principal.college_id else set()
        allowed_departments = (
            {principal.department_id} if principal.department_id else set()
        )
    elif principal.data_scope == DataScope.SELF:
        allowed_colleges = set()
        allowed_departments = set()

    # Phase 179 §3.3：默认值**只给教研管理员** —— 学院 / 超管保持「缺列=空」的原有行为，
    # 这是「学院管理员保持现状」这条要求的实现方式（表达式对他们的默认值全是空）。
    default_college_id: int | None = None
    default_department_id: int | None = None
    teacher = next((r for r in roles if str(r.code) == "TEACHER"), None)
    default_role_ids: list[int] = []
    if principal.data_scope == DataScope.DEPARTMENT:
        default_college_id = principal.college_id
        default_department_id = principal.department_id
        if teacher is not None:
            default_role_ids = [int(teacher.id)]

    # Phase 181：可读名称索引。`Department.name` / `Role.name` 都**没有唯一约束**，
    # 所以重名要单独记下来 —— 解析时命中重名直接报错，绝不随便挑一个。
    college_name_by_id = {int(c.id): str(c.name).strip() for c in colleges}
    college_by_name: dict[str, Department] = {}
    duplicate_college_names: set[str] = set()
    for college in colleges:
        name = str(college.name).strip()
        existing = college_by_name.get(name)
        if existing is not None and int(existing.id) != int(college.id):
            duplicate_college_names.add(name)
        else:
            college_by_name[name] = college

    room_name_by_id = {int(r.id): str(r.name).strip() for r in rooms}
    room_by_college_and_name: dict[tuple[str, str], Department] = {}
    duplicate_room_keys: set[tuple[str, str]] = set()
    room_college_names: dict[str, set[str]] = {}
    for room in rooms:
        parent_name = college_name_by_id.get(int(room.parent_id)) if room.parent_id else None
        if not parent_name:
            continue
        room_name = str(room.name).strip()
        room_college_names.setdefault(room_name, set()).add(parent_name)
        key = (parent_name, room_name)
        existing = room_by_college_and_name.get(key)
        if existing is not None and int(existing.id) != int(room.id):
            duplicate_room_keys.add(key)
        else:
            room_by_college_and_name[key] = room

    role_by_name: dict[str, list[Role]] = {}
    for role in roles:
        role_by_name.setdefault(str(role.name).strip(), []).append(role)

    assignable_role_ids = await _assignable_role_ids(session, principal, roles)
    return ImportContext(
        college_by_code={c.code: c for c in colleges},
        room_by_code={r.code: r for r in rooms},
        role_by_code={r.code: r for r in roles},
        existing_usernames=await user_repository.existing_usernames(session),
        existing_employee_nos=await user_repository.existing_employee_nos(session),
        allowed_college_ids=allowed_colleges,
        allowed_department_ids=allowed_departments,
        default_college_id=default_college_id,
        default_department_id=default_department_id,
        default_role_ids=default_role_ids,
        assignable_role_ids=assignable_role_ids,
        college_by_name=college_by_name,
        duplicate_college_names=duplicate_college_names,
        room_by_college_and_name=room_by_college_and_name,
        duplicate_room_keys=duplicate_room_keys,
        room_college_names=room_college_names,
        role_by_name=role_by_name,
        college_name_by_id=college_name_by_id,
        room_name_by_id=room_name_by_id,
        role_name_by_id={int(r.id): str(r.name).strip() for r in roles},
        org_layout_fallback_role_ids=[int(teacher.id)] if teacher is not None else [],
    )


def _format_org_path(
    college_id: int | None, department_id: int | None, ctx: ImportContext
) -> str:
    """预览用：把组织 id 还原成列表页同款「学院 / 教研室」。"""
    college = ctx.college_name_by_id.get(int(college_id)) if college_id else ""
    room = ctx.room_name_by_id.get(int(department_id)) if department_id else ""
    if college and room:
        return f"{college} / {room}"
    return college or room or "—"


def _format_role_names(role_ids: list[int], ctx: ImportContext) -> str:
    names = [ctx.role_name_by_id.get(int(rid), str(rid)) for rid in role_ids]
    return "、".join(names) if names else "—"


async def import_users(
    session: AsyncSession,
    *,
    principal: Principal,
    content: bytes,
    default_password: str,
    dry_run: bool,
    meta: dict[str, Any],
) -> UserImportResult:
    """Excel 导入：先逐行校验返回行级错误，dry_run=false 时创建有效行。"""
    min_length = await system_config_service.password_min_length(session)
    if len(default_password) < min_length:
        raise bad_request(
            f"初始密码长度不能少于 {min_length} 位", ErrorCode.INVALID_PARAMETER
        )
    ctx = await _build_import_context(session, principal)
    layout, rows = parse_import_sheet(content)
    # 精简模板只给教研管理员：其他角色用它导入会造出「无学院、无角色」的账号，比拒绝更糟。
    if layout is ImportLayout.SLIM and principal.data_scope != DataScope.DEPARTMENT:
        raise bad_request(
            "精简版模板仅适用于教研室管理员，请下载完整模板", ErrorCode.INVALID_PARAMETER
        )
    # Phase 181：5 列模板反过来只给学院 / 超管 —— 教研的组织由登录态决定，模板里选了也不算。
    if layout is ImportLayout.ORG_AWARE and principal.data_scope == DataScope.DEPARTMENT:
        raise bad_request(
            "5 列模板适用于学院管理员与超级管理员，请下载教研室管理员模板",
            ErrorCode.INVALID_PARAMETER,
        )

    errors: list[UserImportError] = []
    valid_rows: list[tuple[int, dict[str, Any]]] = []
    seen_usernames: set[str] = set()
    seen_employee_nos: set[str] = set()
    for row_no, values in rows:
        data, row_errors = validate_import_row(
            row_no, values, ctx, seen_usernames, seen_employee_nos, layout=layout
        )
        if row_errors:
            errors.extend(row_errors)
            continue
        assert data is not None
        seen_usernames.add(data["username"])
        seen_employee_nos.add(data["employee_no"])
        valid_rows.append((row_no, data))

    created = 0
    affected_dept_ids: set[int] = set()
    if not dry_run:
        for _, data in valid_rows:
            role_ids = data.pop("role_ids")
            dept_id = data.get("department_id")
            if dept_id:
                affected_dept_ids.add(int(dept_id))
            user = await user_repository.create_user(
                session,
                **data,
                password_hash=hash_password(default_password),
                status=1,
                must_change_password=True,
            )
            if role_ids:
                await user_repository.set_roles(session, user.id, role_ids)
            created += 1
        await audit_repository.create_operation_log(
            session,
            user_id=principal.user_id,
            username=principal.username,
            module=MODULE,
            operation_type=OperationType.CREATE,
            target_type=TARGET_TYPE,
            detail={"imported": created, "errors": len(errors)},
            request_ip=meta.get("request_ip"),
            user_agent=meta.get("user_agent"),
        )
        # Phase 61 追加修（#8）：批量导入走的是另一条审计通道，这里补一次实时信号，
        # 否则本院 / 本室管理员的「人员」列表要手动刷新才看得到新同事（按组织去重后发）。
        for dept_id in sorted(affected_dept_ids):
            await _emit_users_org_changed(session, department_id=dept_id, action="created")

    # Phase 181：校验预览带上「归属 / 角色」，前端才能在下单前就核对清楚。
    # 上限 200 行，避免几千行的文件把响应撑爆；超了前端只显示错误明细。
    preview: list[UserImportPreviewRow] = []
    if dry_run and len(valid_rows) <= _IMPORT_PREVIEW_LIMIT:
        preview = [
            UserImportPreviewRow(
                row=row_no,
                employee_no=str(data["employee_no"]),
                real_name=str(data["real_name"]),
                username=str(data["username"]),
                org_path=_format_org_path(
                    data.get("college_id"), data.get("department_id"), ctx
                ),
                role_names=_format_role_names(data.get("role_ids") or [], ctx),
            )
            for row_no, data in valid_rows
        ]

    return UserImportResult(
        total=len(rows),
        valid=len(valid_rows),
        created=created,
        dry_run=dry_run,
        errors=errors,
        preview=preview,
    )


# --------------------------------------------------------------------------- #
# 有效权限预览（Phase 23 阶段四 4.6）
# --------------------------------------------------------------------------- #
async def effective_permissions(
    session: AsyncSession, *, principal: Principal, user_id: int
) -> EffectivePermissionsRead:
    """多角色合并后的有效权限预览（功能点取并集；数据范围与临时授权一并展示）。

    多角色合并：`permissions` 为各角色权限码**并集**（与 `Principal.permissions` 同口径）；
    职责分离由 `review_grant` 在解析审核人时剔除自审保障；临时授权 = 带有效期的 `review_grant`。
    """
    user = await _get_user(session, user_id)
    _ensure_user_manage_scope(principal, user)
    roles = await _user_roles(session, user)

    codes: set[str] = set()
    details: list[EffectivePermissionRead] = []
    scopes: list[EffectiveScopeRead] = []
    for role in roles:
        for permission in await role_repository.permissions_for_role(session, role.id):
            if permission.code in codes:
                continue
            codes.add(permission.code)
            details.append(
                EffectivePermissionRead(
                    code=str(permission.code),
                    name=str(permission.name),
                    module=str(permission.module),
                )
            )
        scopes.append(
            EffectiveScopeRead(
                role_code=role.code, role_name=role.name, data_scope=str(role.data_scope)
            )
        )

    # 组织名（人员归属 + 审核授权组织）
    org_ids = [user.college_id or 0, user.department_id or 0]
    grants = await review_grant_repository.list_grants(session, grantee_user_id=user_id)
    org_ids.extend(int(g.org_id) for g in grants)
    names = await organization_repository.get_names(session, [i for i in org_ids if i])
    resolved = resolve_data_scope(user, roles, [])
    return EffectivePermissionsRead(
        user_id=user_id,
        is_super=any(role.code == SUPER_ROLE for role in roles),
        username=user.username,
        real_name=user.real_name,
        college_name=names.get(user.college_id) if user.college_id else None,
        department_name=names.get(user.department_id) if user.department_id else None,
        roles=_role_briefs(roles),
        permissions=sorted(codes),
        permission_details=sorted(details, key=lambda d: (d.module, d.code)),
        scopes=scopes,
        derived_scope=resolved.derived_scope,
        derived_org_name=names.get(resolved.derived_org_id) if resolved.derived_org_id else None,
        review_grants=[
            EffectiveGrantRead(
                org_id=grant.org_id,
                org_name=names.get(int(grant.org_id)),
                target_type=str(grant.target_type),
                scope_level=grant.scope_level,
                can_reject=bool(grant.can_reject),
                effective_from=grant.effective_from,
                effective_to=grant.effective_to,
            )
            for grant in grants
        ],
    )


# --------------------------------------------------------------------------- #
# 数据范围：自动推导 + 例外覆盖（Phase 23 阶段四 4.4）
# --------------------------------------------------------------------------- #
def resolve_data_scope(
    user: User, roles: list[Role], scopes: list[Any]
) -> ResolvedDataScopeRead:
    """推导默认数据范围 + 例外（纯函数，唯一事实源）。

    规则（2026-10-01 按职务推导，与登录主体 `core.auth.resolve_org_data_scope` 完全一致）：
    - 超管 → `ALL`（全校）
    - 学院管理员 → `COLLEGE`（本院，**不再因为同时挂在某教研室而降级**）
    - 教研室管理员 → `DEPARTMENT`（本教研室）
    - 教师 / 其他 → `SELF`（仅本人）
    `scopes` 为**扩充**（例如学院管理员加看其它学院、教研室管理员加看本院其它教研室）。
    """
    from app.core.auth import resolve_org_data_scope

    is_super = any(role.code == SUPER_ROLE for role in roles)
    scope = resolve_org_data_scope(
        is_super=is_super,
        role_codes=[str(role.code) for role in roles],
        college_id=user.college_id,
        department_id=user.department_id,
    )
    derived = str(scope)
    if scope == DataScope.ALL:
        derived_org_id: int | None = None
    elif scope == DataScope.COLLEGE:
        derived_org_id = user.college_id
    elif scope == DataScope.DEPARTMENT:
        derived_org_id = user.department_id
    else:
        derived_org_id = user.id
    return ResolvedDataScopeRead(
        user_id=user.id,
        derived_scope=derived,
        derived_org_id=derived_org_id,
        is_super=is_super,
        has_exception=bool(scopes),
        scopes=[
            UserScopeRead(
                org_id=scope.org_id,
                include_descendants=scope.include_descendants,
                access=str(scope.access),
                remark=scope.remark,
            )
            for scope in scopes
        ],
    )


def _ensure_can_manage_expansion(principal: Principal) -> None:
    """数据扩充的配置权限（2026-10-01 定案）。

    - 超管：可以给任何人配置任意组织（学院 / 教研室）；
    - 学院管理员：只能给**本院**人员配置**本院教研室**的只读扩充；
    - 教研室管理员 / 教师：**不能配置**（也无入口）。
    """
    if principal.is_super or principal.data_scope == DataScope.COLLEGE:
        return
    raise forbidden(
        "只有超级管理员与学院管理员可以配置数据扩充",
        ErrorCode.PERMISSION_DENIED,
    )


async def _ensure_expansion_target_allowed(
    session: AsyncSession, principal: Principal, user: User
) -> None:
    """学院管理员不能配置自己，也不能配置同级/更高级人员。"""
    if principal.is_super:
        return
    if user.id == principal.user_id:
        raise forbidden("不能修改自己的数据扩充", ErrorCode.PERMISSION_DENIED)
    roles = await _user_roles(session, user)
    role_codes = {str(role.code) for role in roles}
    if role_codes & {SUPER_ROLE, "COLLEGE_ADMIN"} or "DEPARTMENT_ADMIN" not in role_codes:
        raise forbidden(
            "学院管理员只能为教研室管理员配置数据扩充",
            ErrorCode.PERMISSION_DENIED,
        )


def _ensure_expansion_items_allowed(
    principal: Principal,
    items: list[Any],
    *,
    orgs_by_id: dict[int, Any],
    rooms_by_id: dict[int, Any],
    target_user: User,
    target_role_codes: set[str],
) -> None:
    """校验扩充范围；超管也不能把被配置人的默认范围重复配成扩充。"""
    for item in items:
        org = orgs_by_id.get(int(item.org_id))
        if org is None:
            raise bad_request("扩充组织不存在", ErrorCode.INVALID_PARAMETER)
        is_target_college = "COLLEGE_ADMIN" in target_role_codes
        is_target_department = "DEPARTMENT_ADMIN" in target_role_codes
        if is_target_college and (
            int(org.id) == int(target_user.college_id or 0)
            or (
                str(org.type) == str(DepartmentType.ROOM)
                and int(org.parent_id or 0) == int(target_user.college_id or 0)
            )
        ):
            raise bad_request(
                "不能把被配置人的默认学院范围作为扩充范围",
                ErrorCode.INVALID_PARAMETER,
            )
        if (
            is_target_department
            and str(org.type) == str(DepartmentType.ROOM)
            and int(org.id) == int(target_user.department_id or 0)
        ):
            raise bad_request(
                "不能把被配置人的默认教研室作为扩充范围",
                ErrorCode.INVALID_PARAMETER,
            )

        if str(item.access) != "READ":
            raise bad_request("数据扩充只能设为只读", ErrorCode.INVALID_PARAMETER)
        if principal.is_super:
            continue
        room = rooms_by_id.get(int(item.org_id))
        if room is None:
            raise forbidden(
                "学院管理员只能配置本院教研室的扩充范围",
                ErrorCode.DATA_SCOPE_DENIED,
            )
        if room.parent_id != principal.college_id:
            raise forbidden(
                "只能配置本学院下教研室的扩充范围",
                ErrorCode.DATA_SCOPE_DENIED,
            )
        if str(item.access) != "READ":
            raise bad_request("学院管理员配置的扩充范围只能设为只读", ErrorCode.INVALID_PARAMETER)


async def get_scopes(
    session: AsyncSession, *, principal: Principal, user_id: int
) -> ResolvedDataScopeRead:
    user = await _get_user(session, user_id)
    _ensure_can_manage_expansion(principal)
    _ensure_user_manage_scope(principal, user)
    roles = await _user_roles(session, user)
    rows = await user_repository.list_scopes(session, user_id)
    resolved = resolve_data_scope(user, roles, rows)
    # 组织名回显（推导节点 + 例外节点）
    org_ids = [s.org_id for s in resolved.scopes]
    if resolved.derived_org_id:
        org_ids.append(resolved.derived_org_id)
    names = await organization_repository.get_names(session, org_ids) if org_ids else {}
    if resolved.derived_org_id:
        resolved.derived_org_name = names.get(resolved.derived_org_id)
    for scope in resolved.scopes:
        scope.org_name = names.get(scope.org_id)
    return resolved


async def replace_scopes(
    session: AsyncSession,
    *,
    principal: Principal,
    user_id: int,
    payload: UserScopesUpdate,
    meta: dict[str, Any],
) -> ResolvedDataScopeRead:
    """整体替换用户数据范围例外（Phase 23 阶段四 4.4）。"""
    user = await _get_user(session, user_id)
    _ensure_can_manage_expansion(principal)
    _ensure_user_manage_scope(principal, user)
    await _ensure_expansion_target_allowed(session, principal, user)
    await _ensure_not_higher_privilege(session, principal, user)

    seen: set[tuple[int, str]] = set()
    orgs_by_id: dict[int, Any] = {}
    rooms_by_id: dict[int, Any] = {}
    for item in payload.items:
        key = (item.org_id, item.access)
        if key in seen:
            raise bad_request("同一组织同一访问级别重复", ErrorCode.INVALID_PARAMETER)
        seen.add(key)
        org = await organization_repository.get_by_id(session, item.org_id)
        if org is None:
            raise bad_request(f"组织不存在：{item.org_id}", ErrorCode.INVALID_PARAMETER)
        orgs_by_id[int(org.id)] = org
        if str(org.type) == str(DepartmentType.ROOM):
            rooms_by_id[int(org.id)] = org
    roles = await _user_roles(session, user)
    _ensure_expansion_items_allowed(
        principal,
        payload.items,
        orgs_by_id=orgs_by_id,
        rooms_by_id=rooms_by_id,
        target_user=user,
        target_role_codes={str(role.code) for role in roles},
    )

    await user_repository.clear_scopes(session, user_id)
    for item in payload.items:
        await user_repository.add_scope(
            session,
            user_id=user_id,
            org_id=item.org_id,
            include_descendants=item.include_descendants,
            access=item.access,
            remark=item.remark,
        )
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        user,
        detail={"scope_exceptions": len(payload.items)},
        meta=meta,
    )
    return await get_scopes(session, principal=principal, user_id=user_id)
