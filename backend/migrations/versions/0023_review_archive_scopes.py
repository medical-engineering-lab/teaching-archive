"""archive prev_status + review_kind 支持删除审核

Revision ID: 0023_review_archive_scopes
Revises: 0022_review_scope_level
Create Date: 2026-10-01

2026-10-01 整改：
- `archive.prev_status`：档案删除申请前的状态，删除审核被退回时按此还原；
- 放宽 `ck_archive_review_kind`，允许 `ARCHIVE_DELETE`（档案删除审核）。

说明：删除审核**不新增配置项**——拿到教研室 / 学院审核权的人即可审核删除，
与手动上传（归档提交）、档案修改共用同一套审核授权。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0023_review_archive_scopes"
down_revision = "0022_review_scope_level"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive",
        sa.Column("prev_status", sa.String(length=20), nullable=True),
    )
    op.drop_constraint("ck_archive_review_kind", "archive", type_="check")
    op.create_check_constraint(
        "ck_archive_review_kind",
        "archive",
        "review_kind IS NULL OR review_kind IN "
        "('ARCHIVE_SUBMIT','ARCHIVE_EDIT','ARCHIVE_DELETE')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_archive_review_kind", "archive", type_="check")
    op.create_check_constraint(
        "ck_archive_review_kind",
        "archive",
        "review_kind IS NULL OR review_kind IN ('ARCHIVE_SUBMIT','ARCHIVE_EDIT')",
    )
    op.drop_column("archive", "prev_status")
