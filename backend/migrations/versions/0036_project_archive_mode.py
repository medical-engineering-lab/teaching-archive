"""Phase 47 项目档案模式（三态 `archive_mode`）

Revision ID: 0036_project_archive_mode
Revises: 0035_amend_two_stage
Create Date: 2026-10-04

方案见 docs/phase47-project-config-mode.md（Phase 36 §3.2 R6 拍板）。

本迁移内容：

1. `archive` 表新增 **`archive_mode`**（`VARCHAR(20)`，NOT NULL，`server_default='FORM_AND_ATTACHMENT'`）：
   - `FORM_ONLY`            只能在线填表
   - `ATTACHMENT_ONLY`      只能上传附件
   - `FORM_AND_ATTACHMENT`  两者都允许
   **存量行全部落 `FORM_AND_ATTACHMENT`** —— 老项目行为零变化（不会突然被禁附件）；
   **新建项目档案**由 `create_project` 显式写 `FORM_ONLY`（需求 R6），维护档案取默认值（模式对其无意义）。
2. CHECK `ck_archive_mode` 限定三态；索引 `ix_archive_mode`(`archive_type`, `archive_mode`)。

不新增表、不删旧数据、不改 review_grant 机制。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0036_project_archive_mode"
down_revision = "0035_amend_two_stage"
branch_labels = None
depends_on = None

_MODES = "('FORM_ONLY','ATTACHMENT_ONLY','FORM_AND_ATTACHMENT')"


def upgrade() -> None:
    op.add_column(
        "archive",
        sa.Column(
            "archive_mode",
            sa.String(length=20),
            nullable=False,
            server_default="FORM_AND_ATTACHMENT",
        ),
    )
    op.create_check_constraint("ck_archive_mode", "archive", f"archive_mode IN {_MODES}")
    op.create_index("ix_archive_mode", "archive", ["archive_type", "archive_mode"])


def downgrade() -> None:
    op.drop_index("ix_archive_mode", table_name="archive")
    op.drop_constraint("ck_archive_mode", "archive", type_="check")
    op.drop_column("archive", "archive_mode")
