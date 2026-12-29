"""档案仓储：搜索、生命周期与责任视图的数据访问。

仓储只负责数据访问与 SQL 构造，不做权限决策；可见性子句由 Service 计算后传入。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    delete,
    exists,
    false,
    func,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.archive import (
    Archive,
    ArchiveFile,
    ArchiveMember,
    ArchiveVersion,
    ArchiveViewGrant,
)
from app.models.archive_check import ArchiveCheckScore
from app.models.category import ArchiveCategory
from app.models.department import Department
from app.models.enums import ArchiveStatus, DataScope, TaskItemStatus
from app.models.review import ReviewRecord
from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
from app.models.user import User
from app.repositories.archive_grant_repository import valid_grant_condition

# 排序白名单：禁止把用户输入直接拼进 ORDER BY
SORTABLE_COLUMNS: dict[str, Any] = {
    "created_at": Archive.created_at,
    "updated_at": Archive.updated_at,
    "year": Archive.year,
    "name": Archive.name,
    "archive_no": Archive.archive_no,
    "status": Archive.status,
    # Phase 348：档案检查 / 档案中心列表的列排序 —— 负责人姓名、归属部门名、评级。
    # 这些列不在 archive 表内，`search()` 里按 `SORT_JOINS` 条件性 JOIN 对应表。
    "responsible_name": User.real_name,
    "department_name": Department.name,
    "check_level": ArchiveCheckScore.level,
}

# `SORTABLE_COLUMNS` 里需要 JOIN 到 archive 的排序字段 → 对应的 JOIN 表达式。
# 用 LEFT OUTER JOIN：没负责人 / 没评分 / 未设归属的档案不因排序被过滤掉。
_SORT_JOINS: dict[str, Any] = {
    "responsible_name": (User, User.id == Archive.responsible_user_id),
    "department_name": (Department, Department.id == Archive.department_id),
    "check_level": (
        ArchiveCheckScore,
        (ArchiveCheckScore.archive_id == Archive.id)
        & ArchiveCheckScore.deleted_at.is_(None),
    ),
}

_EXCLUDED_FOR_REQUIRED = (str(TaskItemStatus.WAIVED), str(TaskItemStatus.CANCELLED))
_SUBMITTED_ITEM_STATUSES = (str(TaskItemStatus.SUBMITTED), str(TaskItemStatus.COMPLETED))


# --------------------------------------------------------------------------- #
# 可见性子句：Service 产出描述，仓储翻译为 SQL，避免两处判定漂移
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class VisibilityClause:
    """单条可见性条件。`kind` 取值见 `CLAUSE_KINDS`。"""

    kind: str
    value: int | None = None


CLAUSE_KINDS = frozenset(
    {
        "all",
        "college",
        "department",
        "uploader",
        "responsible",
        "grant",
        "task_item_responsible",
        # Phase 70：项目档案协作人（archive_member）——「自己协作的档案也能看」
        "member",
        # 4.4 数据范围例外：例外节点本身（college_id 或 department_id 命中即可见）
        "exception_org",
        # 2026-11-17：院系级「未分配」公共池 —— 本院范围内尚未下发教研室的档案
        "unassigned_pool",
    }
)


def visibility_condition(
    clauses: tuple[VisibilityClause, ...], *, now: dt.datetime | None = None
) -> ColumnElement[bool]:
    """把可见性子句翻译为 SQL 条件（各子句之间为 OR）。"""
    moment = now or dt.datetime.now(tz=dt.UTC)
    conditions: list[ColumnElement[bool]] = []
    for clause in clauses:
        if clause.kind == "all":
            return true()
        if clause.kind == "college" and clause.value is not None:
            conditions.append(Archive.college_id == clause.value)
        elif clause.kind == "department" and clause.value is not None:
            conditions.append(Archive.department_id == clause.value)
        elif clause.kind == "uploader" and clause.value is not None:
            conditions.append(Archive.uploader_id == clause.value)
        elif clause.kind == "responsible" and clause.value is not None:
            conditions.append(Archive.responsible_user_id == clause.value)
        elif clause.kind == "grant" and clause.value is not None:
            conditions.append(
                exists().where(
                    ArchiveViewGrant.archive_id == Archive.id,
                    valid_grant_condition(user_id=clause.value, now=moment),
                )
            )
        elif clause.kind == "task_item_responsible" and clause.value is not None:
            conditions.append(
                exists().where(
                    ArchiveAnnualTaskItem.id == Archive.task_item_id,
                    ArchiveAnnualTaskItem.deleted_at.is_(None),
                    ArchiveAnnualTaskItem.responsible_user_id == clause.value,
                )
            )
        elif clause.kind == "member" and clause.value is not None:
            # Phase 70：本人是该项目档案的成员（负责人或协作人）即可见。
            conditions.append(
                exists().where(
                    ArchiveMember.archive_id == Archive.id,
                    ArchiveMember.user_id == clause.value,
                )
            )
        elif clause.kind == "exception_org" and clause.value is not None:
            # 数据范围例外（4.4）：档案所属学院或教研室命中例外节点即可见。
            conditions.append(
                or_(
                    Archive.college_id == clause.value,
                    Archive.department_id == clause.value,
                )
            )
        elif clause.kind == "unassigned_pool" and clause.value is not None:
            # 2026-11-17：院系级公共池 —— 本院内 `assign_status='unassigned'` 的档案对
            # 本院所有教研室主任可见（可认领），但别院的公共池仍然不可见。
            conditions.append(
                and_(
                    Archive.college_id == clause.value,
                    Archive.assign_status == "unassigned",
                )
            )
    if not conditions:
        return false()
    return or_(*conditions)


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #
def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _apply_filters(
    stmt: Select[Any],
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    include_deleted: bool = False,
    keyword: str | None = None,
    name: str | None = None,
    archive_no: str | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    year: int | None = None,
    responsible_user_id: int | None = None,
    uploader_id: int | None = None,
    file_type: str | None = None,
    status: str | None = None,
    assign_status: str | None = None,
    task_item_id: int | None = None,
    source: str | None = None,
    archive_type: str | None = None,
    conversion_status: str | None = None,
    scope_kind: str | None = None,
    check_level: str | None = None,
    created_from: dt.datetime | None = None,
    created_to: dt.datetime | None = None,
    now: dt.datetime | None = None,
    include_inactive_category: bool = False,
) -> Select[Any]:
    if not include_deleted:
        stmt = stmt.where(Archive.deleted_at.is_(None))
    # 2026-12-23 用户口径：停用栏目（`archive_category.status=0`）下的存量档案
    # 在「各个端」隐藏（档案中心 / 工作台 / 教师端我的档案）。
    # 不写死状态值：子查询即唯一口径（status=1 且未软删）。
    if not include_inactive_category:
        stmt = stmt.where(
            Archive.category_id.in_(
                select(ArchiveCategory.id).where(
                    ArchiveCategory.deleted_at.is_(None),
                    ArchiveCategory.status == 1,
                )
            )
        )
    # Phase 327：「档案检查」页要区分院系档案（department_id == college_id）与教研室档案
    if scope_kind == "college":
        stmt = stmt.where(Archive.department_id == Archive.college_id)
    elif scope_kind == "department":
        stmt = stmt.where(Archive.department_id != Archive.college_id)
    # Phase 346：「档案检查」页要能只看未评 / 只看某个等级。
    # 用 EXISTS 而不是 JOIN：JOIN 会在没有评分时过滤掉档案（`unrated` 反而查不到），
    # 且 `uq_archive_check_score_active` 已保证一份档案最多一条有效结论，不需要去重。
    if check_level:
        scored = select(ArchiveCheckScore.id).where(
            ArchiveCheckScore.archive_id == Archive.id,
            ArchiveCheckScore.deleted_at.is_(None),
        )
        if check_level == "unrated":
            stmt = stmt.where(~scored.exists())
        else:
            stmt = stmt.where(scored.where(ArchiveCheckScore.level == check_level).exists())
    if spec_clauses is not None:
        stmt = stmt.where(visibility_condition(spec_clauses, now=now))
    if keyword:
        pattern = f"%{_escape_like(keyword)}%"
        stmt = stmt.where(
            or_(
                Archive.name.ilike(pattern, escape="\\"),
                Archive.archive_no.ilike(pattern, escape="\\"),
            )
        )
    if name:
        stmt = stmt.where(Archive.name.ilike(f"%{_escape_like(name)}%", escape="\\"))
    if archive_no:
        stmt = stmt.where(Archive.archive_no.ilike(f"%{_escape_like(archive_no)}%", escape="\\"))
    if college_id is not None:
        stmt = stmt.where(Archive.college_id == college_id)
    if department_id is not None:
        stmt = stmt.where(Archive.department_id == department_id)
    if category_id is not None:
        stmt = stmt.where(Archive.category_id == category_id)
    if year is not None:
        stmt = stmt.where(Archive.year == year)
    if responsible_user_id is not None:
        stmt = stmt.where(Archive.responsible_user_id == responsible_user_id)
    if uploader_id is not None:
        stmt = stmt.where(Archive.uploader_id == uploader_id)
    if status == "unarchived":
        # Phase 37：「未归档」= 派生口径（草稿 + 审核中），**不是状态值**。
        # 列表筛选/统计分母共用同一份口径常量，避免两处各写一遍。
        stmt = stmt.where(Archive.status.in_(_UNARCHIVED_ARCHIVE_STATUSES))
    elif status == "rejected":
        # Phase 200 §2A：「已退回」= **审核结论**（review_record），不是 archive.status。
        # 前端筛选项的 `value` 仍是 `rejected`（深链 / 旧链接不变），但落到 SQL 上换了判据。
        stmt = stmt.where(rejected_by_latest_review())
    elif status == "deleted":
        # 高级搜索独立状态：只查软删除记录，不依赖原 archive.status 枚举
        stmt = stmt.where(Archive.deleted_at.is_not(None))
    elif status:
        stmt = stmt.where(Archive.status == status)
    # 2026-11-17：分配状态筛选（`unassigned` = 院系级公共池）。
    # 与 `status` **正交** —— 档案可以既「未分配」又「已归档」，两者能同时生效。
    if assign_status:
        stmt = stmt.where(Archive.assign_status == assign_status)
    if task_item_id is not None:
        stmt = stmt.where(Archive.task_item_id == task_item_id)
    # Phase 54：来源口径**统一为三种** —— manual 手工上传 / maintenance 维护生成 /
    # project 项目生成。
    # Phase 198：本分支与展示口径 `archive_service.archive_source()` **逐项等价**，
    # 且三支**严格互斥**（重叠数据只命中一个来源）。判定优先级：维护 > 项目 > 手工，
    # 与 `archive_source()` 的判断顺序一致（它先看 series_key / maintenance_item_id，
    # 再看 project_id，最后才把 task_item_id 归维护）。
    # 旧参数 annual / adhoc / task 及其 SQL 分支已删除：前端只发三值，留着只会再造分叉。
    if source == "maintenance":
        # 维护生成：series_key（新模型分组键）/ maintenance_item_id（存量）/
        # 旧任务链路 task_item_id（仅当**没有**同时挂项目时才算维护，见矩阵）
        stmt = stmt.where(
            or_(
                Archive.series_key.is_not(None),
                Archive.maintenance_item_id.is_not(None),
                and_(
                    Archive.task_item_id.is_not(None),
                    Archive.project_id.is_(None),
                ),
            )
        )
    elif source == "project":
        # 项目生成：挂项目，且不同时具备维护判据（保证与 maintenance 互斥）
        stmt = stmt.where(
            Archive.project_id.is_not(None),
            Archive.series_key.is_(None),
            Archive.maintenance_item_id.is_(None),
        )
    elif source == "manual":
        # 手工上传：四条归属列全空（原先漏了 series_key，导致新维护档案被当成手工上传）
        stmt = stmt.where(
            Archive.series_key.is_(None),
            Archive.maintenance_item_id.is_(None),
            Archive.project_id.is_(None),
            Archive.task_item_id.is_(None),
        )
    elif source:
        # 未知／已废弃的来源值：**显式拒绝**，不静默忽略 —— 静默忽略会让「筛选没生效」
        # 伪装成「筛选成功」，正是 Phase 198 要消灭的那类假象。接口层白名单
        # （`archive_service.SOURCE_FILTER_PATTERN`）已挡在 422，这里是纵深防御。
        raise ValueError(f"未知的档案来源：{source!r}")
    if archive_type:
        # Phase 34：档案类型收口（维护档案 / 项目档案，共表 archive.archive_type）
        stmt = stmt.where(Archive.archive_type == archive_type)
    if conversion_status:
        # 转换筛选：按当前版本的文件转换状态（与 file_type 同款子查询模式）
        stmt = stmt.where(
            Archive.current_version_id.in_(
                select(ArchiveVersion.id)
                .join(ArchiveFile, ArchiveFile.id == ArchiveVersion.file_id)
                .where(ArchiveFile.conversion_status == conversion_status)
            )
        )
    if file_type:
        stmt = stmt.where(
            Archive.current_version_id.in_(
                select(ArchiveVersion.id)
                .join(ArchiveFile, ArchiveFile.id == ArchiveVersion.file_id)
                .where(ArchiveFile.file_type == file_type)
            )
        )
    if created_from is not None:
        stmt = stmt.where(Archive.created_at >= created_from)
    if created_to is not None:
        stmt = stmt.where(Archive.created_at <= created_to)
    return stmt


async def search(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    page: int = 1,
    page_size: int = 20,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    **filters: Any,
) -> tuple[list[Archive], int]:
    stmt = _apply_filters(select(Archive), spec_clauses=spec_clauses, **filters)
    column = SORTABLE_COLUMNS.get(sort_by, Archive.created_at)
    # Phase 348：按负责人姓名 / 归属部门名 / 评级排序时需要 JOIN 对应表。
    # 用 outerjoin 而非 join：无该关联的档案仍保留在列表里（排在空值端）。
    join_spec = _SORT_JOINS.get(sort_by)
    if join_spec is not None:
        target, onclause = join_spec
        stmt = stmt.outerjoin(target, onclause)
    order = column.desc() if sort_order.lower() == "desc" else column.asc()
    stmt = stmt.order_by(order, Archive.id.asc())
    total = await session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    result = await session.execute(stmt.offset((page - 1) * page_size).limit(page_size))
    return list(result.scalars().all()), int(total)


async def list_all(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    limit: int = 10000,
    **filters: Any,
) -> list[Archive]:
    stmt = _apply_filters(select(Archive), spec_clauses=spec_clauses, **filters)
    stmt = stmt.order_by(Archive.year.desc(), Archive.id.asc()).limit(limit)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_by_id(
    session: AsyncSession, archive_id: int, *, include_deleted: bool = False
) -> Archive | None:
    stmt = select(Archive).where(Archive.id == archive_id)
    if not include_deleted:
        stmt = stmt.where(Archive.deleted_at.is_(None))
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def visible_by_ids(
    session: AsyncSession,
    archive_ids: list[int],
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
) -> list[Archive]:
    """按主键批量取**当前账号可见**的档案（Phase 233：催办前的越权校验）。

    与 `search` 用**同一个** `visibility_condition`：可见性只有一份口径，
    催办这种"写"动作尤其不能自己再拼一遍范围条件。
    """
    if not archive_ids:
        return []
    stmt = select(Archive).where(Archive.id.in_(archive_ids), Archive.deleted_at.is_(None))
    if spec_clauses is not None:
        stmt = stmt.where(visibility_condition(spec_clauses))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def by_ids(
    session: AsyncSession, archive_ids: list[int], *, include_deleted: bool = True
) -> list[Archive]:
    """按主键**批量**取档案（Phase 168：列表能力位装配，避免逐行查）。

    默认**包含已删除**：教师端材料可能指向已软删的档案，能力位要据此给出
    「不可下载 / 不可删除」，而不是让这一行凭空消失。
    """
    if not archive_ids:
        return []
    stmt = select(Archive).where(Archive.id.in_(archive_ids))
    if not include_deleted:
        stmt = stmt.where(Archive.deleted_at.is_(None))
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def lock_archive(session: AsyncSession, archive_id: int) -> Archive | None:
    """按主键加行锁读取档案，用于串行化新版本号分配。

    事务结束时锁自动释放；调用方必须在同一事务内完成 `max(version_no)` 读取与插入。
    """
    stmt = (
        select(Archive)
        .where(Archive.id == archive_id, Archive.deleted_at.is_(None))
        .with_for_update()
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def find_active_by_archive_no(
    session: AsyncSession,
    archive_no: str,
    *,
    college_id: int | None = None,
    college_scoped: bool = False,
    exclude_archive_id: int | None = None,
) -> Archive | None:
    """未删除范围内按编号查找；`college_scoped` 为真时按 (college_id, archive_no) 唯一。"""
    stmt = select(Archive).where(Archive.archive_no == archive_no, Archive.deleted_at.is_(None))
    if college_scoped:
        stmt = stmt.where(Archive.college_id == college_id)
    if exclude_archive_id is not None:
        stmt = stmt.where(Archive.id != exclude_archive_id)
    result = await session.execute(stmt.limit(1))
    return result.scalar_one_or_none()


async def create(session: AsyncSession, **fields: Any) -> Archive:
    archive = Archive(**fields)
    session.add(archive)
    await session.flush()
    return archive


async def bump_updated_at(session: AsyncSession, archive_id: int, *, when: dt.datetime) -> None:
    await session.execute(update(Archive).where(Archive.id == archive_id).values(updated_at=when))


async def soft_delete(session: AsyncSession, archive: Archive, *, when: dt.datetime) -> None:
    archive.deleted_at = when
    archive.updated_at = when
    await session.flush()


async def restore(session: AsyncSession, archive: Archive, *, when: dt.datetime) -> None:
    archive.deleted_at = None
    archive.updated_at = when
    await session.flush()


async def hard_delete(session: AsyncSession, archive_id: int) -> None:
    """物理删除档案记录；调用方需先清理版本、文件与授权。"""
    await session.execute(delete(Archive).where(Archive.id == archive_id))
    await session.flush()


async def count_versions(session: AsyncSession, archive_ids: list[int]) -> dict[int, int]:
    if not archive_ids:
        return {}
    stmt = (
        select(ArchiveVersion.archive_id, func.count())
        .where(ArchiveVersion.archive_id.in_(archive_ids), ArchiveVersion.deleted_at.is_(None))
        .group_by(ArchiveVersion.archive_id)
    )
    result = await session.execute(stmt)
    return {row[0]: int(row[1]) for row in result.all()}


# 「未归档档案」= 尚未归档且本人负责或上传，Phase 23 阶段四 4.1 建立、Phase 31 收口。
# Phase 31：**未归档是派生查询口径，不是状态**。公式固定为
#   draft（草稿）+ submitted（审核中）= 非 archived/void 且未软删除。
# Phase 200 §2A：`rejected` 从公式里剔除 —— 退回不再写 `archive.status='rejected'`
# （首次提交退回落 `draft`、删除/修改退回回原状态），它已经不是一种存活状态。
_UNARCHIVED_ARCHIVE_STATUSES = (
    str(ArchiveStatus.DRAFT),
    str(ArchiveStatus.SUBMITTED),
)

# Phase 200 §2A：**「已退回」不再是状态值，而是一次审核结论**。
#
# 退回时 `archive.review_kind` 一律被清空（它表达的是「待审中的审核类型」），所以档案行
# 上**没有任何**「退回过」的痕迹 —— 唯一留痕在 `review_record`（Phase 200 §6.5 的唯一写入口）。
# 因此筛选取「该档案**最近一条**审核记录的结论是退回」：
#   - `reject`       首次提交 / 删除申请的退回（Phase 200 起删除退回也走这条 action）
#   - `amend_reject` 归档后修改的退回（档案仍为 archived）
# 再叠加「档案已不在审核中」：退回后又提交的档案属于「审核中」，不该同时出现在「已退回」。
_REJECTED_REVIEW_ACTIONS = ("reject", "amend_reject")
_REJECTED_VISIBLE_STATUSES = (str(ArchiveStatus.DRAFT), str(ArchiveStatus.ARCHIVED))


def rejected_by_latest_review() -> ColumnElement[bool]:
    """「已退回」筛选条件：最近一条审核记录是退回，且档案已离开审核中。

    `correlate(Archive)` 是**必须**的：两段子查询都只引用 `archive.id` 做关联、不把
    `archive` 放进自己的 FROM。不写死的话 SQLAlchemy 会「自动关联」到把 `archive` 从
    FROM 里剔除（子句被单独编译时更会直接报 `no FROM clauses`）。
    """
    latest_review_id = (
        select(func.max(ReviewRecord.id))
        .where(ReviewRecord.archive_id == Archive.id)
        .correlate(Archive)
        .scalar_subquery()
    )
    return and_(
        Archive.status.in_(_REJECTED_VISIBLE_STATUSES),
        exists(
            select(ReviewRecord.id)
            .where(
                ReviewRecord.archive_id == Archive.id,
                ReviewRecord.id == latest_review_id,
                ReviewRecord.action.in_(_REJECTED_REVIEW_ACTIONS),
            )
            .correlate(Archive)
        ),
    )


async def count_unarchived_for_user(session: AsyncSession, user_id: int) -> int:
    """某人名下未归档（草稿 / 审核中 / 已退回）的档案数（人员删除前的交接前置检查）。"""
    stmt = (
        select(func.count())
        .select_from(Archive)
        .where(
            Archive.deleted_at.is_(None),
            Archive.status.in_(_UNARCHIVED_ARCHIVE_STATUSES),
            or_(
                Archive.responsible_user_id == user_id,
                Archive.uploader_id == user_id,
            ),
        )
    )
    return int(await session.scalar(stmt) or 0)


# --------------------------------------------------------------------------- #
# 责任视图聚合
# --------------------------------------------------------------------------- #
async def archive_counts_by_responsible(
    session: AsyncSession,
    *,
    spec_clauses: tuple[VisibilityClause, ...] | None = None,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
    now: dt.datetime | None = None,
) -> dict[int, int]:
    stmt = _apply_filters(
        select(Archive.responsible_user_id, func.count()),
        spec_clauses=spec_clauses,
        year=year,
        college_id=college_id,
        department_id=department_id,
        category_id=category_id,
        now=now,
    ).group_by(Archive.responsible_user_id)
    result = await session.execute(stmt)
    return {row[0]: int(row[1]) for row in result.all()}


async def task_item_counts_by_responsible(
    session: AsyncSession,
    *,
    data_scope: DataScope,
    scope_college_id: int | None = None,
    scope_department_id: int | None = None,
    scope_user_id: int | None = None,
    year: int | None = None,
    college_id: int | None = None,
    department_id: int | None = None,
    category_id: int | None = None,
) -> dict[int, tuple[int, int]]:
    """按负责人聚合任务项的 (应提交, 已提交)，口径与任务重算一致。"""
    stmt = (
        select(
            ArchiveAnnualTaskItem.responsible_user_id,
            func.count(
                case(
                    (~ArchiveAnnualTaskItem.status.in_(_EXCLUDED_FOR_REQUIRED), 1),
                    else_=None,
                )
            ),
            func.count(
                case(
                    (ArchiveAnnualTaskItem.status.in_(_SUBMITTED_ITEM_STATUSES), 1),
                    else_=None,
                )
            ),
        )
        .join(ArchiveAnnualTask, ArchiveAnnualTask.id == ArchiveAnnualTaskItem.task_id)
        .where(
            ArchiveAnnualTaskItem.deleted_at.is_(None),
            ArchiveAnnualTask.deleted_at.is_(None),
        )
        .group_by(ArchiveAnnualTaskItem.responsible_user_id)
    )
    if data_scope == DataScope.COLLEGE:
        stmt = stmt.where(ArchiveAnnualTask.college_id == (scope_college_id or -1))
    elif data_scope == DataScope.DEPARTMENT:
        stmt = stmt.where(ArchiveAnnualTask.department_id == (scope_department_id or -1))
    elif data_scope == DataScope.SELF:
        stmt = stmt.where(ArchiveAnnualTaskItem.responsible_user_id == (scope_user_id or -1))
    if year is not None:
        stmt = stmt.where(ArchiveAnnualTask.year == year)
    if college_id is not None:
        stmt = stmt.where(ArchiveAnnualTask.college_id == college_id)
    if department_id is not None:
        stmt = stmt.where(ArchiveAnnualTask.department_id == department_id)
    if category_id is not None:
        stmt = stmt.where(ArchiveAnnualTask.category_id == category_id)
    result = await session.execute(stmt)
    return {row[0]: (int(row[1]), int(row[2])) for row in result.all()}


async def location_by_user(session: AsyncSession, user_ids: list[int]) -> dict[int, tuple[Any, Any]]:
    """取用户所属 (college_id, department_id)，用于责任视图展示。"""
    from app.models.user import User

    valid = [uid for uid in user_ids if uid]
    if not valid:
        return {}
    stmt = select(User.id, User.college_id, User.department_id).where(User.id.in_(valid))
    result = await session.execute(stmt)
    return {row[0]: (row[1], row[2]) for row in result.all()}


async def exists_active_by_task_item(session: AsyncSession, task_item_id: int) -> bool:
    stmt = select(Archive.id).where(
        Archive.task_item_id == task_item_id, Archive.deleted_at.is_(None)
    )
    return (await session.execute(stmt.limit(1))).scalar_one_or_none() is not None


__all__ = [
    "CLAUSE_KINDS",
    "SORTABLE_COLUMNS",
    "VisibilityClause",
    "archive_counts_by_responsible",
    "bump_updated_at",
    "count_versions",
    "create",
    "exists_active_by_task_item",
    "find_active_by_archive_no",
    "get_by_id",
    "hard_delete",
    "list_all",
    "location_by_user",
    "lock_archive",
    "restore",
    "search",
    "soft_delete",
    "task_item_counts_by_responsible",
    "visibility_condition",
]
