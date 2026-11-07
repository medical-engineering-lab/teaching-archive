"""通知类型约束补齐（2026-09-30）。

- 原 `ck_notification_type` 只允许 5 个值，但代码已在发 `review_chain_missing`
  （审核链缺审核人告警）——写入时违反约束会直接 500，且会连带回滚提交事务。
- 本次补入 `review_chain_missing`，并新增 `task_assigned`（改派通知）。
"""

from __future__ import annotations

from alembic import op

revision = "0018_notification_types"
down_revision = "0017_task_kind"
branch_labels = None
depends_on = None

_NEW = (
    "type IN ('item_due','item_overdue','item_rejected','review_pending',"
    "'manual_remind','review_chain_missing','task_assigned')"
)
_OLD = (
    "type IN ('item_due','item_overdue','item_rejected','review_pending','manual_remind')"
)


def upgrade() -> None:
    op.drop_constraint("ck_notification_type", "sys_notification", type_="check")
    op.create_check_constraint("ck_notification_type", "sys_notification", _NEW)


def downgrade() -> None:
    op.drop_constraint("ck_notification_type", "sys_notification", type_="check")
    op.create_check_constraint("ck_notification_type", "sys_notification", _OLD)