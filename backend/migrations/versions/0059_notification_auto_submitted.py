"""通知类型约束补齐：`maintenance_auto_submitted`（2026-10-16）。

背景
----
`NotificationType.MAINTENANCE_AUTO_SUBMITTED` 是 **Phase 72** 加的（到期自动提交时通知本人），
但 `ck_notification_type` 的**字面量**（`app/models/notification.py`）**与 DB 约束**都没跟着加 ——
于是这条通知**从来发不出去**：

    sqlalchemy.exc.IntegrityError: ... violates check constraint "ck_notification_type"

**线上实测（2026-10-16）**：跑 `maintenance_chain_service.auto_archive_due()` 时，
第一步插通知就抛 `CheckViolationError` → 整个事务回滚 ⇒ **「到期自动归档」一旦命中就必然失败**
（Celery 每日 00:30 的任务同理，只是它只在有到期件时才命中，故一直没被发现）。

影响面：**只有这一处**发该类型（`auto_archive_due`）；其余 8 个类型本就在约束里。

修法
----
与 `0018_notification_types` 同款：drop + create check constraint。
`down_revision = 0058_material_amend_round`。

Revision ID: 0059_notification_auto_submitted
Revises: 0058_material_amend_round
Create Date: 2026-10-16
"""

from __future__ import annotations

from alembic import op

revision = "0059_notification_auto_submitted"
down_revision = "0058_material_amend_round"
branch_labels = None
depends_on = None

_NEW = (
    "type IN ('item_due','item_overdue','item_rejected','review_pending',"
    "'manual_remind','review_chain_missing','task_assigned','maintenance_assigned',"
    "'maintenance_auto_submitted')"
)
_OLD = (
    "type IN ('item_due','item_overdue','item_rejected','review_pending',"
    "'manual_remind','review_chain_missing','task_assigned','maintenance_assigned')"
)


def upgrade() -> None:
    op.drop_constraint("ck_notification_type", "sys_notification", type_="check")
    op.create_check_constraint("ck_notification_type", "sys_notification", _NEW)


def downgrade() -> None:
    op.drop_constraint("ck_notification_type", "sys_notification", type_="check")
    op.create_check_constraint("ck_notification_type", "sys_notification", _OLD)
