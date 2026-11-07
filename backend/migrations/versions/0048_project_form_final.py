"""Phase 57：项目绑表成员维护项最终对账。

Revision ID: 0048_project_form_final
Revises: 0047_project_form_backfill
Create Date: 2026-10-05
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0048_project_form_final"
down_revision = "0047_project_form_backfill"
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
