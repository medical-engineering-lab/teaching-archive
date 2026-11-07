"""Phase 23 阶段六 8.12 实施增补：同一张表多份实例（copies 严格校验）。

- archive_form_instance 加 seq（同表第几份，默认 1）；
- 唯一约束 uq_form_instance(task_item_id, form_id) 升级为 (task_item_id, form_id, seq)；
- done 判定改为 count(非空实例) >= copies（服务层，见 task_service）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0016_form_instance_seq"
down_revision = "0015_task_required_form"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive_form_instance",
        sa.Column("seq", sa.Integer(), nullable=False, server_default="1"),
    )
    op.drop_index("uq_form_instance", table_name="archive_form_instance")
    op.create_index(
        "uq_form_instance",
        "archive_form_instance",
        ["task_item_id", "form_id", "seq"],
        unique=True,
    )
    op.create_check_constraint(
        "ck_form_instance_seq", "archive_form_instance", "seq >= 1"
    )


def downgrade() -> None:
    # 回滚前要求同表多份数据先收敛为 1 份，否则唯一约束冲突
    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            DELETE FROM archive_form_instance a
             USING archive_form_instance b
             WHERE a.task_item_id = b.task_item_id
               AND a.form_id = b.form_id
               AND a.seq > b.seq
            """
        )
    )
    op.drop_constraint("ck_form_instance_seq", "archive_form_instance", type_="check")
    op.drop_index("uq_form_instance", table_name="archive_form_instance")
    op.create_index(
        "uq_form_instance",
        "archive_form_instance",
        ["task_item_id", "form_id"],
        unique=True,
    )
    op.drop_column("archive_form_instance", "seq")
