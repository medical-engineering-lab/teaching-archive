"""2026-11-19：栏目新增「填报类型」`entry_mode` 与「需佐证材料」`needs_evidence`。

背景：81 个叶栏目（T01…T85-2）各自的维护形态是**栏目固有属性**，不该每建一份档案
都由人来选。用户给定的清单把每一项定为三类：

- `UPLOAD` 文件上传：维护老师上传 word（如 T01 发展史、T26 集体备课记录）；
- `FORM`   表格：多人填写在线表格，最后由一人审核，另配佐证材料（word）；
- `AUTO`   自动计算：由其他表格汇总得出（如 T19 教师授课情况汇总），不单独填报。

另有 17 项标注「佐证材料」，用 `needs_evidence` 单独标记（`UPLOAD` 与 `FORM` 都可能带）。

默认值取 `FORM`：能让存量 244 份档案的行为（`FORM_AND_ATTACHMENT`）保持不变，
未列入清单的栏目也不会因为迁移而突然变成「只能传附件」。

Revision ID: 0067_category_entry_mode
Revises: 0066_archive_assign_status
Create Date: 2026-11-19
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0067_category_entry_mode"
down_revision = "0066_archive_assign_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive_category",
        sa.Column(
            "entry_mode",
            sa.String(length=20),
            nullable=False,
            server_default=sa.text("'FORM'"),
        ),
    )
    op.add_column(
        "archive_category",
        sa.Column(
            "needs_evidence",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.create_check_constraint(
        "ck_category_entry_mode",
        "archive_category",
        "entry_mode IN ('UPLOAD','FORM','AUTO')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_category_entry_mode", "archive_category", type_="check")
    op.drop_column("archive_category", "needs_evidence")
    op.drop_column("archive_category", "entry_mode")
