"""档案检查服务（Phase 346）。

职责边界（一句话）：**只往 `archive_check_score` 写，绝不改档案本身**。

```text
为什么不复用审核链（review_record / archive.status）：
  审核回答"能不能归档"，检查回答"做得怎么样"。把评分塞进状态机会导致
  "检查员把档案打回草稿"这种荒谬结果 —— 检查员连 archive:update 都没有。

统计口径（三处必须一致，改一处就要改另两处）：
  ① 分母 = 该范围内**未删除**的全部档案（含草稿 / 待审核 / 已归档，
     不含已作废；作废档案不是"该做没做"，算进去会把合格率压低）；
  ② `checked` = 有未删除评分记录的档案数（唯一索引保证一份档案最多一条）；
  ③ `A/B/C/D` 四档相加 == `checked`，`checked + unchecked == total`。
```

可见范围：统计与列表都按 `principal.data_scope` 收敛 —— 档案检查员是 COLLEGE，
只看得到本院；超管（ALL）看全部。**不复用** `visibility_clauses()`，因为那个函数
面向"个人也能看到自己上传的档案"，而检查统计要的是**组织全集**（一份档案
不会因为是某个人上传的就被单独划出来）。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import Select, and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import ErrorCode, bad_request, forbidden, not_found
from app.models.archive import Archive
from app.models.archive_check import CHECK_LEVEL_LABELS, ArchiveCheckScore
from app.models.department import Department
from app.models.enums import ArchiveStatus, DataScope
from app.models.user import User
from app.schemas.archive_check import (
    ArchiveCheckScoreRead,
    ArchiveCheckScoreUpsert,
    ArchiveCheckStatistics,
    CheckLevelCount,
    DepartmentCheckRow,
)
from app.services import archive_service

#: 参与统计的档案状态 —— 已作废不算"应做的事"，否则合格率被自己的作废档案拉低。
#: 注意 `ArchiveStatus` 只有五个成员（草稿 / 提交 / 退回 / 已归档 / 作废），
#: 维护档案的「提交即归档」也让 SUBMITTED 存续时间极短，但它仍是分母的一部分。
_COUNTED_STATUSES = (
    ArchiveStatus.DRAFT,
    ArchiveStatus.SUBMITTED,
    ArchiveStatus.REJECTED,
    ArchiveStatus.ARCHIVED,
)


def _scope_where(principal: Principal, model: Any = Archive) -> list[Any]:
    """按数据范围收敛（统计分母用 `Archive`，评分列表用 `ArchiveCheckScore`）。

    ⚠️ 必须把 `model` 显式传对：两个表都有 `college_id` / `department_id`，
    但 `FROM` 只有一张表。用错一边（例如在 `select(ArchiveCheckScore)` 里塞
    `Archive.college_id == ...`）SQLAlchemy 会把 `archive` 自动补进 FROM，
    变成 `179 × 1` 的笛卡尔积 —— 表现是「一条评分被返回 179 次」，SQL 不报错，极难发现。
    """
    if principal.data_scope == DataScope.ALL:
        return []
    if principal.data_scope == DataScope.COLLEGE and principal.college_id:
        return [model.college_id == principal.college_id]
    if principal.data_scope == DataScope.DEPARTMENT and principal.department_id:
        return [model.department_id == principal.department_id]
    # SELF / 无组织：检查统计对这类主体没有意义，返回空集而不是全表
    return [model.id == -1]


def scope_kind_of(archive: Archive) -> str:
    """院系档案 = `department_id == college_id`（全系统唯一判据）。"""
    return "college" if archive.department_id == archive.college_id else "department"


def _ensure_can_check(principal: Principal) -> None:
    if not principal.has_permission("archive:check"):
        raise forbidden("没有档案检查打分权限", ErrorCode.PERMISSION_DENIED)


def _ensure_can_stat(principal: Principal) -> None:
    if not principal.has_permission("archive:check:statistics"):
        raise forbidden("没有查看档案检查统计的权限", ErrorCode.PERMISSION_DENIED)


async def _read_of(
    session: AsyncSession, rows: list[ArchiveCheckScore]
) -> dict[int, ArchiveCheckScoreRead]:
    """把评分行补上检查员姓名（批量，避免 N+1）。"""
    if not rows:
        return {}
    user_ids = {int(row.inspector_id) for row in rows}
    names = dict(
        (
            await session.execute(
                select(User.id, User.real_name).where(User.id.in_(user_ids))
            )
        ).all()
    )
    return {
        int(row.archive_id): ArchiveCheckScoreRead(
            id=int(row.id),
            archive_id=int(row.archive_id),
            level=row.level,
            level_label=CHECK_LEVEL_LABELS.get(row.level, row.level),
            comment=row.comment,
            inspector_id=int(row.inspector_id),
            inspector_name=names.get(int(row.inspector_id)),
            archive_year=int(row.archive_year),
            college_id=int(row.college_id),
            department_id=int(row.department_id),
            scope_kind=row.scope_kind,
            checked_at=row.checked_at,
        )
        for row in rows
    }


async def get_score(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> ArchiveCheckScoreRead | None:
    """单份档案的检查结论（没评过返回 None，不报错 —— 前端要用它渲染"未评"）。"""
    await archive_service.ensure_can_view_archive(
        session, principal=principal, archive_id=archive_id
    )
    row = await session.scalar(
        select(ArchiveCheckScore).where(
            ArchiveCheckScore.archive_id == archive_id,
            ArchiveCheckScore.deleted_at.is_(None),
        )
    )
    if row is None:
        return None
    return (await _read_of(session, [row])).get(archive_id)


async def upsert_score(
    session: AsyncSession,
    *,
    principal: Principal,
    archive_id: int,
    payload: ArchiveCheckScoreUpsert,
    meta: dict[str, Any] | None = None,
) -> ArchiveCheckScoreRead:
    """打分 / 重评。**覆盖式**：一份档案始终只有一条有效结论。"""
    _ensure_can_check(principal)
    archive = await archive_service.ensure_can_view_archive(
        session, principal=principal, archive_id=archive_id
    )
    if archive.deleted_at is not None:
        raise bad_request("已删除档案不能打分", ErrorCode.INVALID_PARAMETER)

    level = str(payload.level).upper()
    if level not in CHECK_LEVEL_LABELS:
        raise bad_request("评价等级只能是 A / B / C / D", ErrorCode.INVALID_PARAMETER)

    row = await session.scalar(
        select(ArchiveCheckScore).where(
            ArchiveCheckScore.archive_id == archive_id,
            ArchiveCheckScore.deleted_at.is_(None),
        )
    )
    now = dt.datetime.now(dt.timezone.utc)
    if row is None:
        row = ArchiveCheckScore(
            archive_id=archive_id,
            inspector_id=int(principal.user_id),
            level=level,
            comment=payload.comment,
            archive_year=int(archive.year),
            college_id=int(archive.college_id),
            department_id=int(archive.department_id),
            scope_kind=scope_kind_of(archive),
            checked_at=now,
        )
        session.add(row)
    else:
        row.level = level
        row.comment = payload.comment
        # 重评时一并刷新快照与检查员 —— 谁最后定级谁负责
        row.inspector_id = int(principal.user_id)
        row.archive_year = int(archive.year)
        row.college_id = int(archive.college_id)
        row.department_id = int(archive.department_id)
        row.scope_kind = scope_kind_of(archive)
        row.checked_at = now
    await session.flush()
    read = (await _read_of(session, [row])).get(archive_id)
    assert read is not None  # noqa: S101
    return read


async def delete_score(
    session: AsyncSession, *, principal: Principal, archive_id: int
) -> None:
    """撤销结论（软删）—— 档案回到「未评」，统计里计入 unchecked。"""
    _ensure_can_check(principal)
    await archive_service.ensure_can_view_archive(
        session, principal=principal, archive_id=archive_id
    )
    row = await session.scalar(
        select(ArchiveCheckScore).where(
            ArchiveCheckScore.archive_id == archive_id,
            ArchiveCheckScore.deleted_at.is_(None),
        )
    )
    if row is None:
        raise not_found("该档案还没有检查结论", ErrorCode.RESOURCE_NOT_FOUND)
    row.deleted_at = dt.datetime.now(dt.timezone.utc)
    await session.flush()


def _active_category_ids():
    """启用中栏目 id 子查询（`status=1` 且未软删）—— 停用栏目的档案不进检查。"""
    from app.models.category import ArchiveCategory  # noqa: PLC0415

    return select(ArchiveCategory.id).where(
        ArchiveCategory.deleted_at.is_(None),
        ArchiveCategory.status == 1,
    )


def _list_stmt(principal: Principal, year: int | None) -> Select:
    stmt = select(ArchiveCheckScore).where(ArchiveCheckScore.deleted_at.is_(None))
    scope = _scope_where(principal, ArchiveCheckScore)
    if scope:
        stmt = stmt.where(*scope)
    if year is not None:
        stmt = stmt.where(ArchiveCheckScore.archive_year == year)
    # 停用栏目的存量档案不进检查列表（与统计分母、档案中心同一口径）
    stmt = stmt.where(ArchiveCheckScore.archive_id.in_(select(Archive.id).where(
        Archive.deleted_at.is_(None), Archive.category_id.in_(_active_category_ids())
    )))
    return stmt


async def list_scores(
    session: AsyncSession, *, principal: Principal, year: int | None = None
) -> list[ArchiveCheckScoreRead]:
    """某学年全部结论 —— 前端一次拉回来建 Map，列表里就能直接显示等级。"""
    if not principal.has_permission(
        "archive:check", "archive:check:statistics", require_all=False
    ):
        raise forbidden("没有查看档案检查结论的权限", ErrorCode.PERMISSION_DENIED)
    rows = list(
        (await session.scalars(_list_stmt(principal, year).order_by(ArchiveCheckScore.archive_id))).all()
    )
    mapped = await _read_of(session, rows)
    return [mapped[int(row.archive_id)] for row in rows]


def _empty_count() -> dict[str, int]:
    return {"total": 0, "checked": 0, "A": 0, "B": 0, "C": 0, "D": 0}


def _to_count(raw: dict[str, int]) -> CheckLevelCount:
    total = raw["total"]
    checked = raw["checked"]
    data = _empty_count()
    data.update(raw)
    return CheckLevelCount(
        total=total,
        checked=checked,
        unchecked=max(total - checked, 0),
        A=raw["A"],
        B=raw["B"],
        C=raw["C"],
        D=raw["D"],
        a_rate=round(raw["A"] * 100.0 / total, 1) if total else 0.0,
    )


async def statistics(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int | None = None,
    scope_kind: str | None = None,
) -> ArchiveCheckStatistics:
    """总览 + 按院系/教研室分组的分档统计。"""
    _ensure_can_stat(principal)
    if scope_kind not in (None, "", "college", "department"):
        raise bad_request("scope_kind 只能是 college / department", ErrorCode.INVALID_PARAMETER)

    kind_col = case(
        (Archive.department_id == Archive.college_id, "college"), else_="department"
    ).label("scope_kind")

    conditions = [
        Archive.deleted_at.is_(None),
        Archive.status.in_([str(s) for s in _COUNTED_STATUSES]),
        # 2026-12-23 用户口径：停用栏目（如 T18-4）的存量档案在「各个端」隐藏 ——
        # 检查统计分母同样排除（否则分母、列表、档案中心三处对不上）。
        Archive.category_id.in_(_active_category_ids()),
    ]
    conditions.extend(_scope_where(principal))
    if year is not None:
        conditions.append(Archive.year == year)
    if scope_kind == "college":
        conditions.append(Archive.department_id == Archive.college_id)
    elif scope_kind == "department":
        conditions.append(Archive.department_id != Archive.college_id)

    stmt = (
        select(
            Archive.department_id.label("department_id"),
            kind_col,
            func.count().label("total"),
            func.count(ArchiveCheckScore.id).label("checked"),
            func.count(case((ArchiveCheckScore.level == "A", 1))).label("a"),
            func.count(case((ArchiveCheckScore.level == "B", 1))).label("b"),
            func.count(case((ArchiveCheckScore.level == "C", 1))).label("c"),
            func.count(case((ArchiveCheckScore.level == "D", 1))).label("d"),
        )
        .select_from(Archive)
        .outerjoin(
            ArchiveCheckScore,
            and_(
                ArchiveCheckScore.archive_id == Archive.id,
                ArchiveCheckScore.deleted_at.is_(None),
            ),
        )
        .where(*conditions)
        .group_by(Archive.department_id, kind_col)
    )
    rows = (await session.execute(stmt)).all()

    dept_names = dict(
        (
            await session.execute(
                select(Department.id, Department.name).where(
                    Department.id.in_({int(r.department_id) for r in rows})
                )
            )
        ).all()
    )

    by_department: list[DepartmentCheckRow] = []
    overall = _empty_count()
    by_scope_raw = {"college": _empty_count(), "department": _empty_count()}
    for row in rows:
        raw = {
            "total": int(row.total or 0),
            "checked": int(row.checked or 0),
            "A": int(row.a or 0),
            "B": int(row.b or 0),
            "C": int(row.c or 0),
            "D": int(row.d or 0),
        }
        for key in overall:
            overall[key] += raw[key]
            by_scope_raw[row.scope_kind][key] += raw[key]
        by_department.append(
            DepartmentCheckRow(
                department_id=int(row.department_id),
                department_name=dept_names.get(int(row.department_id)) or f"#{row.department_id}",
                scope_kind=str(row.scope_kind),
                **_to_count(raw).model_dump(),
            )
        )

    by_department.sort(
        key=lambda item: (0 if item.scope_kind == "college" else 1, -item.total, item.department_name)
    )
    return ArchiveCheckStatistics(
        year=year,
        overall=_to_count(overall),
        by_scope=[_to_count(by_scope_raw["college"]), _to_count(by_scope_raw["department"])],
        by_department=by_department,
    )
