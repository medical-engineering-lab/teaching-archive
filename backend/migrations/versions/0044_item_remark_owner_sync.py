"""Phase 57：维护项说明 + 项目负责人同步。

Revision ID: 0044_item_remark_owner_sync
Revises: 0043_form_instance_member
Create Date: 2026-10-05

## 改动

1. `maintenance_item` 新增 `remark`：教研室配置学院项目时写给教师的说明，
   不依赖 `maintenance_assignment`（无表/仅附件维护项不一定有可用配置行）。
2. 回填历史说明：从 `maintenance_assignment.remark` 同步到对应维护项。
3. 同步存量项目负责人：以 `archive_member.role='OWNER'` 为唯一真源，
   修正 `archive.responsible_user_id` 仍停留在创建占位人的情况。
4. 给存量进行中/已退回项目的每位成员补齐“无表”维护项，
   修复教研室自建项目在教师端不可见的问题。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0044_item_remark_owner_sync"
down_revision = "0043_form_instance_member"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "maintenance_item",
        sa.Column("remark", sa.String(length=500), nullable=True),
    )
    op.execute(
        sa.text(
            """
            UPDATE maintenance_item AS i
               SET remark = a.remark
              FROM maintenance_assignment AS a
             WHERE i.assignment_id = a.id
               AND i.remark IS NULL
               AND a.remark IS NOT NULL
            """
        )
    )
    # 存量项目成员可见性：只补进行中/已退回项目，终态不再制造待办。
    op.execute(
        sa.text(
            """
            INSERT INTO maintenance_item (
                assignment_id,
                form_id,
                user_id,
                college_id,
                department_id,
                year,
                term,
                status,
                source_type,
                deadline,
                archive_id,
                remark
            )
            SELECT NULL,
                   NULL,
                   am.user_id,
                   a.college_id,
                   a.department_id,
                   a.year,
                   COALESCE(tb.term, 0),
                   'pending',
                   'DEPARTMENT_CONFIG',
                   tb.deadline,
                   a.id,
                   NULL
              FROM archive AS a
              JOIN archive_member AS am ON am.archive_id = a.id
              LEFT JOIN task_batch AS tb ON tb.id = a.project_id
             WHERE a.archive_type = 'PROJECT'
               AND a.status IN ('draft', 'rejected')
               AND a.college_id IS NOT NULL
               AND a.department_id IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1
                      FROM maintenance_item AS mi
                     WHERE mi.archive_id = a.id
                       AND mi.user_id = am.user_id
                       AND mi.status <> 'cancelled'
                   )
            """
        )
    )

    op.execute(
        sa.text(
            """
            UPDATE archive AS a
               SET responsible_user_id = (
                    SELECT am.user_id
                      FROM archive_member AS am
                     WHERE am.archive_id = a.id
                       AND am.role = 'OWNER'
                     ORDER BY am.id
                     LIMIT 1
                   )
             WHERE a.archive_type = 'PROJECT'
               AND EXISTS (
                    SELECT 1
                      FROM archive_member AS am2
                     WHERE am2.archive_id = a.id
                       AND am2.role = 'OWNER'
                   )
               AND a.responsible_user_id IS DISTINCT FROM (
                    SELECT am3.user_id
                      FROM archive_member AS am3
                     WHERE am3.archive_id = a.id
                       AND am3.role = 'OWNER'
                     ORDER BY am3.id
                     LIMIT 1
                   )
            """
        )
    )


def downgrade() -> None:
    op.drop_column("maintenance_item", "remark")
