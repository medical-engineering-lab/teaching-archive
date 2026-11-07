"""任务类型：年度任务 / 临时任务（2026-09-30）。

- `archive_annual_task.kind`：ANNUAL（年度任务，默认）/ ADHOC（临时任务）；
- 全部既有数据按 ANNUAL 处理（默认值回填，不影响历史统计口径）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0017_task_kind"
down_revision = "0016_form_instance_seq"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive_annual_task",
        sa.Column("kind", sa.String(length=12), nullable=False, server_default="ANNUAL"),
    )
    op.create_check_constraint(
        "ck_task_kind", "archive_annual_task", "kind IN ('ANNUAL','ADHOC')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_task_kind", "archive_annual_task", type_="check")
    op.drop_column("archive_annual_task", "kind")