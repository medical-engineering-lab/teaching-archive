"""Phase 57：从存量维护项回填项目表格并统一成员实例项。

Revision ID: 0047_project_form_backfill
Revises: 0046_project_form_reconcile
Create Date: 2026-10-05

旧版教研室发布项目时可能已经生成了表格维护项，但 `task_batch.form_ids`
仍为空，导致后续成员继续走“无表选表”。本迁移先从存量维护项回填
`task_batch.form_ids`，再按项目表格给所有成员补齐实际表格维护项。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0047_project_form_backfill"
down_revision = "0046_project_form_reconcile"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 用项目档案下现有的非空表格维护项回填 task_batch.form_ids。
    op.execute(
        sa.text(
            """
            UPDATE task_batch AS tb
               SET form_ids = src.form_ids
              FROM (
                    SELECT a.project_id,
                           jsonb_agg(DISTINCT mi.form_id ORDER BY mi.form_id) AS form_ids
                      FROM archive AS a
                      JOIN maintenance_item AS mi ON mi.archive_id = a.id
                     WHERE a.archive_type = 'PROJECT'
                       AND a.project_id IS NOT NULL
                       AND mi.form_id IS NOT NULL
                       AND mi.status <> 'cancelled'
                     GROUP BY a.project_id
                   ) AS src
             WHERE tb.id = src.project_id
               AND jsonb_array_length(COALESCE(tb.form_ids, '[]'::jsonb)) = 0
            """
        )
    )
    # 删除绑表项目中的无表占位项，保证教师端直接进入固定表格。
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
                assignment_id, form_id, form_version_id, entry_id,
                user_id, college_id, department_id, year, term,
                status, source_type, deadline, archive_id, remark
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
    pass
