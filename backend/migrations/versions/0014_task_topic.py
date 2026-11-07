"""Phase 23 阶段六 6.2：任务绑定主题（archive_annual_task.topic_id）。

过渡态：加列 + 递归 CTE 从 category_id 幂等回填顶层祖先主题；
旧唯一键 uq_task_scope 保留（topic 唯一键与重复任务合并随 6.5/6.8）。
详见 docs/phase23-stage6-task-center.md 第 7 节。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0014_task_topic"
down_revision = "0013_form_catalog_topic"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive_annual_task",
        sa.Column(
            "topic_id",
            sa.BigInteger(),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "fk_task_topic_category",
        "archive_annual_task",
        "archive_category",
        ["topic_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_task_topic", "archive_annual_task", ["topic_id"])

    # 幂等回填：任务栏目 → 顶层祖先主题。
    bind = op.get_bind()
    bind.execute(
        sa.text(
            """
            WITH RECURSIVE chain(node_id, root_id) AS (
                SELECT id, id FROM archive_category
                 WHERE parent_id IS NULL AND deleted_at IS NULL
                UNION ALL
                SELECT c.id, chain.root_id
                  FROM archive_category c
                  JOIN chain ON c.parent_id = chain.node_id
            )
            UPDATE archive_annual_task t
               SET topic_id = chain.root_id
              FROM chain
             WHERE chain.node_id = t.category_id
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_task_topic", table_name="archive_annual_task")
    op.drop_constraint("fk_task_topic_category", "archive_annual_task", type_="foreignkey")
    op.drop_column("archive_annual_task", "topic_id")
