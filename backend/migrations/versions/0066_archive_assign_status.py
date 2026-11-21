"""2026-11-17：档案新增「分配状态」`assign_status`（unassigned / assigned）。

背景：档案按组织分级保存——**院系保存院系的档案（院系级，尚未下发给教研室）**，
**教研室保存本室档案**，两两独立。院系级档案在教研室主任看来是「未分配」，
可认领到本室；`assign_status` 与「归哪个组织」解耦，因此单独落一列，不塞进 `status`。

- 默认 `assigned`：历史数据与教研室/教师创建的档案都已是「已分配」；
- 学院管理员建档案时若**未选教研室**（`department_id = college_id`），服务层会写成
  `unassigned`，进入公共池，等教研室主任认领。

Revision ID: 0066_archive_assign_status
Revises: 0065_form_field_options
Create Date: 2026-11-17
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0066_archive_assign_status"
down_revision = "0065_form_field_options"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive",
        sa.Column(
            "assign_status",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'assigned'"),
        ),
    )
    op.create_check_constraint(
        "ck_archive_assign_status",
        "archive",
        "assign_status IN ('unassigned','assigned')",
    )
    op.create_index(
        "ix_archive_pool",
        "archive",
        ["college_id", "assign_status"],
        unique=False,
        postgresql_where=sa.text("assign_status = 'unassigned'"),
    )
    # 历史数据里已经存在的「学院级」档案（department_id = college_id）本质就是院系级未下发件，
    # 标成 unassigned，让教研室主任能在公共池里看到并认领。
    op.execute(
        """
        UPDATE archive a
           SET assign_status = 'unassigned'
         WHERE a.department_id = a.college_id
           AND a.deleted_at IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_archive_pool", table_name="archive")
    op.drop_constraint("ck_archive_assign_status", "archive", type_="check")
    op.drop_column("archive", "assign_status")
