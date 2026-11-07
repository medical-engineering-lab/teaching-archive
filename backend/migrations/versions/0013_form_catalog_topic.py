"""Phase 23 阶段六 6.1：表 ↔ 主题多对多（form_catalog_topic）。

主题 = 栏目树顶层节点（archive_category.level == 1，S1–S9）。
回填：archive_form.category_id → 其顶层祖先，幂等插入多对多。
详见 docs/phase23-stage6-task-center.md 第 6 节。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0013_form_catalog_topic"
down_revision = "0012_user_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "form_catalog_topic",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column(
            "form_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_form.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "topic_id",
            sa.BigInteger(),
            sa.ForeignKey("archive_category.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("form_id", "topic_id", name="uq_form_topic"),
    )
    op.create_index("ix_form_topic_topic", "form_catalog_topic", ["topic_id"])

    # 幂等回填：先构造「每个栏目 → 顶层主题」映射，再把每张表的 category_id 映射到主题。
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
            INSERT INTO form_catalog_topic (form_id, topic_id)
            SELECT DISTINCT f.id, chain.root_id
              FROM archive_form f
              JOIN chain ON chain.node_id = f.category_id
            ON CONFLICT DO NOTHING
            """
        )
    )


def downgrade() -> None:
    op.drop_index("ix_form_topic_topic", table_name="form_catalog_topic")
    op.drop_table("form_catalog_topic")
