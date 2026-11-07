"""身份与认证模型：用户、角色、权限、关联表、刷新令牌与登录日志。"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, SoftDeleteMixin, StatusMixin, TimestampMixin


class User(Base, TimestampMixin, SoftDeleteMixin, StatusMixin):
    """系统用户。密码只保存 Argon2id 哈希，永不出库。"""

    __tablename__ = "sys_user"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    username: Mapped[str] = mapped_column(String(50), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    employee_no: Mapped[str] = mapped_column(String(50), nullable=False)
    real_name: Mapped[str] = mapped_column(String(100), nullable=False)
    gender: Mapped[str] = mapped_column(String(20), nullable=False, default="UNKNOWN")
    phone: Mapped[str | None] = mapped_column(String(30), nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title: Mapped[str | None] = mapped_column(String(100), nullable=True)
    position: Mapped[str | None] = mapped_column(String(100), nullable=True)
    college_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=True
    )
    department_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="RESTRICT"), nullable=True
    )
    last_login_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    password_changed_at: Mapped[dt.datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false"), nullable=False
    )

    # 只读关系，用于认证时一次性加载角色与权限；不参与持久化。
    # sys_user_role 同时含 user_id 与 created_by 两个指向 sys_user 的外键，
    # 必须显式给出 join 条件，否则 SQLAlchemy 无法判定连接路径。
    roles: Mapped[list[Role]] = relationship(
        "Role",
        secondary="sys_user_role",
        primaryjoin="User.id == UserRole.user_id",
        secondaryjoin="Role.id == UserRole.role_id",
        viewonly=True,
        lazy="selectin",
    )

    # 数据范围**例外**（Phase 23 阶段四 4.4）：随用户一并加载，供 build_principal 读取。
    scopes: Mapped[list[UserScope]] = relationship(
        "UserScope",
        primaryjoin="User.id == UserScope.user_id",
        viewonly=True,
        lazy="selectin",
    )

    __table_args__ = (
        CheckConstraint("gender IN ('MALE','FEMALE','UNKNOWN')", name="ck_user_gender"),
        Index("uq_user_username", "username", unique=True, postgresql_where="deleted_at IS NULL"),
        Index(
            "uq_user_employee_no",
            "employee_no",
            unique=True,
            postgresql_where="deleted_at IS NULL",
        ),
        Index("ix_user_org_status", "college_id", "department_id", "status"),
        Index("ix_user_real_name", "real_name"),
    )


class Role(Base, TimestampMixin, SoftDeleteMixin, StatusMixin):
    """角色。data_scope 决定组织数据范围，SUPER_ADMIN 固定为 ALL。"""

    __tablename__ = "sys_role"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(50), nullable=False)
    data_scope: Mapped[str] = mapped_column(String(20), nullable=False, default="SELF")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_system: Mapped[bool] = mapped_column(default=False, nullable=False)

    # 只读关系：认证时一次性加载权限集合。
    permissions: Mapped[list[Permission]] = relationship(
        "Permission",
        secondary="sys_role_permission",
        primaryjoin="Role.id == RolePermission.role_id",
        secondaryjoin="Permission.id == RolePermission.permission_id",
        viewonly=True,
        lazy="selectin",
    )

    __table_args__ = (
        CheckConstraint(
            "data_scope IN ('ALL','COLLEGE','DEPARTMENT','SELF')", name="ck_role_scope"
        ),
        Index("uq_role_code", "code", unique=True, postgresql_where="deleted_at IS NULL"),
    )


class Permission(Base, TimestampMixin, StatusMixin):
    """原子权限。权限码由初始化脚本维护，不随业务删除。"""

    __tablename__ = "sys_permission"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    code: Mapped[str] = mapped_column(String(100), nullable=False)
    module: Mapped[str] = mapped_column(String(50), nullable=False)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("uq_permission_code", "code", unique=True),)


class UserRole(Base):
    """用户与角色关联。"""

    __tablename__ = "sys_user_role"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    role_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_role.id", ondelete="RESTRICT"), nullable=False
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    __table_args__ = (Index("uq_user_role", "user_id", "role_id", unique=True),)


class RolePermission(Base):
    """角色与权限关联。替换语义须在事务内完成。"""

    __tablename__ = "sys_role_permission"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    role_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_role.id", ondelete="CASCADE"), nullable=False
    )
    permission_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_permission.id", ondelete="CASCADE"), nullable=False
    )
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    __table_args__ = (Index("uq_role_permission", "role_id", "permission_id", unique=True),)


class RefreshToken(Base):
    """刷新令牌：只保存哈希，支持轮换与撤销。"""

    __tablename__ = "sys_refresh_token"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    jti: Mapped[str] = mapped_column(UUID(as_uuid=False), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    replaced_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_refresh_token.id", ondelete="SET NULL"), nullable=True
    )
    request_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)
    last_used_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    __table_args__ = (
        Index("uq_refresh_token_jti", "jti", unique=True),
        Index("ix_refresh_token_user_exp", "user_id", "expires_at"),
        Index("ix_refresh_token_hash", "token_hash"),
    )


class LoginLog(Base):
    """登录审计。失败登录可能没有 user_id，故用户名冗余保存。"""

    __tablename__ = "sys_login_log"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="SET NULL"), nullable=True
    )
    username: Mapped[str] = mapped_column(String(50), nullable=False)
    event_type: Mapped[str] = mapped_column(String(20), nullable=False)
    result: Mapped[str] = mapped_column(String(20), nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    request_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(500), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("event_type IN ('LOGIN','LOGOUT','REFRESH')", name="ck_login_event"),
        CheckConstraint("result IN ('SUCCESS','FAILED')", name="ck_login_result"),
        Index("ix_login_log_user_time", "user_id", "created_at"),
        Index("ix_login_log_username_time", "username", "created_at"),
        Index("ix_login_log_event_time", "event_type", "result", "created_at"),
    )


class UserScope(Base, TimestampMixin, SoftDeleteMixin):
    """用户数据范围**例外**（Phase 23 阶段四 4.4）。

    默认范围由用户组织节点**自动推导**（`department_id`→教研室 / `college_id`→学院）；
    本表只存**例外**（跨学院、全校只读等），便于审计与界面高亮。
    `user_service.resolve_data_scope` 是唯一事实源。
    """

    __tablename__ = "user_scope"
    __table_args__ = (
        CheckConstraint("access IN ('READ','WRITE')", name="ck_user_scope_access"),
        Index(
            "uq_user_scope_active",
            "user_id",
            "org_id",
            "access",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=False), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False
    )
    org_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("department.id", ondelete="CASCADE"), nullable=False
    )
    include_descendants: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    access: Mapped[str] = mapped_column(String(10), nullable=False)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
