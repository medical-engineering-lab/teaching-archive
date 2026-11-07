"""补齐项目下发通知类型 `project_dispatched`。

学院下发项目档案时，教研管理员/负责人需要收到站内通知；
`sys_notification.type` 的 CHECK 必须与 `NotificationType` 同步。

Revision ID: 0062_project_dispatch_notice
Revises: 0061_field_hints_and_v2
Create Date: 2026-10-22
"""

from __future__ import annotations

from alembic import op

revision = "0062_project_dispatch_notice"
down_revision = "0061_field_hints_and_v2"
branch_labels = None
depends_on = None

_NEW = (
    "type IN ('item_due','item_overdue','item_rejected','review_pending',"
    "'manual_remind','review_chain_missing','task_assigned','maintenance_assigned',"
    "'maintenance_auto_submitted','project_dispatched')"
)
_OLD = (
    "type IN ('item_due','item_overdue','item_rejected','review_pending',"
    "'manual_remind','review_chain_missing','task_assigned','maintenance_assigned',"
    "'maintenance_auto_submitted')"
)


def upgrade() -> None:
    op.drop_constraint("ck_notification_type", "sys_notification", type_="check")
    op.create_check_constraint("ck_notification_type", "sys_notification", _NEW)


def downgrade() -> None:
    op.drop_constraint("ck_notification_type", "sys_notification", type_="check")
    op.create_check_constraint("ck_notification_type", "sys_notification", _OLD)
