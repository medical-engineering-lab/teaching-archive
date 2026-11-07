"""Phase 57：存量绑定表项目成员补实际表格维护项。

Revision ID: 0045_project_bound_member_forms
Revises: 0044_item_remark_owner_sync
Create Date: 2026-10-05

## 问题

0044 给项目成员补的是“无表”占位维护项，用于让教师端先看到项目。
但项目已绑定固定表格时，教师端应直接进入填报，不应再让教师选表。

## 改动

1. 删除进行中/已退回项目中、绑定了表格的成员“无表”占位项；
2. 按 `task_batch.form_ids × archive_member` 补齐缺失的实际表格维护项。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0045_project_bound_member_forms"
down_revision = "0044_item_remark_owner_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            DELETE FROM maintenance_item AS mi
             USING archive AS a, task_batch AS tb
             WHERE mi.archive_id = a.id
               AND tb.id = a.project_id
               AND a.archive_type = 'PROJECT'
               AND a.status IN ('draft', 'rejected')
               AND jsonb_array_length(COALESCE(tb.form_ids, '[]'::jsonb)) > 0
               AND mi.form_id IS NULL
               AND mi.assignment_id IS NULL
               AND mi.status = 'pending'
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO maintenance_item (
                assignment_id,
                form_id,
                form_version_id,
                entry_id,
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
                   raw_form.form_id::bigint,
                   NULL,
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
              JOIN task_batch AS tb ON tb.id = a.project_id
              JOIN archive_member AS am ON am.archive_id = a.id
              CROSS JOIN LATERAL jsonb_array_elements_text(
                    COALESCE(tb.form_ids, '[]'::jsonb)
              ) AS raw_form(form_id)
             WHERE a.archive_type = 'PROJECT'
               AND a.status IN ('draft', 'rejected')
               AND a.college_id IS NOT NULL
               AND a.department_id IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1
                      FROM maintenance_item AS mi
                     WHERE mi.archive_id = a.id
                       AND mi.user_id = am.user_id
                       AND mi.form_id = raw_form.form_id::bigint
                       AND mi.status <> 'cancelled'
                   )
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            """
            DELETE FROM maintenance_item AS mi
             USING archive AS a, task_batch AS tb
             WHERE mi.archive_id = a.id
               AND tb.id = a.project_id
               AND a.archive_type = 'PROJECT'
               AND jsonb_array_length(COALESCE(tb.form_ids, '[]'::jsonb)) > 0
               AND mi.assignment_id IS NULL
               AND mi.form_id IS NOT NULL
               AND mi.source_type = 'DEPARTMENT_CONFIG'
            """
        )
    )
    op.execute(
        sa.text(
            """
            INSERT INTO maintenance_item (
                assignment_id, form_id, form_version_id, entry_id,
                user_id, college_id, department_id, year, term,
                status, source_type, deadline, archive_id, remark
            )
            SELECT NULL, NULL, NULL, NULL,
                   am.user_id, a.college_id, a.department_id, a.year,
                   COALESCE(tb.term, 0), 'pending', 'DEPARTMENT_CONFIG',
                   tb.deadline, a.id, NULL
              FROM archive AS a
              JOIN archive_member AS am ON am.archive_id = a.id
              LEFT JOIN task_batch AS tb ON tb.id = a.project_id
             WHERE a.archive_type = 'PROJECT'
               AND a.status IN ('draft', 'rejected')
               AND a.college_id IS NOT NULL
               AND a.department_id IS NOT NULL
               AND NOT EXISTS (
                    SELECT 1 FROM maintenance_item AS mi
                     WHERE mi.archive_id = a.id
                       AND mi.user_id = am.user_id
                       AND mi.status <> 'cancelled'
                   )
            """
        )
    )
