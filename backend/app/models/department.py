"""组织模型：学院与教研室统一存储。"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteMixin, SortOrderMixin, StatusMixin, TimestampMixin


class Department(Base, TimestampMixin, SoftDeleteMixin, StatusMixin, SortOrderMixin):
    """学院（parent_id 为空）与教研室（parent_id 指向学院）。"""

    __tablename__ = "department"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=True
    )
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    #: Phase 307（2026-12-04 用户口径）：机构分两类 —— `TEACHING` 教研室 / `FUNCTIONAL` 职能部门；
    #: 院系节点是 `COLLEGE`。**职能部门维护的是院系档案**，不单独产生部门档案。
    kind: Mapped[str] = mapped_column(
        String(20), nullable=False, default="TEACHING", server_default="TEACHING"
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    leader_id: Mapped[int | None] = mapped_column(
        BigInteger,
        # 与 sys_user 构成循环外键，迁移中后置创建
        ForeignKey("sys_user.id", ondelete="SET NULL", use_alter=True, name="fk_department_leader"),
        nullable=True,
    )
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    children: Mapped[list[Department]] = relationship(
        back_populates="parent", lazy="selectin"
    )
    parent: Mapped[Department | None] = relationship(
        back_populates="children", remote_side="Department.id", lazy="joined"
    )

    __table_args__ = (
        CheckConstraint("type IN ('COLLEGE','ROOM')", name="ck_department_type"),
        CheckConstraint(
            "(type = 'COLLEGE' AND parent_id IS NULL) OR (type = 'ROOM' AND parent_id IS NOT NULL)",
            name="ck_department_parent",
        ),
        Index("uq_department_code", "code", unique=True, postgresql_where="deleted_at IS NULL"),
        Index("ix_department_parent_type", "parent_id", "type", "status", "sort_order"),
        Index("ix_department_leader", "leader_id"),
    )


class DepartmentPosition(Base, TimestampMixin, SoftDeleteMixin):
    """组织节点岗位（Phase 23 阶段四 4.2b）：填报人 / 初审人 / 复审人，支持多人与代理。

    声明性元数据；**审核人实际来源仍是 `review_grant`**（第 4 章），二者解耦。
    """

    __tablename__ = "department_position"
    __table_args__ = (
        CheckConstraint(
            "position IN ('FILLER','REVIEWER1','REVIEWER2')",
            name="ck_department_position",
        ),
        Index(
            "uq_department_position_active",
            "department_id",
            "position",
            "user_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    department_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[str] = mapped_column(String(16), nullable=False)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    is_agent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
