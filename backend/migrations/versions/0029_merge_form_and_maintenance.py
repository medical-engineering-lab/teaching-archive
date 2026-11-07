"""merge form instance cascade and maintenance chain

Revision ID: 0029_merge_form_and_maintenance
Revises: 0028_form_instance_cascade, 0028_maintenance_chain
"""

from __future__ import annotations

from collections.abc import Sequence

revision = "0029_merge_form_and_maintenance"
down_revision: Sequence[str] = ("0028_form_instance_cascade", "0028_maintenance_chain")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass