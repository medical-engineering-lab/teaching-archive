"""Review assignment scope level.

Revision ID: 0022_review_scope_level
Revises: 0021_annual_task_preset
Create Date: 2026-10-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0022_review_scope_level"
down_revision = "0021_annual_task_preset"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("review_grant", sa.Column("scope_level", sa.String(length=32), nullable=True))
    op.create_check_constraint(
        "ck_review_grant_scope_level",
        "review_grant",
        "scope_level IS NULL OR scope_level IN ('COLLEGE_ADMIN','ROOM_TEACHER')",
    )
    op.execute(
        """UPDATE review_grant g
        SET scope_level = CASE
            WHEN d.type = 'COLLEGE' THEN 'COLLEGE_ADMIN'
            WHEN d.type = 'ROOM' THEN 'ROOM_TEACHER'
            ELSE NULL
        END
        FROM department d
        WHERE g.org_id = d.id
        """
    )


def downgrade() -> None:
    op.drop_constraint("ck_review_grant_scope_level", "review_grant", type_="check")
    op.drop_column("review_grant", "scope_level")
