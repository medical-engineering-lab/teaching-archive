"""Phase 34 档案体系重构：维护档案 / 项目档案收口到同一张 archive 表

Revision ID: 0032_archive_system_rework
Revises: 0031_archive_status_rework
Create Date: 2026-10-03

方案见 docs/phase34-archive-system-rework.md 第 3 章。旧年度任务表
（archive_annual_task / archive_annual_task_item）**本迁移不碰**——旧入口只隐藏、
不删表，等新流程稳定后第二阶段再清（见方案第 8 章）。

本迁移内容：

1. `archive` 新增三列
   - `archive_type` VARCHAR(20) NOT NULL DEFAULT 'MAINTENANCE'
   - `project_id` BIGINT NULL -> task_batch.id（项目档案归属的项目）
   - `archived_at` TIMESTAMPTZ NULL（维护档案直通归档 / 项目档案审核通过时写入）
2. `archive` 新增两个 CHECK
   - `ck_archive_type`：只能在 MAINTENANCE / PROJECT 之间取
   - `ck_archive_project_required`：项目档案必须挂项目（否则无协作人可审）
3. `archive_member` 新表（仅项目档案使用，维护档案不建本表）
4. `archive_version` 新增 `source_ref` JSONB（版本快照引用；新版本不覆盖旧行）
5. `review_record` 新表（结构化审核流水，与 sys_operation_log 全量审计并存）
6. `maintenance_item.status` CHECK 放开，新增 `ready`
   —— 项目档案里协作人填完自己那部分后标记完成，等负责人最终提交；
   单人维护档案不使用 ready（提交直接从 pending → archived）。
7. `maintenance_item` 新增 `late_allowed BOOLEAN DEFAULT false` + 索引
   —— Phase 34 管理员「补交」豁免标记：置 True 后忽略截止时间锁定。`deadline` 上加索引
   `ix_maintenance_item_deadline` 供截止扫描与锁定查询使用。

存量行处理：
- `archive.archive_type` 全部落 MAINTENANCE（有 maintenance_item_id 的确实是维护档案，
  其余是旧年度任务历史档案，统一按维护档案口径展示，不做rewriting）；
- 项目档案是**纯新增**概念，存量无数据，无需回填 project_id / archived_at。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
# 2026-10-03 修正：SQLAlchemy 顶层不导出 JSONB，只有 postgresql 方言下有。
# 初版写成 sa.JSONB() → `alembic upgrade head --sql` 在 archive_version.source_ref 处
# AttributeError 退出（该迁移此前从未跑通过，未部署故未暴露）。
# 此处与模型层 app/models/archive.py 使用同一个类型对象（ArchiveMember.assigned_scope /
# ArchiveVersion.source_ref），避免 autogenerate 后再次 alter。
from sqlalchemy.dialects.postgresql import JSONB

revision = "0032_archive_system_rework"
down_revision = "0031_archive_status_rework"
branch_labels = None
depends_on = None


def _add_archive_columns() -> None:
    op.add_column(
        "archive",
        sa.Column(
            "archive_type", sa.String(length=20), nullable=False, server_default="MAINTENANCE"
        ),
    )
    op.add_column("archive", sa.Column("project_id", sa.BigInteger(), nullable=True))
    op.add_column("archive", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_archive_project", "archive", "task_batch", ["project_id"], ["id"], ondelete="SET NULL"
    )
    op.create_index("ix_archive_type", "archive", ["archive_type"])
    op.create_index("ix_archive_project", "archive", ["project_id"])


def _add_archive_checks() -> None:
    op.execute(
        "ALTER TABLE archive ADD CONSTRAINT ck_archive_type "
        "CHECK (archive_type IN ('MAINTENANCE','PROJECT'))"
    )
    op.execute(
        "ALTER TABLE archive ADD CONSTRAINT ck_archive_project_required "
        "CHECK (archive_type <> 'PROJECT' OR project_id IS NOT NULL)"
    )


def _create_archive_member() -> None:
    op.create_table(
        "archive_member",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archive_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("assigned_scope", JSONB(), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "role IN ('OWNER','CONTRIBUTOR')", name="ck_archive_member_role"
        ),
        sa.CheckConstraint(
            "status IN ('pending','draft','ready','returned')",
            name="ck_archive_member_status",
        ),
        sa.ForeignKeyConstraint(["archive_id"], ["archive.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["sys_user.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("archive_id", "user_id", name="uq_archive_member"),
    )
    op.create_index("ix_archive_member_user", "archive_member", ["user_id"])
    op.create_index(
        "ix_archive_member_archive", "archive_member", ["archive_id", "role", "status"]
    )


def _create_review_record() -> None:
    op.create_table(
        "review_record",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archive_id", sa.BigInteger(), nullable=False),
        sa.Column("reviewer_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("from_status", sa.String(length=20), nullable=True),
        sa.Column("to_status", sa.String(length=20), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "action IN ('approve','reject','reopen','owner_transfer')",
            name="ck_review_record_action",
        ),
        sa.ForeignKeyConstraint(["archive_id"], ["archive.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["sys_user.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_review_record_archive", "review_record", ["archive_id"], unique=False
    )
    op.create_index("ix_review_record_reviewer", "review_record", ["reviewer_id"])


def upgrade() -> None:
    _add_archive_columns()
    _add_archive_checks()
    op.add_column("archive_version", sa.Column("source_ref", JSONB(), nullable=True))
    _create_archive_member()
    _create_review_record()
    # maintenance_item 状态放宽：新增协作人「标记完成」的 ready
    op.execute("ALTER TABLE maintenance_item DROP CONSTRAINT IF EXISTS ck_maintenance_item_status")
    op.execute(
        "ALTER TABLE maintenance_item ADD CONSTRAINT ck_maintenance_item_status "
        "CHECK (status IN "
        "('pending','ready','submitted','reviewing','rejected','completed','archived'))"
    )
    # Phase 34：管理员「补交」豁免标记
    op.add_column(
        "maintenance_item",
        sa.Column("late_allowed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index(
        "ix_maintenance_item_deadline", "maintenance_item", ["deadline", "late_allowed"]
    )


def downgrade() -> None:
    op.drop_index("ix_maintenance_item_deadline", table_name="maintenance_item")
    op.drop_column("maintenance_item", "late_allowed")
    op.execute("ALTER TABLE maintenance_item DROP CONSTRAINT IF EXISTS ck_maintenance_item_status")
    op.execute(
        "ALTER TABLE maintenance_item ADD CONSTRAINT ck_maintenance_item_status "
        "CHECK (status IN "
        "('pending','submitted','reviewing','rejected','completed','archived'))"
    )
    op.drop_index("ix_review_record_reviewer", table_name="review_record")
    op.drop_index("ix_review_record_archive", table_name="review_record")
    op.drop_table("review_record")
    op.drop_table("archive_member")
    op.drop_column("archive_version", "source_ref")
    op.execute("ALTER TABLE archive DROP CONSTRAINT IF EXISTS ck_archive_project_required")
    op.execute("ALTER TABLE archive DROP CONSTRAINT IF EXISTS ck_archive_type")
    op.drop_index("ix_archive_project", table_name="archive")
    op.drop_index("ix_archive_type", table_name="archive")
    op.drop_constraint("fk_archive_project", "archive", type_="foreignkey")
    op.drop_column("archive", "archived_at")
    op.drop_column("archive", "project_id")
    op.drop_column("archive", "archive_type")
