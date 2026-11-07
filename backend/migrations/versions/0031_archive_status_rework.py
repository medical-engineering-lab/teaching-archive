"""Phase 31 档案状态收口：新增「已退回」状态，撤掉「待归档」二次确认位

Revision ID: 0031_archive_status_rework
Revises: 0030_college_portal
Create Date: 2026-10-03

背景（见 docs/archive-status-rework.md）：
`submitted` 一个状态同时被当成「审核中」和「待归档」，根源是 8.16 的
「归档确认」二次动作（POST /archives/{id}/archive + archive:archive 权限 +
配置 archive.auto_archive_on_task_approve）。审核链 v2（免审直通）落地后，
「审核通过 = 归档完成」已经成立，中间不该再插一个人工确认位。

本迁移内容：

1. `archive.status` CHECK 约束放开
   `('draft','submitted','archived','void')`
   → `('draft','submitted','rejected','archived','void')`
   —— `rejected` 是**新增可空状态值**（已退回：审核不通过返回维护人）。
   存量数据**无需改写**：旧「退回 → draft」语义由新链路直接写 `rejected`。

本迁移**不碰**：数据行、列定义、审核机制 / 审核授权 / 档案落库 / 档案按卷 /
正式档号 / 既有 `archive_annual_task` 链路 / `archive.auto_archive_on_task_approve`
配置数据（配置读取分支随代码删除而失效，残留在 sys_system_config 无副作用）。
"""

from __future__ import annotations

from alembic import op

revision = "0031_archive_status_rework"
down_revision = "0030_college_portal"
branch_labels = None
depends_on = None

_OLD_CHECKS = ("ck_archive_status",)
_OLD_STATUS = ("'draft'", "'submitted'", "'archived'", "'void'")
_NEW_STATUS = ("'draft'", "'submitted'", "'rejected'", "'archived'", "'void'")


def upgrade() -> None:
    for name in _OLD_CHECKS:
        op.execute(f"ALTER TABLE archive DROP CONSTRAINT IF EXISTS {name}")
    op.execute(
        "ALTER TABLE archive ADD CONSTRAINT ck_archive_status "
        f"CHECK (status IN ({', '.join(_NEW_STATUS)}))"
    )


def downgrade() -> None:
    for name in _OLD_CHECKS:
        op.execute(f"ALTER TABLE archive DROP CONSTRAINT IF EXISTS {name}")
    op.execute(
        "ALTER TABLE archive ADD CONSTRAINT ck_archive_status "
        f"CHECK (status IN ({', '.join(_OLD_STATUS)}))"
    )
