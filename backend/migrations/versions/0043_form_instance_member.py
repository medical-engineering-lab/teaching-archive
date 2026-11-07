"""Phase 57：表格实例按成员隔离。

Revision ID: 0043_form_instance_member
Revises: 0042_project_form_ids
Create Date: 2026-10-05

## 需求

同一项目档案下，每位成员必须拥有独立的在线表格实例——每人只看/只改自己的那份；
负责人可只读查看所有人的实例，维护管理员可只读查看维护档案实例。

## 改动

1. `archive_form_instance` 新增 `member_user_id`（可空，指向 `sys_user`）；
2. 原档案通道唯一索引升级为
   `(archive_id, form_id, member_user_id, seq) WHERE archive_id IS NOT NULL`；
3. 存量回填：
   - PROJECT：档案下只有一名成员时直接归属该成员；无成员时回退负责人；多名成员保留 NULL 待人工确认；
   - MAINTENANCE：优先按 `archive.maintenance_item_id -> maintenance_item.user_id`，
     无维护项时回退档案负责人。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0043_form_instance_member"
down_revision = "0042_project_form_ids"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "archive_form_instance",
        sa.Column("member_user_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_form_instance_member",
        "archive_form_instance",
        "sys_user",
        ["member_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_form_instance_member",
        "archive_form_instance",
        ["member_user_id"],
    )

    # 先放开旧的 (archive_id, form_id, seq) 唯一口径，再按人回填。
    op.drop_index("uq_form_instance_archive", table_name="archive_form_instance")
    op.create_index(
        "uq_form_instance_archive",
        "archive_form_instance",
        ["archive_id", "form_id", "member_user_id", "seq"],
        unique=True,
        postgresql_where=sa.text("archive_id IS NOT NULL"),
    )

    # PROJECT：单成员直接归属；多成员/无成员保留 NULL，交给人工确认。
    op.execute(
        sa.text(
            """
            UPDATE archive_form_instance AS i
               SET member_user_id = member.user_id
              FROM archive AS a
              JOIN LATERAL (
                    SELECT am.user_id
                      FROM archive_member AS am
                     WHERE am.archive_id = a.id
                     ORDER BY CASE WHEN am.role = 'OWNER' THEN 0 ELSE 1 END, am.id
                     LIMIT 1
                   ) AS member ON TRUE
             WHERE i.archive_id = a.id
               AND a.archive_type = 'PROJECT'
               AND i.member_user_id IS NULL
               AND (
                    SELECT COUNT(*)
                      FROM archive_member AS am2
                     WHERE am2.archive_id = a.id
                   ) = 1
            """
        )
    )

    # PROJECT 无成员行（例如历史手工项目档案）也没有可分配对象时，回退档案负责人。
    op.execute(
        sa.text(
            """
            UPDATE archive_form_instance AS i
               SET member_user_id = a.responsible_user_id
              FROM archive AS a
             WHERE i.archive_id = a.id
               AND a.archive_type = 'PROJECT'
               AND i.member_user_id IS NULL
               AND a.responsible_user_id IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1
                      FROM archive_member AS am
                     WHERE am.archive_id = a.id
                   )
            """
        )
    )

    # MAINTENANCE：优先归属维护项用户；手工维护档案回退到档案负责人。
    op.execute(
        sa.text(
            """
            UPDATE archive_form_instance AS i
               SET member_user_id = COALESCE(mi.user_id, a.responsible_user_id)
              FROM archive AS a
              LEFT JOIN maintenance_item AS mi ON mi.id = a.maintenance_item_id
             WHERE i.archive_id = a.id
               AND a.archive_type = 'MAINTENANCE'
               AND i.member_user_id IS NULL
               AND COALESCE(mi.user_id, a.responsible_user_id) IS NOT NULL
            """
        )
    )
    # 兼容少数历史数据：maintenance_item 通过 archive_id 反挂、但档案侧未回填 maintenance_item_id。
    op.execute(
        sa.text(
            """
            UPDATE archive_form_instance AS i
               SET member_user_id = mi.user_id
              FROM archive AS a
              JOIN maintenance_item AS mi ON mi.archive_id = a.id
             WHERE i.archive_id = a.id
               AND a.archive_type = 'MAINTENANCE'
               AND a.maintenance_item_id IS NULL
               AND i.member_user_id IS NULL
            """
        )
    )


def downgrade() -> None:
    # 回滚后无法表达「同档案同表多人多份」，按原口径保留每组最小 id 的实例。
    op.execute(
        sa.text(
            """
            DELETE FROM archive_form_instance AS a
             USING archive_form_instance AS b
             WHERE a.archive_id IS NOT NULL
               AND a.archive_id = b.archive_id
               AND a.form_id = b.form_id
               AND a.seq = b.seq
               AND a.id > b.id
            """
        )
    )
    op.drop_index("uq_form_instance_archive", table_name="archive_form_instance")
    op.create_index(
        "uq_form_instance_archive",
        "archive_form_instance",
        ["archive_id", "form_id", "seq"],
        unique=True,
        postgresql_where=sa.text("archive_id IS NOT NULL"),
    )
    op.drop_index("ix_form_instance_member", table_name="archive_form_instance")
    op.drop_constraint("fk_form_instance_member", "archive_form_instance", type_="foreignkey")
    op.drop_column("archive_form_instance", "member_user_id")
