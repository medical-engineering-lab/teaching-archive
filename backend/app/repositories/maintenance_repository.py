"""教师档案维护链路持久化（Phase 24）。

只放 SQL，不做权限与业务判定（数据范围由服务层施加）。

链路：
`form_entry` → `task_batch` → `department_task` → `maintenance_assignment`
→ `maintenance_item` → `archive`（落库）
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.models.archive import Archive
from app.models.category import ArchiveCategory
from app.models.enums import ArchiveType
from app.models.form import ArchiveForm, FormCatalogTopic
from app.models.maintenance import (
    DepartmentTask,
    FormEntry,
    MaintenanceAssignment,
    MaintenanceItem,
    TaskBatch,
)

# --------------------------------------------------------------------------
# form_entry（表格词条 · Phase 30 起为维护口径唯一入口）
# --------------------------------------------------------------------------


def _entry_search(
    *,
    keyword: str | None = None,
    form_no: str | None = None,
    topic_id: int | None = None,
    owner_level: str | None = None,
    mode: str | None = None,
    frequency: str | None = None,
    active_only: bool = False,
) -> Select:
    """词条码主表查询（Phase 30：以 `form_entry` 为唯一主对象，只关联 `archive_form` 取展示列）。

    排序按**原表号自然序**（`14-1` 排在 `14` 之后、`18-1` 之前 `18-4` 在 `19` 之前），
    不用字符串序；未关联原表的行用哨兵号排最后。
    """
    stmt = (
        select(FormEntry, ArchiveForm)
        .outerjoin(ArchiveForm, ArchiveForm.id == FormEntry.form_id)
        .order_by(
            func.cast(
                func.nullif(func.split_part(ArchiveForm.form_no, "-", 1), ""), sa.Integer
            ),
            func.cast(
                func.nullif(func.split_part(ArchiveForm.form_no, "-", 2), ""), sa.Integer
            ),
            FormEntry.entry_code,
        )
    )
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(
            FormEntry.title.ilike(like)
            | FormEntry.entry_code.ilike(like)
            | ArchiveForm.form_no.ilike(like)
            | ArchiveForm.name.ilike(like)
        )
    if form_no:
        stmt = stmt.where(ArchiveForm.form_no == form_no.strip())
    if topic_id:
        # 主题是 form↔topic 多对多，过滤时才 join，避免无筛选时重复行
        stmt = stmt.join(
            FormCatalogTopic, FormCatalogTopic.form_id == FormEntry.form_id
        ).where(FormCatalogTopic.topic_id == int(topic_id))
    if owner_level:
        stmt = stmt.where(FormEntry.owner_level == owner_level)
    if mode:
        stmt = stmt.where(FormEntry.maintenance_mode == mode)
    if frequency:
        stmt = stmt.where(FormEntry.frequency_override == frequency)
    if active_only:
        stmt = stmt.where(FormEntry.active.is_(True))
    return stmt


async def entry_page(
    session: AsyncSession,
    *,
    keyword: str | None = None,
    form_no: str | None = None,
    topic_id: int | None = None,
    owner_level: str | None = None,
    mode: str | None = None,
    frequency: str | None = None,
    active_only: bool = False,
    offset: int,
    limit: int,
) -> tuple[list[FormEntry], int]:
    stmt = _entry_search(
        keyword=keyword,
        form_no=form_no,
        topic_id=topic_id,
        owner_level=owner_level,
        mode=mode,
        frequency=frequency,
        active_only=active_only,
    )
    total = int(
        await session.scalar(select(func.count()).select_from(stmt.subquery()))
    )
    rows = list((await session.scalars(stmt.offset(offset).limit(limit))).all())
    # outerjoin 后每行是 (FormEntry, ArchiveForm) 元组，回吐主对象
    return [row[0] for row in rows], total


async def entry_options(
    session: AsyncSession,
    *,
    owner_level: str | None = None,
    mode: str | None = None,
    active_only: bool = True,
) -> list[FormEntry]:
    """配置用词条下拉（Phase 30 §3.5）：按归属层级 / 维护方式预筛，供学院发布、教研室配置、直发个人复用。"""
    stmt = _entry_search(
        owner_level=owner_level, mode=mode, active_only=active_only
    )
    return list((await session.scalars(stmt)).all())


async def entry_ref_counts(session: AsyncSession, entry_id: int) -> dict[str, int]:
    """词条的引用计数（Phase 30 §3.6）：只统计不删除的依据。"""
    assignment = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceAssignment)
            .where(MaintenanceAssignment.entry_id == int(entry_id))
        )
        or 0
    )
    item = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(MaintenanceItem.entry_id == int(entry_id))
        )
        or 0
    )
    return {"assignment": assignment, "item": item}


async def entry_get(session: AsyncSession, entry_id: int) -> FormEntry | None:
    return await session.get(FormEntry, entry_id)


async def entry_create(session: AsyncSession, entry: FormEntry) -> FormEntry:
    session.add(entry)
    return entry


async def entry_update(session: AsyncSession, entry: FormEntry, fields: dict[str, Any]) -> None:
    for key, value in fields.items():
        setattr(entry, key, value)


async def entry_delete(session: AsyncSession, entry: FormEntry) -> None:
    await session.delete(entry)


async def entry_code_exists(session: AsyncSession, code: str) -> bool:
    exists = await session.scalar(
        select(func.count()).select_from(FormEntry).where(FormEntry.entry_code == code)
    )
    return bool(exists)


# --------------------------------------------------------------------------
# task_batch（学院任务）
# --------------------------------------------------------------------------


async def batch_create(session: AsyncSession, **fields: Any) -> TaskBatch:
    batch = TaskBatch(**fields)
    session.add(batch)
    return batch


async def batch_get(session: AsyncSession, batch_id: int) -> TaskBatch | None:
    return await session.get(TaskBatch, batch_id)


def _batch_stmt(
    *,
    college_id: int | None = None,
    year: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
) -> Select:
    stmt = select(TaskBatch).order_by(TaskBatch.year.desc(), TaskBatch.id.desc())
    if college_id is not None:
        stmt = stmt.where(TaskBatch.college_id == college_id)
    if year is not None:
        stmt = stmt.where(TaskBatch.year == year)
    if status:
        stmt = stmt.where(TaskBatch.status == status)
    if keyword:
        like = f"%{keyword.strip()}%"
        stmt = stmt.where(TaskBatch.title.ilike(like) | TaskBatch.batch_no.ilike(like))
    return stmt


async def batch_page(
    session: AsyncSession,
    *,
    college_id: int | None = None,
    year: int | None = None,
    status: str | None = None,
    keyword: str | None = None,
    offset: int,
    limit: int,
) -> tuple[list[TaskBatch], int]:
    stmt = _batch_stmt(
        college_id=college_id, year=year, status=status, keyword=keyword
    )
    total = int(
        await session.scalar(select(func.count()).select_from(stmt.subquery()))
    )
    rows = list((await session.scalars(stmt.offset(offset).limit(limit))).all())
    return rows, total


async def batch_update(
    session: AsyncSession, batch: TaskBatch, fields: dict[str, Any]
) -> TaskBatch:
    for key, value in fields.items():
        setattr(batch, key, value)
    return batch


async def batch_no_exists(session: AsyncSession, batch_no: str) -> bool:
    exists = await session.scalar(
        select(func.count()).select_from(TaskBatch).where(TaskBatch.batch_no == batch_no)
    )
    return bool(exists)


# --------------------------------------------------------------------------
# department_task（教研室任务）
# --------------------------------------------------------------------------


async def dept_task_create(session: AsyncSession, **fields: Any) -> DepartmentTask:
    task = DepartmentTask(**fields)
    session.add(task)
    return task


async def dept_task_get(session: AsyncSession, task_id: int) -> DepartmentTask | None:
    return await session.get(DepartmentTask, task_id)


async def dept_task_exists(
    session: AsyncSession, *, batch_id: int, department_id: int
) -> bool:
    exists = await session.scalar(
        select(func.count())
        .select_from(DepartmentTask)
        .where(
            DepartmentTask.batch_id == batch_id,
            DepartmentTask.department_id == department_id,
        )
    )
    return bool(exists)


def _dept_task_stmt(
    *,
    batch_id: int | None = None,
    department_id: int | None = None,
    college_id: int | None = None,
    status: str | None = None,
) -> Select:
    stmt = select(DepartmentTask).order_by(DepartmentTask.id.desc())
    if batch_id is not None:
        stmt = stmt.where(DepartmentTask.batch_id == batch_id)
    if department_id is not None:
        stmt = stmt.where(DepartmentTask.department_id == department_id)
    if college_id is not None:
        stmt = stmt.where(DepartmentTask.college_id == college_id)
    if status:
        stmt = stmt.where(DepartmentTask.status == status)
    return stmt


async def dept_task_page(
    session: AsyncSession,
    *,
    batch_id: int | None = None,
    department_id: int | None = None,
    college_id: int | None = None,
    status: str | None = None,
    offset: int,
    limit: int,
) -> tuple[list[DepartmentTask], int]:
    stmt = _dept_task_stmt(
        batch_id=batch_id,
        department_id=department_id,
        college_id=college_id,
        status=status,
    )
    total = int(
        await session.scalar(select(func.count()).select_from(stmt.subquery()))
    )
    rows = list((await session.scalars(stmt.offset(offset).limit(limit))).all())
    return rows, total


async def dept_task_update(
    session: AsyncSession, task: DepartmentTask, fields: dict[str, Any]
) -> DepartmentTask:
    for key, value in fields.items():
        setattr(task, key, value)
    return task


# --------------------------------------------------------------------------
# maintenance_assignment（教师维护配置）
# --------------------------------------------------------------------------


async def assignment_create(session: AsyncSession, **fields: Any) -> MaintenanceAssignment:
    assignment = MaintenanceAssignment(**fields)
    session.add(assignment)
    return assignment


async def assignment_get(
    session: AsyncSession, assignment_id: int
) -> MaintenanceAssignment | None:
    return await session.get(MaintenanceAssignment, assignment_id)


def _assignment_stmt(*, department_task_id: int | None = None, user_id: int | None = None) -> Select:
    stmt = select(MaintenanceAssignment).order_by(MaintenanceAssignment.id.desc())
    if department_task_id is not None:
        stmt = stmt.where(MaintenanceAssignment.department_task_id == department_task_id)
    if user_id is not None:
        stmt = stmt.where(MaintenanceAssignment.user_id == user_id)
    return stmt


async def assignment_page(
    session: AsyncSession,
    *,
    department_task_id: int | None = None,
    user_id: int | None = None,
    offset: int,
    limit: int,
) -> tuple[list[MaintenanceAssignment], int]:
    stmt = _assignment_stmt(department_task_id=department_task_id, user_id=user_id)
    total = int(
        await session.scalar(select(func.count()).select_from(stmt.subquery()))
    )
    rows = list((await session.scalars(stmt.offset(offset).limit(limit))).all())
    return rows, total


async def assignment_update(
    session: AsyncSession,
    assignment: MaintenanceAssignment,
    fields: dict[str, Any],
) -> MaintenanceAssignment:
    for key, value in fields.items():
        setattr(assignment, key, value)
    return assignment


async def assignment_exists(
    session: AsyncSession,
    *,
    department_task_id: int | None,
    user_id: int,
    form_id: int | None,
) -> bool:
    """同配置是否已存在。

    Phase 43：`department_task_id` 允许为空（**无任务直配** / 学院直发个人），
    此时按 `department_task_id IS NULL` 判重 —— 与既有「学院直发」链路口径一致，
    保证同一个人同一张表只生成一条维护配置（重复保存幂等）。
    """
    conditions = [
        MaintenanceAssignment.user_id == user_id,
        # Phase 49：form_id 可空（仅附件维护）—— 判重必须用 IS NULL，`== None` 永假
        (
            MaintenanceAssignment.form_id.is_(None)
            if form_id is None
            else MaintenanceAssignment.form_id == form_id
        ),
    ]
    if department_task_id is None:
        conditions.append(MaintenanceAssignment.department_task_id.is_(None))
    else:
        conditions.append(MaintenanceAssignment.department_task_id == department_task_id)
    # 2026-10-05：排除挂在**项目档案**上的配置 —— 同一教师在项目里配过的表，
    # 不应阻止他另建一份「我维护的档案」。
    conditions.append(
        MaintenanceAssignment.id.not_in(
            select(MaintenanceItem.assignment_id)
            .join(Archive, Archive.id == MaintenanceItem.archive_id)
            .where(
                MaintenanceItem.assignment_id.is_not(None),
                Archive.archive_type == str(ArchiveType.PROJECT),
            )
        )
    )
    exists = await session.scalar(
        select(func.count()).select_from(MaintenanceAssignment).where(*conditions)
    )
    return bool(exists)


async def assignment_find_self(
    session: AsyncSession, *, user_id: int, form_id: int | None
) -> MaintenanceAssignment | None:
    """取本人在「我维护的档案」链路的配置行（**含已撤销**），用于去重 / 终态判断。

    口径与 `assignment_exists` 一致（department_task_id IS NULL 且非项目档案）。

    Phase 165D：这里**不再**用于「复活」—— 复活已整体移除。真正的判重交给
    `maintenance_dedupe` 的 scope 判据（教师 + 表 + 学院 + 教研室 × 档案状态）；
    本函数只回答「有没有一行同人同表的自建配置」，供 Phase 98 §2 自愈分支判断要不要补 item。
    """
    conditions = [
        MaintenanceAssignment.department_task_id.is_(None),
        MaintenanceAssignment.user_id == int(user_id),
        (
            MaintenanceAssignment.form_id.is_(None)
            if form_id is None
            else MaintenanceAssignment.form_id == int(form_id)
        ),
        MaintenanceAssignment.id.not_in(
            select(MaintenanceItem.assignment_id)
            .join(Archive, Archive.id == MaintenanceItem.archive_id)
            .where(
                MaintenanceItem.assignment_id.is_not(None),
                Archive.archive_type == str(ArchiveType.PROJECT),
            )
        ),
    ]
    return await session.scalar(
        select(MaintenanceAssignment)
        .where(*conditions)
        .order_by(MaintenanceAssignment.id.desc())
        .limit(1)
    )


# --------------------------------------------------------------------------
# maintenance_item（教师实际维护项）
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ScopeCandidate:
    """「同一个维护范围」的一行候选（Phase 165B）。

    一条档案可能挂多条材料，所以这里是 **(item, archive) 组合**，不是「一条档案一行」——
    判据要按材料状态逐行裁决（一条归档档案里可能既有已提交材料、又有一条没做完的）。
    """

    item_id: int
    item_status: str | None
    deadline: dt.date | None
    archive_id: int | None
    archive_status: str | None
    archive_no: str | None
    archive_deleted: bool
    #: 这条 item 挂的配置行状态（`active` / `cancelled` …）。判定「正常在办」要用：
    #: 「配置已撤销、档案还开着」是历史坏账，不能报成 skipped。
    assignment_status: str | None = None
    #: Phase 171：材料对应的表（`None` = 仅附件）。批量配置器按它把候选分组到各张表。
    form_id: int | None = None


async def list_scope_candidates(
    session: AsyncSession,
    *,
    teacher_id: int,
    form_id: int | None,
    college_id: int,
    department_id: int,
) -> list[ScopeCandidate]:
    """列出「这位教师 + 这张表 + 这个组织」下所有可能挡路的 (item, archive) 行。

    Phase 165B。判据维度（**不含** `year` / `term` —— 跨学年草稿是另一单）：

    ```text
    maintenance_scope = (teacher_id, form_id, college_id, department_id)
    ```

    两个分支合起来才是完整候选集，缺一不可：

    1. **还没建档的配置**（`archive_id IS NULL`）—— 只能按 `item` 自己的组织字段判归属；
       这里要求 `assignment_id IS NOT NULL`：`assignment_id` 也是空的 item 是「待挂接的
       游离材料」（Phase 98 §2 自愈的输入），不是一份配置，拿它挡人会让配置永远建不出来。
    2. **已建档的** —— 按 `archive` 的实际业务归属判（`responsible_user_id` /
       `college_id` / `department_id`），不用 assignment / item 上的字段：
       那两处可能因为改派漂移过，档案自己的归属才是事实。

    两条硬口径：

    - `archive.archive_type = 'MAINTENANCE'`：项目档案上的同表配置与本通道互不干扰；
    - 已软删的档案照样返回（`archive_deleted=True`），交给纯函数放行 ——
      在 SQL 里过滤掉会让「软删后能不能重建」这条判据散成两处；
      物理删除的档 `archive_id` 会被 FK 置空 → 落到分支 1 的 `archive_id IS NULL` 之外
      （`mi.archive_id` 非空、`a.id` 为空 → 两个分支都不命中）= 自然不会挡路。

    不做优先级排序 —— 那是 `maintenance_dedupe.hit_priority()` 的事，
    仓库层只负责「把候选捞全」。
    """
    stmt = (
        _candidates_select()
        .where(
            # 表：`form_id IS NULL`（仅附件）必须用 IS NULL 比，`== None` 永假
            (
                MaintenanceItem.form_id.is_(None)
                if form_id is None
                else MaintenanceItem.form_id == int(form_id)
            ),
            _scope_owner_condition(
                teacher_id=teacher_id,
                college_id=college_id,
                department_id=department_id,
            ),
        )
        .order_by(MaintenanceItem.id.desc())
    )
    return _to_candidates((await session.execute(stmt)).all())


async def list_scope_candidates_by_org(
    session: AsyncSession, *, teacher_id: int, college_id: int, department_id: int
) -> list[ScopeCandidate]:
    """Phase 171：**不带表单条件**的候选集 —— 一次捞回该教师 + 组织的全部历史。

    批量配置器要同时算 80+ 张表的状态。逐表调 `list_scope_candidates()` 会变成
    80+ 次查询（N+1），而且每张表都要重复一遍 scope 条件；这里一次取回，
    调用方按 `ScopeCandidate.form_id` 分组即可。

    判据**没有变**：仍是 `_scope_owner_condition()`、仍只含
    `archive_type = MAINTENANCE`、仍把软删档案原样返回；每组的裁决仍走
    `maintenance_dedupe.pick_blocking_hit()` / `config_option_state()`。
    """
    stmt = (
        _candidates_select()
        .where(
            _scope_owner_condition(
                teacher_id=teacher_id,
                college_id=college_id,
                department_id=department_id,
            )
        )
        .order_by(MaintenanceItem.id.desc())
    )
    return _to_candidates((await session.execute(stmt)).all())


def _scope_owner_condition(
    *, teacher_id: int, college_id: int, department_id: int
) -> Any:
    """「这条材料 / 档案属于这位教师 + 这个组织」的候选条件（Phase 165B）。

    两个分支缺一不可，口径见 `list_scope_candidates` 的文档。Phase 171 的单表入口
    与批量入口共用这一段，避免两条路各写一份归属条件。
    """
    return or_(
        # ① 配置了但还没建档 → 按 item 的组织判归属
        sa.and_(
            MaintenanceItem.archive_id.is_(None),
            MaintenanceItem.assignment_id.is_not(None),
            MaintenanceItem.user_id == int(teacher_id),
            MaintenanceItem.college_id == int(college_id),
            MaintenanceItem.department_id == int(department_id),
        ),
        # ② 已建档 → 按档案的组织判归属
        sa.and_(
            Archive.id.is_not(None),
            Archive.archive_type == str(ArchiveType.MAINTENANCE),
            Archive.responsible_user_id == int(teacher_id),
            Archive.college_id == int(college_id),
            Archive.department_id == int(department_id),
        ),
    )


def _candidates_select() -> Select[Any]:
    """候选行的统一投影（单表 / 批量两个入口共用，列顺序与 `_to_candidates` 绑定）。"""
    return (
        select(
            MaintenanceItem.id,
            MaintenanceItem.status,
            MaintenanceItem.deadline,
            Archive.id,
            Archive.status,
            Archive.archive_no,
            Archive.deleted_at,
            MaintenanceAssignment.status,
            MaintenanceItem.form_id,
        )
        .outerjoin(Archive, Archive.id == MaintenanceItem.archive_id)
        .outerjoin(
            MaintenanceAssignment,
            MaintenanceAssignment.id == MaintenanceItem.assignment_id,
        )
    )


def _to_candidates(rows: Any) -> list[ScopeCandidate]:
    return [
        ScopeCandidate(
            item_id=int(row[0]),
            item_status=str(row[1]) if row[1] is not None else None,
            deadline=row[2],
            archive_id=int(row[3]) if row[3] is not None else None,
            archive_status=str(row[4]) if row[4] is not None else None,
            archive_no=str(row[5]) if row[5] is not None else None,
            archive_deleted=row[6] is not None,
            assignment_status=str(row[7]) if row[7] is not None else None,
            form_id=int(row[8]) if row[8] is not None else None,
        )
        for row in rows
    ]


async def item_create(session: AsyncSession, **fields: Any) -> MaintenanceItem:
    # 2026-10-05 修复：一个配置行只能有一条维护项（DB 唯一约束 uq_maintenance_item_assignment），
    # 重复创建会直接 IntegrityError 500。这里做幂等：已有则直接返回，避免二次插入。
    assignment_id = fields.get("assignment_id")
    if assignment_id is not None:
        existing = await session.scalar(
            select(MaintenanceItem).where(
                MaintenanceItem.assignment_id == int(assignment_id)
            )
        )
        if existing is not None:
            return existing
    item = MaintenanceItem(**fields)
    session.add(item)
    return item


async def item_get(session: AsyncSession, item_id: int) -> MaintenanceItem | None:
    return await session.get(MaintenanceItem, item_id)


def _item_stmt(*, user_id: int | None = None, form_id: int | None = None) -> Select:
    stmt = select(MaintenanceItem).order_by(MaintenanceItem.id.desc())
    if user_id is not None:
        stmt = stmt.where(MaintenanceItem.user_id == user_id)
    if form_id is not None:
        stmt = stmt.where(MaintenanceItem.form_id == form_id)
    return stmt


def _visible_category_ids_subquery() -> Select[Any]:
    """启用中栏目（`status=1` 且未软删）的 id 子查询（2026-12-23 用户口径）。

    用户截图：「T18-4 外聘教师任课情况这个表各个端都隐藏暂时不用」—— 停用栏目
    （`archive_category.status=0`）下的存量档案/材料不能再出现在教师端「我的档案」
    与工作台统计里。**不在查询里再写一遍状态值**：子查询即唯一口径。
    """
    return select(ArchiveCategory.id).where(
        ArchiveCategory.deleted_at.is_(None),
        ArchiveCategory.status == 1,
    )


async def item_page(
    session: AsyncSession,
    *,
    user_id: int | None = None,
    form_id: int | None = None,
    status: str | None = None,
    offset: int,
    limit: int,
) -> tuple[list[MaintenanceItem], int]:
    stmt = _item_stmt(user_id=user_id, form_id=form_id)
    if status:
        stmt = stmt.where(MaintenanceItem.status == status)
    else:
        # 2026-10-06 修复：默认**不返回已作废材料**。
        # 作废（cancelled）不等于待办，此前会把作废材料继续列进
        # 「我维护中的档案」/工作台汇总，点进去又 404（档案已清）。
        # 需要看/撤销作废时走详情（`item_get`）或管理端入口，不经本列表。
        stmt = stmt.where(MaintenanceItem.status != "cancelled")
    # 2026-12-23：停用栏目下的存量材料不进「我的档案」/工作台统计。
    # 维护项没有 category_id，经 archive.category_id 反查；无档案的行（历史孤儿）不拦。
    visible_category_ids = _visible_category_ids_subquery()
    category_id_of_item = (
        select(Archive.category_id)
        .where(Archive.id == MaintenanceItem.archive_id)
        .scalar_subquery()
    )
    stmt = stmt.where(
        or_(
            MaintenanceItem.archive_id.is_(None),
            category_id_of_item.in_(visible_category_ids),
        )
    )
    total = int(
        await session.scalar(select(func.count()).select_from(stmt.subquery()))
    )
    rows = list((await session.scalars(stmt.offset(offset).limit(limit))).all())
    return rows, total


async def item_update(
    session: AsyncSession, item: MaintenanceItem, fields: dict[str, Any]
) -> MaintenanceItem:
    for key, value in fields.items():
        setattr(item, key, value)
    return item


async def item_exists_for_assignment(
    session: AsyncSession, assignment_id: int
) -> bool:
    exists = await session.scalar(
        select(func.count())
        .select_from(MaintenanceItem)
        .where(MaintenanceItem.assignment_id == assignment_id)
    )
    return bool(exists)


# --------------------------------------------------------------------------
# 进度汇总（D4：只服务维护进度，不与任务完成率混算）
# --------------------------------------------------------------------------


async def dept_progress(
    session: AsyncSession, *, department_task_id: int, department_id: int
) -> dict[str, int]:
    """本教研室维护项状态桶计数（不参与任何既有任务统计口径）。"""
    buckets = ("pending", "submitted", "reviewing", "rejected", "completed", "archived")
    rows = (
        await session.execute(
            select(MaintenanceItem.status, func.count())
            .where(
                MaintenanceItem.department_id == department_id,
                MaintenanceItem.assignment_id.in_(
                    select(MaintenanceAssignment.id).where(
                        MaintenanceAssignment.department_task_id == department_task_id
                    )
                ),
            )
            .group_by(MaintenanceItem.status)
        )
    ).all()
    result: dict[str, int] = {bucket: 0 for bucket in buckets}
    result["total"] = 0
    for status, count in rows:
        key = str(status)
        result[key] = int(count)
        result["total"] += int(count)
    return result


async def batch_progress(
    session: AsyncSession, *, batch_id: int, college_id: int
) -> dict[str, Any]:
    """学院任务视角：涉及的教研室数 + 各自维护项进度。"""
    dept_ids = await session.scalars(
        select(DepartmentTask.department_id).where(DepartmentTask.batch_id == batch_id)
    )
    dept_list = list(dept_ids)
    total_items = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(
                MaintenanceItem.college_id == college_id,
                MaintenanceItem.assignment_id.in_(
                    select(MaintenanceAssignment.id).where(
                        MaintenanceAssignment.department_task_id.in_(
                            select(DepartmentTask.id).where(
                                DepartmentTask.batch_id == batch_id
                            )
                        )
                    )
                ),
            )
        )
    )
    done_items = int(
        await session.scalar(
            select(func.count())
            .select_from(MaintenanceItem)
            .where(
                MaintenanceItem.college_id == college_id,
                MaintenanceItem.status.in_(("completed", "archived")),
                MaintenanceItem.assignment_id.in_(
                    select(MaintenanceAssignment.id).where(
                        MaintenanceAssignment.department_task_id.in_(
                            select(DepartmentTask.id).where(
                                DepartmentTask.batch_id == batch_id
                            )
                        )
                    )
                ),
            )
        )
    )
    dept_progress_map: dict[int, dict[str, int]] = {}
    for dept_id in dept_list:
        dept_progress_map[int(dept_id)] = await dept_progress(
            session, department_task_id=batch_id, department_id=int(dept_id)
        )
    return {
        "batch_id": batch_id,
        "department_count": len(dept_list),
        "total_items": total_items,
        "done_items": done_items,
        "by_department": dept_progress_map,
        "today": dt.date.today().isoformat(),
    }
