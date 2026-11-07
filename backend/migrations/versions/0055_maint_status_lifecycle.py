"""Phase 73：维护档案状态口径——建档即「未归档」，到期自动归档才置 archived。

方案见 `docs/phase73-maintenance-material-list.md` §5。

改动：
1. **存量回填**（只碰维护档案）：
   `archive.status='archived'` 且该档案下材料的**最晚截止时间仍未到**
   （`max(maintenance_item.deadline) >= CURRENT_DATE`，或全部未设截止）的档案
   → 置回 `draft`（未归档）、`archived_at = NULL`；
   截止时间已过的存量档案保持 `archived`（等价于「已被到期自动归档」）。
2. 不改表结构；`draft` 在 `archive.status` 既有 CHECK 内（项目档案早已使用）。

应用侧建档写入点同步改为 `draft`（`get_or_create_archive_series`），
只有 `maintenance_chain_service.auto_submit_due` 到期置 `archived`。

Revision ID: 0055_maint_status_lifecycle
Revises: 0054_maintenance_material_model
Create Date: 2026-10-06
"""

from __future__ import annotations

from alembic import op

revision = "0055_maint_status_lifecycle"
down_revision = "0054_maintenance_material_model"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE archive
        SET status = 'draft',
            archived_at = NULL
        WHERE archive_type = 'MAINTENANCE'
          AND status = 'archived'
          AND id IN (
              SELECT archive_id
              FROM maintenance_item
              WHERE archive_id IS NOT NULL
              GROUP BY archive_id
              HAVING max(deadline) IS NULL OR max(deadline) >= CURRENT_DATE
          )
        """
    )


def downgrade() -> None:
    # 降级恢复 Phase 72 口径：维护档案一律 archived（登记态）。
    # archived_at 不可恢复（回填时已置 NULL），归档时间从此不可考——可接受的降级损耗。
    op.execute(
        "UPDATE archive SET status = 'archived' WHERE archive_type = 'MAINTENANCE'"
    )
