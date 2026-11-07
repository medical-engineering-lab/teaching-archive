"""archive.edit_pdf_dirty：只有在线表格内容真的改动才重新生成归档 PDF

Revision ID: 0024_archive_edit_pdf_dirty
Revises: 0023_review_archive_scopes
Create Date: 2026-10-01

2026-10-01 修复：已归档档案「编辑→提交修改审核→通过」会重新生成归档 PDF 并追加版本。
如果只是改了名称/编号/说明等元数据，表格内容没变，却仍然追加一个同名新版本，
版本链会堆出一串同名 PDF（每份只是生成时间戳不同）。

新增标记位 `edit_pdf_dirty`：
- 仅当用户在**在线表格**里保存过草稿（`save_draft(archive_id=...)`）时置 True；
- 审核通过时只有该标记为 True 才重新生成/追加版本，然后清零；
- 纯元数据编辑仍按「档案修改项目」走审核，但不会再产生重复版本。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0024_archive_edit_pdf_dirty"
down_revision = "0023_review_archive_scopes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive",
        sa.Column(
            "edit_pdf_dirty",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )


def downgrade() -> None:
    op.drop_column("archive", "edit_pdf_dirty")
