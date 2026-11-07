"""学年服务：列表、创建、编辑、切换当前与删除。

学年是年度维度的唯一基准；被业务数据引用的学年只能禁用不能删除。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.bootstrap_data import default_term_deadlines, default_term_ranges
from app.core.errors import BusinessError, ErrorCode, bad_request, conflict, not_found
from app.models.academic_year import AcademicYear
from app.models.enums import OperationType
from app.repositories import academic_year_repository as repo
from app.repositories import audit_repository
from app.schemas.academic_years import (
    AcademicYearCreate,
    AcademicYearRead,
    AcademicYearUpdate,
)

MODULE = "academic_year"
TARGET_TYPE = "academic_year"


def _derive_label(start_year: int) -> str:
    return f"{start_year}-{start_year + 1}"


def _derive_dates(start_year: int) -> tuple[dt.date, dt.date]:
    return dt.date(start_year, 9, 1), dt.date(start_year + 1, 8, 31)


def _validate_terms(
    *,
    start_date: dt.date,
    end_date: dt.date,
    term1_start_date: dt.date,
    term1_end_date: dt.date,
    term1_deadline: dt.date | None,
    term2_start_date: dt.date,
    term2_end_date: dt.date,
    term2_deadline: dt.date | None,
    current_term: int,
) -> None:
    """校验学年内的两个学期及其截止日期。"""
    if current_term not in (0, 1, 2):
        raise bad_request("当前学期只能是未指定、第一学期或第二学期", ErrorCode.INVALID_PARAMETER)
    if not (
        start_date <= term1_start_date
        and term1_start_date < term1_end_date
        and term1_end_date < term2_start_date
        and term2_start_date < term2_end_date
        and term2_end_date <= end_date
    ):
        raise bad_request(
            "学期日期必须满足：学年开始 ≤ 第一学期开始 < 第一学期结束 < 第二学期开始 < 第二学期结束 ≤ 学年结束",
            ErrorCode.INVALID_PARAMETER,
        )
    for value, label in ((term1_deadline, "第一学期"), (term2_deadline, "第二学期")):
        if value is None:
            continue
        term_start = term1_start_date if label == "第一学期" else term2_start_date
        term_end = term1_end_date if label == "第一学期" else term2_end_date
        if not (term_start <= value <= term_end):
            raise bad_request(
                f"{label}截止日期必须落在该学期起止范围内",
                ErrorCode.INVALID_PARAMETER,
            )
    if (
        term1_deadline is not None
        and term2_deadline is not None
        and term1_deadline >= term2_deadline
    ):
        raise bad_request("第一学期截止必须早于第二学期截止", ErrorCode.INVALID_PARAMETER)


async def _audit(
    session: AsyncSession,
    principal: Principal,
    operation_type: OperationType,
    year: AcademicYear,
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
        target_id=year.id,
        target_name=year.label,
        detail=detail,
        request_ip=meta.get("request_ip"),
        user_agent=meta.get("user_agent"),
    )


def _to_read(year: AcademicYear) -> AcademicYearRead:
    return AcademicYearRead(
        id=year.id,
        label=year.label,
        start_year=year.start_year,
        end_year=year.end_year,
        start_date=year.start_date,
        end_date=year.end_date,
        term1_start_date=year.term1_start_date,
        term1_end_date=year.term1_end_date,
        term1_deadline=year.term1_deadline,
        term2_start_date=year.term2_start_date,
        term2_end_date=year.term2_end_date,
        term2_deadline=year.term2_deadline,
        current_term=year.current_term,
        is_current=year.is_current,
        status=year.status,
    )


async def _get_year(session: AsyncSession, start_year: int) -> AcademicYear:
    year = await repo.get_by_start_year(session, start_year)
    if year is None:
        raise not_found("学年不存在", ErrorCode.ACADEMIC_YEAR_NOT_FOUND)
    return year


async def list_years(session: AsyncSession) -> list[AcademicYearRead]:
    years = await repo.list_years(session)
    return [_to_read(y) for y in years]


async def create_year(
    session: AsyncSession,
    *,
    principal: Principal,
    payload: AcademicYearCreate,
    meta: dict[str, Any],
) -> AcademicYearRead:
    start_year = payload.start_year
    if await repo.get_by_start_year(session, start_year) is not None:
        raise conflict("该学年已存在", ErrorCode.DUPLICATE_KEY)
    label = payload.label.strip() if payload.label else _derive_label(start_year)
    if await repo.get_by_label(session, label) is not None:
        raise conflict("学年展示名已存在", ErrorCode.DUPLICATE_KEY)
    default_start, default_end = _derive_dates(start_year)
    start_date = payload.start_date or default_start
    end_date = payload.end_date or default_end
    if start_date >= end_date:
        raise bad_request("开始日期必须早于结束日期", ErrorCode.INVALID_PARAMETER)

    default_term1, default_term2 = default_term_deadlines(start_year, end_date)
    term1_deadline = payload.term1_deadline or default_term1
    term2_deadline = payload.term2_deadline or default_term2
    (
        default_term1_start,
        default_term1_end,
        default_term2_start,
        default_term2_end,
    ) = default_term_ranges(start_date, end_date, term1_deadline)
    term1_start_date = payload.term1_start_date or default_term1_start
    term1_end_date = payload.term1_end_date or default_term1_end
    term2_start_date = payload.term2_start_date or default_term2_start
    term2_end_date = payload.term2_end_date or default_term2_end
    _validate_terms(
        start_date=start_date,
        end_date=end_date,
        term1_start_date=term1_start_date,
        term1_end_date=term1_end_date,
        term1_deadline=term1_deadline,
        term2_start_date=term2_start_date,
        term2_end_date=term2_end_date,
        term2_deadline=term2_deadline,
        current_term=payload.current_term,
    )
    if payload.is_current:
        await repo.clear_current(session)
    year = await repo.create(
        session,
        label=label,
        start_year=start_year,
        end_year=start_year + 1,
        start_date=start_date,
        end_date=end_date,
        term1_start_date=term1_start_date,
        term1_end_date=term1_end_date,
        term1_deadline=term1_deadline,
        term2_start_date=term2_start_date,
        term2_end_date=term2_end_date,
        term2_deadline=term2_deadline,
        current_term=payload.current_term,
        is_current=payload.is_current,
        status=1,
    )
    await _audit(
        session,
        principal,
        OperationType.CREATE,
        year,
        detail={"label": label},
        meta=meta,
    )
    return _to_read(year)


async def update_year(
    session: AsyncSession,
    *,
    principal: Principal,
    start_year: int,
    payload: AcademicYearUpdate,
    meta: dict[str, Any],
) -> AcademicYearRead:
    year = await _get_year(session, start_year)
    data = payload.model_dump(exclude_unset=True)
    updates: dict[str, Any] = {}
    if "label" in data and data["label"] is not None:
        new_label = data["label"].strip()
        if await repo.get_by_label(session, new_label, exclude_id=year.id) is not None:
            raise conflict("学年展示名已存在", ErrorCode.DUPLICATE_KEY)
        updates["label"] = new_label
    for key in ("start_date", "end_date"):
        if key in data and data[key] is not None:
            updates[key] = data[key]
    for key in (
        "term1_start_date",
        "term1_end_date",
        "term2_start_date",
        "term2_end_date",
    ):
        if key in data and data[key] is not None:
            updates[key] = data[key]
    for key in ("term1_deadline", "term2_deadline"):
        if key in data:
            updates[key] = data[key]
    if "current_term" in data and data["current_term"] is not None:
        updates["current_term"] = data["current_term"]
    if "status" in data and data["status"] is not None:
        updates["status"] = data["status"]

    start_date = updates.get("start_date", year.start_date)
    end_date = updates.get("end_date", year.end_date)
    term1_start_date = updates.get("term1_start_date", year.term1_start_date)
    term1_end_date = updates.get("term1_end_date", year.term1_end_date)
    term1_deadline = updates.get("term1_deadline", year.term1_deadline)
    term2_start_date = updates.get("term2_start_date", year.term2_start_date)
    term2_end_date = updates.get("term2_end_date", year.term2_end_date)
    term2_deadline = updates.get("term2_deadline", year.term2_deadline)
    current_term = updates.get("current_term", year.current_term)
    _validate_terms(
        start_date=start_date,
        end_date=end_date,
        term1_start_date=term1_start_date,
        term1_end_date=term1_end_date,
        term1_deadline=term1_deadline,
        term2_start_date=term2_start_date,
        term2_end_date=term2_end_date,
        term2_deadline=term2_deadline,
        current_term=current_term,
    )
    for key, value in updates.items():
        setattr(year, key, value)
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        year,
        detail={"fields": sorted(updates.keys())},
        meta=meta,
    )
    return _to_read(year)


async def set_current(
    session: AsyncSession,
    *,
    principal: Principal,
    start_year: int,
    meta: dict[str, Any],
) -> AcademicYearRead:
    year = await _get_year(session, start_year)
    await repo.clear_current(session, except_id=year.id)
    year.is_current = True
    if year.status != 1:
        year.status = 1
    await session.flush()
    await _audit(
        session,
        principal,
        OperationType.UPDATE,
        year,
        detail={"is_current": True},
        meta=meta,
    )
    return _to_read(year)


async def delete_year(
    session: AsyncSession, *, principal: Principal, start_year: int, meta: dict[str, Any]
) -> None:
    year = await _get_year(session, start_year)
    if year.is_current:
        raise bad_request("当前学年不可删除，请先切换当前学年", ErrorCode.INVALID_PARAMETER)
    references = await repo.count_references(session, start_year)
    blocked = {k: v for k, v in references.items() if v > 0}
    if blocked:
        raise BusinessError(
            ErrorCode.CONFLICT,
            "学年已被引用，无法删除，请改为禁用",
            409,
            data={"references": references},
        )
    await repo.soft_delete(session, year)
    await _audit(
        session,
        principal,
        OperationType.DELETE,
        year,
        detail={"label": year.label},
        meta=meta,
    )