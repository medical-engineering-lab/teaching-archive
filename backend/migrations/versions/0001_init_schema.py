"""init schema

Revision ID: 0001_init_schema
Revises:
Create Date: 2026-09-27

"""

from collections.abc import Sequence
from decimal import Decimal

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_init_schema"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table("academic_year",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("label", sa.String(length=20), nullable=False),
        sa.Column("start_year", sa.SmallInteger(), nullable=False),
        sa.Column("end_year", sa.SmallInteger(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False, default=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.SmallInteger(), nullable=False, default=1),
        sa.CheckConstraint("end_year = start_year + 1", name="ck_academic_year_span"),
        sa.CheckConstraint("start_date < end_date", name="ck_academic_year_range"),
        sa.CheckConstraint("start_year BETWEEN 2000 AND 2100", name="ck_academic_year_start_year"),
    )

    op.create_table("archive_category",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("parent_id", sa.BigInteger(), sa.ForeignKey("archive_category.id", ondelete="RESTRICT")),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("level", sa.Integer(), nullable=False, default=1),
        sa.Column("required", sa.Boolean(), nullable=False, default=False),
        sa.Column("annual_required", sa.Boolean(), nullable=False, default=False),
        sa.Column("allowed_extensions", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.SmallInteger(), nullable=False, default=1),
        sa.Column("sort_order", sa.Integer(), nullable=False, default=0),
        sa.CheckConstraint("level >= 1", name="ck_category_level"),
    )

    op.create_table("department",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("parent_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT")),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("leader_id", sa.BigInteger()),
        sa.Column("phone", sa.String(length=30)),
        sa.Column("description", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.SmallInteger(), nullable=False, default=1),
        sa.Column("sort_order", sa.Integer(), nullable=False, default=0),
        sa.CheckConstraint("(type = 'COLLEGE' AND parent_id IS NULL) OR (type = 'ROOM' AND parent_id IS NOT NULL)", name="ck_department_parent"),
        sa.CheckConstraint("type IN ('COLLEGE','ROOM')", name="ck_department_type"),
    )

    op.create_table("sys_permission",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=100), nullable=False),
        sa.Column("module", sa.String(length=50), nullable=False),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("status", sa.SmallInteger(), nullable=False, default=1),
    )

    op.create_table("sys_role",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=50), nullable=False),
        sa.Column("data_scope", sa.String(length=20), nullable=False, default='SELF'),
        sa.Column("description", sa.Text()),
        sa.Column("is_system", sa.Boolean(), nullable=False, default=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.SmallInteger(), nullable=False, default=1),
        sa.CheckConstraint("data_scope IN ('ALL','COLLEGE','DEPARTMENT','SELF')", name="ck_role_scope"),
    )

    op.create_table("archive_category_annual_requirement",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("category_id", sa.BigInteger(), sa.ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("scope_type", sa.String(length=20), nullable=False, default='GLOBAL'),
        sa.Column("college_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT")),
        sa.Column("department_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT")),
        sa.Column("required", sa.Boolean(), nullable=False, default=True),
        sa.Column("required_count_mode", sa.String(length=30), nullable=False, default='FIXED'),
        sa.Column("required_count", sa.Integer(), nullable=False, default=1),
        sa.Column("deadline", sa.Date()),
        sa.Column("allowed_extensions", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.SmallInteger(), nullable=False, default=1),
        sa.CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_requirement_year"),
        sa.CheckConstraint("required_count_mode IN ('FIXED','PER_RESPONSIBLE','MANUAL')", name="ck_requirement_mode"),
        sa.CheckConstraint("(scope_type = 'GLOBAL' AND college_id IS NULL AND department_id IS NULL) OR (scope_type = 'COLLEGE' AND college_id IS NOT NULL AND department_id IS NULL) OR (scope_type = 'DEPARTMENT' AND college_id IS NOT NULL AND department_id IS NOT NULL)", name="ck_requirement_scope_fields"),
        sa.CheckConstraint("scope_type IN ('GLOBAL','COLLEGE','DEPARTMENT')", name="ck_requirement_scope"),
    )

    op.create_table("sys_user",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("employee_no", sa.String(length=50), nullable=False),
        sa.Column("real_name", sa.String(length=100), nullable=False),
        sa.Column("gender", sa.String(length=20), nullable=False, default='UNKNOWN'),
        sa.Column("phone", sa.String(length=30)),
        sa.Column("email", sa.String(length=255)),
        sa.Column("title", sa.String(length=100)),
        sa.Column("position", sa.String(length=100)),
        sa.Column("college_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT")),
        sa.Column("department_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT")),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
        sa.Column("password_changed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.SmallInteger(), nullable=False, default=1),
        sa.CheckConstraint("gender IN ('MALE','FEMALE','UNKNOWN')", name="ck_user_gender"),
    )

    op.create_table("archive_annual_task",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("category_id", sa.BigInteger(), sa.ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("college_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("department_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("responsible_user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("required_count", sa.Integer(), nullable=False, default=0),
        sa.Column("submitted_count", sa.Integer(), nullable=False, default=0),
        sa.Column("pending_count", sa.Integer(), nullable=False, default=0),
        sa.Column("completion_rate", sa.Numeric(precision=5, scale=2), nullable=False, default=Decimal('0')),
        sa.Column("deadline", sa.Date()),
        sa.Column("status", sa.String(length=20), nullable=False, default='pending'),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_task_year"),
        sa.CheckConstraint("completion_rate >= 0 AND completion_rate <= 100", name="ck_task_rate"),
        sa.CheckConstraint("status IN ('pending','partial','completed','overdue','cancelled')", name="ck_task_status"),
    )

    op.create_table("archive_file",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=False),
        sa.Column("storage_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=500), nullable=False),
        sa.Column("storage_backend", sa.String(length=20), nullable=False, default='local'),
        sa.Column("file_kind", sa.String(length=20), nullable=False, default='original'),
        sa.Column("source_file_id", sa.BigInteger(), sa.ForeignKey("archive_file.id", ondelete="SET NULL")),
        sa.Column("file_type", sa.String(length=20), nullable=False),
        sa.Column("mime_type", sa.String(length=150), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("md5", sa.String(length=32), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("conversion_status", sa.String(length=20), nullable=False, default='not_required'),
        sa.Column("conversion_error", sa.Text()),
        sa.Column("metadata_json", postgresql.JSONB()),
        sa.Column("uploader_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("storage_backend IN ('local','minio')", name="ck_file_backend"),
        sa.CheckConstraint("file_kind IN ('original','pdf','image_pdf')", name="ck_file_kind"),
        sa.CheckConstraint("conversion_status IN ('not_required','pending','processing','success','failed')", name="ck_file_conversion_status"),
    )

    op.create_table("archive_responsible",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("category_id", sa.BigInteger(), sa.ForeignKey("archive_category.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("is_primary", sa.Boolean(), nullable=False, default=False),
        sa.Column("start_date", sa.Date()),
        sa.Column("end_date", sa.Date()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("end_date IS NULL OR start_date IS NULL OR end_date >= start_date", name="ck_responsible_range"),
    )

    op.create_table("operation_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="SET NULL")),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("module", sa.String(length=50), nullable=False),
        sa.Column("operation_type", sa.String(length=30), nullable=False),
        sa.Column("target_type", sa.String(length=50)),
        sa.Column("target_id", sa.BigInteger()),
        sa.Column("target_name", sa.String(length=255)),
        sa.Column("request_ip", sa.String(length=45)),
        sa.Column("user_agent", sa.String(length=500)),
        sa.Column("request_id", sa.String(length=64)),
        sa.Column("result", sa.String(length=20), nullable=False, default='SUCCESS'),
        sa.Column("duration_ms", sa.Integer()),
        sa.Column("detail", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("result IN ('SUCCESS','FAILED')", name="ck_operation_result"),
    )

    op.create_table("sys_login_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="SET NULL")),
        sa.Column("username", sa.String(length=50), nullable=False),
        sa.Column("event_type", sa.String(length=20), nullable=False),
        sa.Column("result", sa.String(length=20), nullable=False),
        sa.Column("failure_reason", sa.String(length=255)),
        sa.Column("request_ip", sa.String(length=45)),
        sa.Column("user_agent", sa.String(length=500)),
        sa.Column("request_id", sa.String(length=64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("result IN ('SUCCESS','FAILED')", name="ck_login_result"),
        sa.CheckConstraint("event_type IN ('LOGIN','LOGOUT','REFRESH')", name="ck_login_event"),
    )

    op.create_table("sys_refresh_token",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("jti", postgresql.UUID(as_uuid=False), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("device_id", sa.String(length=100)),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("replaced_by_id", sa.BigInteger(), sa.ForeignKey("sys_refresh_token.id", ondelete="SET NULL")),
        sa.Column("request_ip", sa.String(length=45)),
        sa.Column("user_agent", sa.String(length=500)),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    op.create_table("sys_role_permission",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("role_id", sa.BigInteger(), sa.ForeignKey("sys_role.id", ondelete="CASCADE"), nullable=False),
        sa.Column("permission_id", sa.BigInteger(), sa.ForeignKey("sys_permission.id", ondelete="CASCADE"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    op.create_table("sys_user_role",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_id", sa.BigInteger(), sa.ForeignKey("sys_role.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )

    op.create_table("system_config",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("config_key", sa.String(length=100), nullable=False),
        sa.Column("config_value", postgresql.JSONB()),
        sa.Column("value_type", sa.String(length=20), nullable=False, default='string'),
        sa.Column("config_group", sa.String(length=50), nullable=False, default='system'),
        sa.Column("description", sa.Text()),
        sa.Column("is_public", sa.Boolean(), nullable=False, default=False),
        sa.Column("updated_by", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.CheckConstraint("config_group IN ('upload','conversion','archive','security','system')", name="ck_config_group"),
        sa.CheckConstraint("value_type IN ('string','int','bool','json','array')", name="ck_config_value_type"),
    )

    op.create_table("archive_annual_task_item",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("task_id", sa.BigInteger(), sa.ForeignKey("archive_annual_task.id", ondelete="CASCADE"), nullable=False),
        sa.Column("item_no", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("responsible_user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("assigned_by", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="SET NULL")),
        sa.Column("assigned_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(length=20), nullable=False, default='pending'),
        sa.Column("deadline", sa.Date()),
        sa.Column("submitted_at", sa.DateTime(timezone=True)),
        sa.Column("archive_count", sa.Integer(), nullable=False, default=0),
        sa.Column("remark", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('pending','submitted','completed','overdue','waived','cancelled')", name="ck_task_item_status"),
    )

    op.create_table("archive",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("archive_no", sa.String(length=100), nullable=False),
        sa.Column("category_id", sa.BigInteger(), sa.ForeignKey("archive_category.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("college_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("department_id", sa.BigInteger(), sa.ForeignKey("department.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("responsible_user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("uploader_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("task_item_id", sa.BigInteger(), sa.ForeignKey("archive_annual_task_item.id", ondelete="SET NULL")),
        sa.Column("current_version_id", sa.BigInteger()),
        sa.Column("status", sa.String(length=20), nullable=False, default='draft'),
        sa.Column("description", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('draft','submitted','archived','void')", name="ck_archive_status"),
        sa.CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_archive_year"),
    )

    op.create_table("archive_version",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("archive_id", sa.BigInteger(), sa.ForeignKey("archive.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("file_id", sa.BigInteger(), sa.ForeignKey("archive_file.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_type", sa.String(length=20), nullable=False),
        sa.Column("md5", sa.String(length=32), nullable=False),
        sa.Column("pdf_file_id", sa.BigInteger(), sa.ForeignKey("archive_file.id", ondelete="SET NULL")),
        sa.Column("uploader_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("remark", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )

    op.create_table("archive_view_grant",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True, nullable=False),
        sa.Column("archive_id", sa.BigInteger(), sa.ForeignKey("archive.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("access_level", sa.String(length=20), nullable=False, default='VIEW'),
        sa.Column("granted_by", sa.BigInteger(), sa.ForeignKey("sys_user.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()"), onupdate=sa.text("now()")),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("access_level IN ('VIEW','EDIT','DOWNLOAD')", name="ck_grant_level"),
    )

    op.create_index("ix_academic_year_status", "academic_year", ["status", "start_year"])
    op.create_index("uq_academic_year_current", "academic_year", ["is_current"], unique=True, postgresql_where=sa.text("is_current AND deleted_at IS NULL"))
    op.create_index("uq_academic_year_label", "academic_year", ["label"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("uq_academic_year_start", "academic_year", ["start_year"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("ix_category_level", "archive_category", ["level"])
    op.create_index("ix_category_parent_status", "archive_category", ["parent_id", "status", "sort_order"])
    op.create_index("uq_category_code", "archive_category", ["code"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("ix_department_leader", "department", ["leader_id"])
    op.create_index("ix_department_parent_type", "department", ["parent_id", "type", "status", "sort_order"])
    op.create_index("uq_department_code", "department", ["code"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("uq_permission_code", "sys_permission", ["code"], unique=True)
    op.create_index("uq_role_code", "sys_role", ["code"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("ix_requirement_category_year", "archive_category_annual_requirement", ["category_id", "year", "status"])
    op.create_index("uq_requirement_scope", "archive_category_annual_requirement", ["category_id", "year", "scope_type"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("ix_user_org_status", "sys_user", ["college_id", "department_id", "status"])
    op.create_index("ix_user_real_name", "sys_user", ["real_name"])
    op.create_index("uq_user_employee_no", "sys_user", ["employee_no"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("uq_user_username", "sys_user", ["username"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("ix_task_deadline", "archive_annual_task", ["deadline"])
    op.create_index("ix_task_responsible", "archive_annual_task", ["responsible_user_id", "year", "status"])
    op.create_index("ix_task_year_org", "archive_annual_task", ["year", "college_id", "department_id", "category_id"])
    op.create_index("uq_task_scope", "archive_annual_task", ["year", "category_id", "college_id", "department_id", "responsible_user_id"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("ix_file_conversion", "archive_file", ["conversion_status", "created_at"])
    op.create_index("ix_file_md5", "archive_file", ["md5"])
    op.create_index("ix_file_sha256", "archive_file", ["sha256"])
    op.create_index("ix_file_source", "archive_file", ["source_file_id"])
    op.create_index("ix_file_storage_name", "archive_file", ["storage_name"])
    op.create_index("ix_responsible_category", "archive_responsible", ["category_id", "is_primary"])
    op.create_index("ix_responsible_user", "archive_responsible", ["user_id", "start_date", "end_date"])
    op.create_index("uq_responsible_primary", "archive_responsible", ["category_id"], unique=True, postgresql_where=sa.text("is_primary AND deleted_at IS NULL"))
    op.create_index("ix_operation_created", "operation_log", ["created_at"])
    op.create_index("ix_operation_module_time", "operation_log", ["module", "operation_type", "created_at"])
    op.create_index("ix_operation_target", "operation_log", ["target_type", "target_id", "created_at"])
    op.create_index("ix_operation_user_time", "operation_log", ["user_id", "created_at"])
    op.create_index("ix_login_log_event_time", "sys_login_log", ["event_type", "result", "created_at"])
    op.create_index("ix_login_log_user_time", "sys_login_log", ["user_id", "created_at"])
    op.create_index("ix_login_log_username_time", "sys_login_log", ["username", "created_at"])
    op.create_index("ix_refresh_token_hash", "sys_refresh_token", ["token_hash"])
    op.create_index("ix_refresh_token_user_exp", "sys_refresh_token", ["user_id", "expires_at"])
    op.create_index("uq_refresh_token_jti", "sys_refresh_token", ["jti"], unique=True)
    op.create_index("uq_role_permission", "sys_role_permission", ["role_id", "permission_id"], unique=True)
    op.create_index("uq_user_role", "sys_user_role", ["user_id", "role_id"], unique=True)
    op.create_index("ix_config_group", "system_config", ["config_group"])
    op.create_index("uq_config_key", "system_config", ["config_key"], unique=True)
    op.create_index("ix_task_item_assigned_by", "archive_annual_task_item", ["assigned_by"])
    op.create_index("ix_task_item_responsible", "archive_annual_task_item", ["responsible_user_id", "status", "deadline"])
    op.create_index("ix_task_item_task_status", "archive_annual_task_item", ["task_id", "status"])
    op.create_index("uq_task_item_no", "archive_annual_task_item", ["task_id", "item_no"], unique=True)
    op.create_index("ix_archive_category", "archive", ["category_id"])
    op.create_index("ix_archive_college", "archive", ["college_id"])
    op.create_index("ix_archive_created_status", "archive", ["created_at", "status"])
    op.create_index("ix_archive_department", "archive", ["department_id"])
    op.create_index("ix_archive_responsible", "archive", ["responsible_user_id"])
    op.create_index("ix_archive_task_item", "archive", ["task_item_id"])
    op.create_index("ix_archive_uploader", "archive", ["uploader_id"])
    op.create_index("ix_archive_year_org", "archive", ["year", "college_id", "department_id", "category_id"])
    op.create_index("uq_archive_no", "archive", ["archive_no"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))
    op.create_index("ix_version_archive_no", "archive_version", ["archive_id"])
    op.create_index("ix_version_pdf", "archive_version", ["pdf_file_id"])
    op.create_index("uq_version_no", "archive_version", ["archive_id", "version_no"], unique=True)
    op.create_index("ix_grant_user_exp", "archive_view_grant", ["user_id", "expires_at"])
    op.create_index("uq_grant_archive_user", "archive_view_grant", ["archive_id", "user_id"], unique=True, postgresql_where=sa.text("deleted_at IS NULL"))

    op.create_foreign_key("fk_department_leader", "department", "sys_user", ["leader_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_archive_current_version", "archive", "archive_version", ["current_version_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    op.drop_constraint("fk_department_leader", "department", type_="foreignkey")
    op.drop_constraint("fk_archive_current_version", "archive", type_="foreignkey")

    op.drop_index("uq_academic_year_start", table_name="academic_year")
    op.drop_index("uq_academic_year_label", table_name="academic_year")
    op.drop_index("uq_academic_year_current", table_name="academic_year")
    op.drop_index("ix_academic_year_status", table_name="academic_year")
    op.drop_index("uq_category_code", table_name="archive_category")
    op.drop_index("ix_category_level", table_name="archive_category")
    op.drop_index("ix_category_parent_status", table_name="archive_category")
    op.drop_index("ix_department_leader", table_name="department")
    op.drop_index("uq_department_code", table_name="department")
    op.drop_index("ix_department_parent_type", table_name="department")
    op.drop_index("uq_permission_code", table_name="sys_permission")
    op.drop_index("uq_role_code", table_name="sys_role")
    op.drop_index("uq_requirement_scope", table_name="archive_category_annual_requirement")
    op.drop_index("ix_requirement_category_year", table_name="archive_category_annual_requirement")
    op.drop_index("uq_user_employee_no", table_name="sys_user")
    op.drop_index("uq_user_username", table_name="sys_user")
    op.drop_index("ix_user_org_status", table_name="sys_user")
    op.drop_index("ix_user_real_name", table_name="sys_user")
    op.drop_index("ix_task_year_org", table_name="archive_annual_task")
    op.drop_index("uq_task_scope", table_name="archive_annual_task")
    op.drop_index("ix_task_responsible", table_name="archive_annual_task")
    op.drop_index("ix_task_deadline", table_name="archive_annual_task")
    op.drop_index("ix_file_source", table_name="archive_file")
    op.drop_index("ix_file_md5", table_name="archive_file")
    op.drop_index("ix_file_sha256", table_name="archive_file")
    op.drop_index("ix_file_conversion", table_name="archive_file")
    op.drop_index("ix_file_storage_name", table_name="archive_file")
    op.drop_index("ix_responsible_category", table_name="archive_responsible")
    op.drop_index("uq_responsible_primary", table_name="archive_responsible")
    op.drop_index("ix_responsible_user", table_name="archive_responsible")
    op.drop_index("ix_operation_module_time", table_name="operation_log")
    op.drop_index("ix_operation_target", table_name="operation_log")
    op.drop_index("ix_operation_created", table_name="operation_log")
    op.drop_index("ix_operation_user_time", table_name="operation_log")
    op.drop_index("ix_login_log_username_time", table_name="sys_login_log")
    op.drop_index("ix_login_log_event_time", table_name="sys_login_log")
    op.drop_index("ix_login_log_user_time", table_name="sys_login_log")
    op.drop_index("ix_refresh_token_user_exp", table_name="sys_refresh_token")
    op.drop_index("uq_refresh_token_jti", table_name="sys_refresh_token")
    op.drop_index("ix_refresh_token_hash", table_name="sys_refresh_token")
    op.drop_index("uq_role_permission", table_name="sys_role_permission")
    op.drop_index("uq_user_role", table_name="sys_user_role")
    op.drop_index("uq_config_key", table_name="system_config")
    op.drop_index("ix_config_group", table_name="system_config")
    op.drop_index("ix_task_item_assigned_by", table_name="archive_annual_task_item")
    op.drop_index("ix_task_item_task_status", table_name="archive_annual_task_item")
    op.drop_index("uq_task_item_no", table_name="archive_annual_task_item")
    op.drop_index("ix_task_item_responsible", table_name="archive_annual_task_item")
    op.drop_index("ix_archive_department", table_name="archive")
    op.drop_index("ix_archive_category", table_name="archive")
    op.drop_index("ix_archive_uploader", table_name="archive")
    op.drop_index("ix_archive_task_item", table_name="archive")
    op.drop_index("ix_archive_created_status", table_name="archive")
    op.drop_index("ix_archive_responsible", table_name="archive")
    op.drop_index("uq_archive_no", table_name="archive")
    op.drop_index("ix_archive_college", table_name="archive")
    op.drop_index("ix_archive_year_org", table_name="archive")
    op.drop_index("ix_version_pdf", table_name="archive_version")
    op.drop_index("uq_version_no", table_name="archive_version")
    op.drop_index("ix_version_archive_no", table_name="archive_version")
    op.drop_index("ix_grant_user_exp", table_name="archive_view_grant")
    op.drop_index("uq_grant_archive_user", table_name="archive_view_grant")

    op.drop_table("archive_view_grant")
    op.drop_table("archive_version")
    op.drop_table("archive")
    op.drop_table("archive_annual_task_item")
    op.drop_table("system_config")
    op.drop_table("sys_user_role")
    op.drop_table("sys_role_permission")
    op.drop_table("sys_refresh_token")
    op.drop_table("sys_login_log")
    op.drop_table("operation_log")
    op.drop_table("archive_responsible")
    op.drop_table("archive_file")
    op.drop_table("archive_annual_task")
    op.drop_table("sys_user")
    op.drop_table("archive_category_annual_requirement")
    op.drop_table("sys_role")
    op.drop_table("sys_permission")
    op.drop_table("department")
    op.drop_table("archive_category")
    op.drop_table("academic_year")
