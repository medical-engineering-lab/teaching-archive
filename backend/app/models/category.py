"""档案栏目模型：栏目树、年度要求与负责人。"""

from __future__ import annotations

from datetime import date

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteMixin, SortOrderMixin, StatusMixin, TimestampMixin


class ArchiveCategory(Base, TimestampMixin, SoftDeleteMixin, StatusMixin, SortOrderMixin):
    """自关联栏目树。`level` 由 Service 维护，移动时递归更新后代。"""

    __tablename__ = "archive_category"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    annual_required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 填报周期：annual / semester / on_change / first / na（方案 C 完整版）
    # 任务生成据此决定一学年建 1 条（term=0）还是 2 条（term=1/2）任务。
    form_frequency: Mapped[str] = mapped_column(
        String(20), default="annual", server_default=text("'annual'"), nullable=False
    )
    allowed_extensions: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    # 2026-11-19：栏目级「填报类型」——决定这一类档案怎么维护，属于栏目的固有属性。
    #  UPLOAD = 只有文件上传（维护老师上传 word）；
    #  FORM   = 在线表格，多人填写、最后一人审核，另配佐证材料（word 上传）；
    #  AUTO   = 由其他表格自动汇总（如 T19 教师授课情况汇总），不需要单独填报。
    entry_mode: Mapped[str] = mapped_column(
        String(20), default="FORM", server_default=text("'FORM'"), nullable=False
    )
    # 是否另需佐证材料：只作标记（界面提示 + 后续材料清单校验），不阻塞上传。
    needs_evidence: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    children: Mapped[list[ArchiveCategory]] = relationship(
        back_populates="parent", lazy="selectin"
    )
    parent: Mapped[ArchiveCategory | None] = relationship(
        back_populates="children", remote_side="ArchiveCategory.id", lazy="joined"
    )

    __table_args__ = (
        CheckConstraint("level >= 1", name="ck_category_level"),
        CheckConstraint(
            "form_frequency IN ('annual','semester','on_change','first','na')",
            name="ck_category_form_frequency",
        ),
        CheckConstraint(
            "entry_mode IN ('UPLOAD','FORM','AUTO')",
            name="ck_category_entry_mode",
        ),
        Index("uq_category_code", "code", unique=True, postgresql_where="deleted_at IS NULL"),
        Index("ix_category_parent_status", "parent_id", "status", "sort_order"),
        Index("ix_category_level", "level"),
    )


class ArchiveCategoryAnnualRequirement(
    Base, TimestampMixin, SoftDeleteMixin, StatusMixin
):
    """年度要求：与栏目默认值解耦，避免修改历史年度配置。"""

    __tablename__ = "archive_category_annual_requirement"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=False
    )
    year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False, default="GLOBAL")
    college_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=True
    )
    department_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=True
    )
    required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    required_count_mode: Mapped[str] = mapped_column(
        String(30), nullable=False, default="FIXED"
    )
    required_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    deadline: Mapped[date | None] = mapped_column(Date, nullable=True)
    allowed_extensions: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_requirement_year"),
        CheckConstraint(
            "scope_type IN ('GLOBAL','COLLEGE','DEPARTMENT')", name="ck_requirement_scope"
        ),
        CheckConstraint(
            "(scope_type = 'GLOBAL' AND college_id IS NULL AND department_id IS NULL) OR "
            "(scope_type = 'COLLEGE' AND college_id IS NOT NULL AND department_id IS NULL) OR "
            "(scope_type = 'DEPARTMENT' AND college_id IS NOT NULL AND department_id IS NOT NULL)",
            name="ck_requirement_scope_fields",
        ),
        CheckConstraint(
            "required_count_mode IN ('FIXED','PER_RESPONSIBLE','MANUAL')",
            name="ck_requirement_mode",
        ),
        Index(
            "uq_requirement_scope",
            "category_id",
            "year",
            "scope_type",
            text("COALESCE(college_id, 0)"),
            text("COALESCE(department_id, 0)"),
            unique=True,
            postgresql_where="deleted_at IS NULL",
        ),
        Index("ix_requirement_category_year", "category_id", "year", "status"),
    )


class ArchiveResponsible(Base, TimestampMixin, SoftDeleteMixin):
    """栏目负责人：一个栏目最多一个有效主负责人，可有多个协同负责人。"""

    __tablename__ = "archive_responsible"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive_category.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "end_date IS NULL OR start_date IS NULL OR end_date >= start_date",
            name="ck_responsible_range",
        ),
        Index(
            "uq_responsible_primary",
            "category_id",
            unique=True,
            postgresql_where="is_primary AND deleted_at IS NULL",
        ),
        Index("ix_responsible_category", "category_id", "is_primary"),
        Index("ix_responsible_user", "user_id", "start_date", "end_date"),
    )
