"""add archive forms (online form engine, Phase 17)

Revision ID: 0008_archive_forms
Revises: 0007_notification
Create Date: 2026-09-29

方案定稿见 `docs/archive-forms.md`（总原则 6 条 / 表类型 A-F / PDF 管线）。

- `archive_form`：85 张纵表的**目录**（表号/名称/结构类型/周期/绑定栏目）。
- `archive_form_version`：模板**版本**——历史数据绑定版本，模板改动 = 新版本。
- `archive_form_field`：字段定义，挂在版本下（v1/v2 字段集可不同）。
- `archive_form_instance`：填报实例 = 表 × 版本 × 任务项；**审核单元仍是任务项**，本表不设状态列。
- `archive_form_data`：填报内容（与实例 1:1，jsonb），可编辑性由任务项状态派生。
- `archive_form_pdf`：PDF 归档成果，不可变；重生成产生新行，旧 PDF 永不覆盖。

本迁移只建结构，不写数据；85 张表目录与表18-1 v1 字段由幂等脚本
`scripts/seed_forms.py` 写入（在线表单属可选能力，不进生产 `init_db`）。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0008_archive_forms"
down_revision: str | None = "0007_notification"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FORM_TYPES = "'doc','repeating','rich','semester_table','matrix','composite'"
_FORM_FREQUENCIES = "'annual','semester','on_change','first','na'"
_FIELD_TYPES = (
    "'text','textarea','date','number','select','radio','checkbox','attachment','table','matrix'"
)


def _create_form_table() -> None:
    op.create_table(
        "archive_form",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("form_no", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column(
            "form_type", sa.String(length=20), nullable=False, server_default=sa.text("'repeating'")
        ),
        sa.Column(
            "form_frequency", sa.String(length=20), nullable=False, server_default=sa.text("'annual'")
        ),
        sa.Column("category_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default=sa.text("1")),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["category_id"], ["archive_category.id"], name="fk_form_category", ondelete="SET NULL"
        ),
        sa.CheckConstraint(f"form_type IN ({_FORM_TYPES})", name="ck_form_type"),
        sa.CheckConstraint(f"form_frequency IN ({_FORM_FREQUENCIES})", name="ck_form_frequency"),
        sa.CheckConstraint("status IN (0,1)", name="ck_form_status"),
    )
    op.create_index("uq_form_no", "archive_form", ["form_no"], unique=True)


def _create_version_table() -> None:
    op.create_table(
        "archive_form_version",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("form_id", sa.BigInteger(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("template_path", sa.String(length=500), nullable=True),
        sa.Column("effective_year", sa.SmallInteger(), nullable=True),
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default=sa.text("1")),
        sa.Column("remark", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["form_id"], ["archive_form.id"], name="fk_form_version_form", ondelete="CASCADE"
        ),
        sa.CheckConstraint("version_no >= 1", name="ck_form_version_no"),
        sa.CheckConstraint("status IN (0,1)", name="ck_form_version_status"),
    )
    op.create_index(
        "uq_form_version", "archive_form_version", ["form_id", "version_no"], unique=True
    )


def _create_field_table() -> None:
    op.create_table(
        "archive_form_field",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("key", sa.String(length=50), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("field_type", sa.String(length=20), nullable=False, server_default=sa.text("'text'")),
        sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("options", JSONB(), nullable=True),
        sa.Column("default_value", JSONB(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["archive_form_version.id"],
            name="fk_form_field_version",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(f"field_type IN ({_FIELD_TYPES})", name="ck_form_field_type"),
    )
    op.create_index(
        "uq_form_field_key", "archive_form_field", ["version_id", "key"], unique=True
    )
    op.create_index(
        "ix_form_field_version_sort", "archive_form_field", ["version_id", "sort_order"]
    )


def _create_instance_table() -> None:
    op.create_table(
        "archive_form_instance",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("form_id", sa.BigInteger(), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("task_item_id", sa.BigInteger(), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("term", sa.SmallInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("college_id", sa.BigInteger(), nullable=True),
        sa.Column("department_id", sa.BigInteger(), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(["form_id"], ["archive_form.id"], name="fk_form_instance_form"),
        sa.ForeignKeyConstraint(
            ["version_id"], ["archive_form_version.id"], name="fk_form_instance_version"
        ),
        sa.ForeignKeyConstraint(
            ["task_item_id"],
            ["archive_annual_task_item.id"],
            name="fk_form_instance_task_item",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["sys_user.id"], name="fk_form_instance_creator", ondelete="SET NULL"
        ),
        sa.CheckConstraint("year BETWEEN 2000 AND 2100", name="ck_form_instance_year"),
        sa.CheckConstraint("term BETWEEN 0 AND 2", name="ck_form_instance_term"),
    )
    op.create_index(
        "uq_form_instance", "archive_form_instance", ["task_item_id", "form_id"], unique=True
    )
    op.create_index(
        "ix_form_instance_form_year", "archive_form_instance", ["form_id", "year", "term"]
    )
    op.create_index("ix_form_instance_org_year", "archive_form_instance", ["department_id", "year"])


def _create_data_table() -> None:
    op.create_table(
        "archive_form_data",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("instance_id", sa.BigInteger(), nullable=False),
        sa.Column("content", JSONB(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["instance_id"], ["archive_form_instance.id"], name="fk_form_data_instance"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["sys_user.id"], name="fk_form_data_updater", ondelete="SET NULL"
        ),
    )
    op.create_index("uq_form_data_instance", "archive_form_data", ["instance_id"], unique=True)


def _create_pdf_table() -> None:
    op.create_table(
        "archive_form_pdf",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("instance_id", sa.BigInteger(), nullable=False),
        sa.Column("version_id", sa.BigInteger(), nullable=False),
        sa.Column("pdf_no", sa.String(length=40), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("storage_path", sa.String(length=500), nullable=False),
        sa.Column("file_hash", sa.String(length=64), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("generated_by", sa.BigInteger(), nullable=True),
        sa.Column(
            "generated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.ForeignKeyConstraint(
            ["instance_id"], ["archive_form_instance.id"], name="fk_form_pdf_instance"
        ),
        sa.ForeignKeyConstraint(
            ["version_id"], ["archive_form_version.id"], name="fk_form_pdf_version"
        ),
        sa.ForeignKeyConstraint(
            ["generated_by"], ["sys_user.id"], name="fk_form_pdf_generator", ondelete="SET NULL"
        ),
    )
    op.create_index("uq_form_pdf_no", "archive_form_pdf", ["pdf_no"], unique=True)
    op.create_index("ix_form_pdf_instance_time", "archive_form_pdf", ["instance_id", "generated_at"])


def upgrade() -> None:
    _create_form_table()
    _create_version_table()
    _create_field_table()
    _create_instance_table()
    _create_data_table()
    _create_pdf_table()


def downgrade() -> None:
    op.drop_table("archive_form_pdf")
    op.drop_table("archive_form_data")
    op.drop_table("archive_form_instance")
    op.drop_table("archive_form_field")
    op.drop_table("archive_form_version")
    op.drop_table("archive_form")
