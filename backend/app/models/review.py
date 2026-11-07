"""审核授权模型（Phase 23 阶段二，整改方案 v5 第 4 章）。

`review_grant` 回答"这件事该由谁审"，与"能不能审"（角色功能点）、"能看到谁"
（数据范围）解耦。授权挂在**组织节点**上：教师提交→教研室节点，教研室管理员
提交→学院节点，学院管理员提交→超管池。

唯一约束为部分唯一索引（软删不冲突），见迁移 `0010_review_grant`。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin


class ReviewGrant(Base):
    """审核授权：某人在某组织节点上审核某类对象。"""

    __tablename__ = "review_grant"
    __table_args__ = (
        CheckConstraint(
            "target_type IN ('TASK_ITEM','ARCHIVE','BOTH')", name="ck_review_grant_target"
        ),
        CheckConstraint(
            "scope_level IS NULL OR scope_level IN ('COLLEGE_ADMIN','ROOM_TEACHER')",
            name="ck_review_grant_scope_level",
        ),
        Index(
            "uq_review_grant_active",
            "grantee_user_id",
            "org_id",
            "target_type",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    grantee_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    org_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE"), nullable=False
    )
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # 可选：代审下级未配置审核人的环节（默认关——兜底只能当安全网）
    also_handles_lower: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    can_reject: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # 授权人必须是超管（服务层校验）
    granted_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    effective_from: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    status: Mapped[int] = mapped_column(
        BigInteger().with_variant(BigInteger, "postgresql"), default=1, nullable=False
    )
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    deleted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReviewRecord(Base, TimestampMixin):
    """审核业务流水（Phase 34）。

    与 `sys_operation_log` 的分工：operation_log 记**全量操作审计**（谁动了什么对象），
    review_record 记**结构化审核结论**（审了谁、批准还是退回、理由、状态怎么迁移）。
    二者并存不合并——一个面向留痕，一个面向业务查询与「退回回到负责人」的追溯。
    """

    __tablename__ = "review_record"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    archive_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("archive.id", ondelete="CASCADE"), nullable=False
    )
    reviewer_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False
    )
    # approve=通过（项目档案直接归档） / reject=退回（回负责人） / reopen=重新开放协作人
    # Phase 37：amend_request=归档档案修改申请 / amend_approve=批准 / amend_reject=退回申请人
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    to_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Phase 37：修改申请审核通过时生成的新版本号（原版本不被覆盖）
    version_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            # Phase 45：amend_draft = 建修改申请（进入「修改中」）/ amend_submit = 提交审核
            # Phase 104：amend_discard = 废弃「修改中」本轮草稿。
            "action IN ('approve','reject','reopen','owner_transfer',"
            "'amend_request','amend_approve','amend_reject','amend_draft','amend_submit',"
            "'amend_discard')",
            name="ck_review_record_action",
        ),
        Index("ix_review_record_archive", "archive_id", text("created_at DESC")),
        Index("ix_review_record_reviewer", "reviewer_id"),
    )
