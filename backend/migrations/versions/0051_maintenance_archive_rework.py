"""Phase 64：维护档案整改 —— 一个逻辑档案 + 多个年度记录 + 内容版本。

方案见 `docs/phase64-maintenance-archive-rework.md`。

改动：
1. 新建 `archive_revision`（内容与附件版本快照，**不覆盖不删除**历史）；
2. `archive` 加 `series_key`（维护档案稳定分组键）+ `lifecycle_status`（active/closed）；
   - 回填：现存 `archive_type='MAINTENANCE'` 且未删除的档案按
     `MAINT:college=..:department=..:owner=..:category=..:form=..` 生成 `series_key`；
     **同一 series 只给最小 id 的那条**（否则唯一索引建不起来）。
     同一 series 的其它历史重复行**不在本迁移合并** —— 走方案 A 重置，或跑
     `scripts/backfill_archive_revisions.py --apply`（方案 B）。
3. `archive_form_attachment` 加 `deleted_at` / `deleted_by` / `revision_id`（软删除）；
4. `maintenance_item` 状态约束扩为**并集**（维护档案用 draft/finalized/locked/cancelled，
   项目协作人沿用旧值），并对**维护档案**的年度记录做状态归一。

Revision ID: 0051_maintenance_archive_rework
Revises: 0050_rich_text_fields
Create Date: 2026-10-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0051_maintenance_archive_rework"
down_revision = "0050_rich_text_fields"
branch_labels = None
depends_on = None

# 并集：维护档案年度记录（新） + 项目档案协作人（沿用旧值）
_ITEM_STATUSES = (
    "'pending','ready','submitted','reviewing','rejected','completed','archived','cancelled',"
    "'draft','finalized','locked'"
)
# 旧约束（回滚用）
_ITEM_STATUSES_OLD = (
    "'pending','ready','submitted','reviewing','rejected','completed','archived','cancelled'"
)

# 维护档案 series_key 口径（与 app/services/archive_entry_service.build_series_key 同口径）。
#
# ⚠️ 分隔符里的冒号**必须**写成 `\:`：`sa.text()` 会把 `:name` 当绑定参数，
#    `':department='` 会被吃掉、渲染成 `'NULL='` —— SQL 依然合法且不报错，
#    但回填出来的键变成 `MAINT:college=1NULL=2NULL=3...`，与 build_series_key() 不一致，
#    之后按 series_key 查既有档案查不到，就会**为同一档案重复建新档案**。
#    注意 `'MAINT:college='` 因冒号前是字母 `T` 而侥幸逃过，症状只错一半，肉眼极难发现。
#    `::text` 是双冒号类型转换，SQLAlchemy 本就识别，**不要**转义。
#    回归守卫：backend/tests/test_phase64_migration_series_key.py
#
# Phase 72（2026-10-06）：公式**带 year** —— 「不同年 = 不同档案」（拍板 3）。
# 本迁移在线上从未执行过（部署走 init_db.py，series_key 全 NULL），改表达式安全；
# 若已有环境按旧公式回填过，需用数据订正脚本重算（phase72 §12 风险 3）。
_SERIES_EXPR = (
    "'MAINT:college=' || a.college_id"
    " || '\\:department=' || a.department_id"
    " || '\\:owner=' || a.responsible_user_id"
    " || '\\:category=' || a.category_id"
    " || '\\:form=' || COALESCE(mi.form_id::text, '0')"
    " || '\\:year=' || a.year"
)


def upgrade() -> None:
    _create_archive_revision()
    _extend_archive()
    _soft_delete_attachments()
    _rework_item_status()


def downgrade() -> None:
    _revert_item_status()
    _drop_soft_delete_attachments()
    _shrink_archive()
    op.drop_index("ix_revision_pdf", table_name="archive_revision")
    op.drop_index("ix_revision_item", table_name="archive_revision")
    op.drop_index("ix_revision_archive", table_name="archive_revision")
    op.drop_index("uq_revision_item_no", table_name="archive_revision")
    op.drop_table("archive_revision")


# --------------------------------------------------------------------------- 1


def _create_archive_revision() -> None:
    op.create_table(
        "archive_revision",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "archive_id",
            sa.BigInteger(),
            sa.ForeignKey("archive.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "maintenance_item_id",
            sa.BigInteger(),
            sa.ForeignKey("maintenance_item.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("revision_no", sa.Integer(), nullable=False),
        sa.Column("change_type", sa.String(20), nullable=False, server_default="save"),
        sa.Column("content_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "attachment_manifest_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column(
            "pdf_version_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_version.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_by",
            sa.BigInteger(),
            sa.ForeignKey("sys_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "change_type IN ('save','restore','attachment')",
            name="ck_archive_revision_change_type",
        ),
        sa.CheckConstraint("revision_no >= 1", name="ck_archive_revision_no"),
    )
    op.create_index(
        "uq_revision_item_no",
        "archive_revision",
        ["maintenance_item_id", "revision_no"],
        unique=True,
        postgresql_where=sa.text("maintenance_item_id IS NOT NULL"),
    )
    op.create_index("ix_revision_archive", "archive_revision", ["archive_id", "created_at"])
    op.create_index(
        "ix_revision_item",
        "archive_revision",
        ["maintenance_item_id", sa.text("revision_no DESC")],
    )
    op.create_index("ix_revision_pdf", "archive_revision", ["pdf_version_id"])


# --------------------------------------------------------------------------- 2


def _extend_archive() -> None:
    op.add_column("archive", sa.Column("series_key", sa.String(255), nullable=True))
    op.add_column(
        "archive",
        sa.Column(
            "lifecycle_status", sa.String(20), nullable=False, server_default="active"
        ),
    )
    op.create_check_constraint(
        "ck_archive_lifecycle_status",
        "archive",
        "lifecycle_status IN ('active','closed')",
    )
    op.create_index(
        "uq_archive_series_key",
        "archive",
        ["series_key"],
        unique=True,
        postgresql_where=sa.text("series_key IS NOT NULL AND deleted_at IS NULL"),
    )
    op.create_index("ix_archive_lifecycle", "archive", ["lifecycle_status", "archive_type"])

    # 回填 series_key：同一 series 只给最小 id 那条（唯一索引约束）
    op.execute(
        sa.text(
            f"""
            UPDATE archive a
               SET series_key = s.series
              FROM (
                SELECT DISTINCT ON (series) series, id
                  FROM (
                    SELECT a.id, {_SERIES_EXPR} AS series
                      FROM archive a
                      JOIN maintenance_item mi ON mi.id = a.maintenance_item_id
                     WHERE a.archive_type = 'MAINTENANCE'
                       AND a.deleted_at IS NULL
                  ) t
                 ORDER BY series, id
              ) s
             WHERE a.id = s.id
            """  # noqa: S608 - 无外部输入，表达式为常量拼接
        )
    )
    # 现存维护档案生命周期一律 active（server_default 已覆盖其它类型）
    op.execute(
        sa.text(
            "UPDATE archive SET lifecycle_status = 'active' "
            "WHERE archive_type = 'MAINTENANCE' AND lifecycle_status <> 'active'"
        )
    )


# --------------------------------------------------------------------------- 3


def _soft_delete_attachments() -> None:
    op.add_column(
        "archive_form_attachment",
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "archive_form_attachment",
        sa.Column(
            "deleted_by",
            sa.BigInteger(),
            sa.ForeignKey("sys_user.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column(
        "archive_form_attachment",
        sa.Column(
            "revision_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_revision.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_form_attachment_revision", "archive_form_attachment", ["revision_id"]
    )
    op.create_index(
        "ix_form_attachment_deleted", "archive_form_attachment", ["instance_id", "deleted_at"]
    )


# --------------------------------------------------------------------------- 4


def _rework_item_status() -> None:
    op.drop_constraint("ck_maintenance_item_status", "maintenance_item", type_="check")
    op.create_check_constraint(
        "ck_maintenance_item_status", "maintenance_item", f"status IN ({_ITEM_STATUSES})"
    )
    op.create_index(
        "ix_maintenance_item_archive_year",
        "maintenance_item",
        ["archive_id", "year", "term"],
    )
    # 维护档案的年度记录状态归一（项目档案的行不动）
    op.execute(
        sa.text(
            """
            UPDATE maintenance_item mi
               SET status = CASE mi.status
                              WHEN 'pending'   THEN 'draft'
                              WHEN 'rejected'  THEN 'draft'
                              WHEN 'submitted' THEN 'finalized'
                              WHEN 'reviewing' THEN 'finalized'
                              WHEN 'ready'     THEN 'finalized'
                              WHEN 'completed' THEN 'finalized'
                              WHEN 'archived'  THEN 'finalized'
                              ELSE mi.status
                            END
              FROM archive a
             WHERE mi.archive_id = a.id
               AND a.archive_type = 'MAINTENANCE'
               AND mi.status NOT IN ('draft','finalized','locked','cancelled')
            """
        )
    )


# --------------------------------------------------------------------------- down


def _revert_item_status() -> None:
    op.execute(
        sa.text(
            """
            UPDATE maintenance_item mi
               SET status = CASE mi.status
                              WHEN 'draft'     THEN 'pending'
                              WHEN 'finalized' THEN 'archived'
                              WHEN 'locked'    THEN 'archived'
                              ELSE mi.status
                            END
              FROM archive a
             WHERE mi.archive_id = a.id
               AND a.archive_type = 'MAINTENANCE'
               AND mi.status IN ('draft','finalized','locked')
            """
        )
    )
    op.drop_index("ix_maintenance_item_archive_year", table_name="maintenance_item")
    op.drop_constraint("ck_maintenance_item_status", "maintenance_item", type_="check")
    op.create_check_constraint(
        "ck_maintenance_item_status",
        "maintenance_item",
        f"status IN ({_ITEM_STATUSES_OLD})",
    )


def _drop_soft_delete_attachments() -> None:
    op.drop_index("ix_form_attachment_deleted", table_name="archive_form_attachment")
    op.drop_index("ix_form_attachment_revision", table_name="archive_form_attachment")
    op.drop_column("archive_form_attachment", "revision_id")
    op.drop_column("archive_form_attachment", "deleted_by")
    op.drop_column("archive_form_attachment", "deleted_at")


def _shrink_archive() -> None:
    op.drop_index("ix_archive_lifecycle", table_name="archive")
    op.drop_index("uq_archive_series_key", table_name="archive")
    op.drop_constraint("ck_archive_lifecycle_status", "archive", type_="check")
    op.drop_column("archive", "lifecycle_status")
    op.drop_column("archive", "series_key")
