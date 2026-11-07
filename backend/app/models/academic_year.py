"""学年模型：所有年度维度的唯一基准。"""

from __future__ import annotations

from datetime import date

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    Identity,
    Index,
    SmallInteger,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, SoftDeleteMixin, StatusMixin, TimestampMixin


class AcademicYear(Base, TimestampMixin, SoftDeleteMixin, StatusMixin):
    """学年。`year` 字段在业务表中一律等于 start_year。"""

    __tablename__ = "academic_year"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    label: Mapped[str] = mapped_column(String(20), nullable=False)
    start_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    end_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    # 学期周期（学年配置，非硬编码规则）：第一/第二学期起止日期与截止日。
    term1_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    term1_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    term1_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    term2_start_date: Mapped[date] = mapped_column(Date, nullable=False)
    term2_end_date: Mapped[date] = mapped_column(Date, nullable=False)
    term2_deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    current_term: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    __table_args__ = (
        CheckConstraint("end_year = start_year + 1", name="ck_academic_year_span"),
        CheckConstraint("start_date < end_date", name="ck_academic_year_range"),
        CheckConstraint(
            "term1_deadline IS NULL OR term2_deadline IS NULL "
            "OR term1_deadline < term2_deadline",
            name="ck_academic_year_term_order",
        ),
        CheckConstraint(
            "current_term BETWEEN 0 AND 2",
            name="ck_academic_year_current_term",
        ),
        CheckConstraint(
            "start_year BETWEEN 2000 AND 2100", name="ck_academic_year_start_year"
        ),
        Index(
            "uq_academic_year_label",
            "label",
            unique=True,
            postgresql_where="deleted_at IS NULL",
        ),
        Index(
            "uq_academic_year_start",
            "start_year",
            unique=True,
            postgresql_where="deleted_at IS NULL",
        ),
        Index(
            "uq_academic_year_current",
            "is_current",
            unique=True,
            postgresql_where="is_current AND deleted_at IS NULL",
        ),
        Index("ix_academic_year_status", "status", "start_year"),
    )
