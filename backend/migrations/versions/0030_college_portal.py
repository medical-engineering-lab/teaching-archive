"""Phase 27 学院端改造：维护项来源可审计 + 项目/教研室状态口径对齐方案第十四章

Revision ID: 0030_college_portal
Revises: 0029_merge_form_and_maintenance
Create Date: 2026-10-03

内容（对应《学院管理员端完整改造方案》第十三 / 十四章）：

1. `maintenance_assignment.source_type` / `maintenance_item.source_type`
   —— 新增，值域 `DEPARTMENT_CONFIG` / `COLLEGE_DIRECT` / `SYSTEM_FALLBACK`。
   `COLLEGE_DIRECT`（学院直发个人）是方案第五章保留的**例外链路**：
   学院不进教师列表逐个配置，只在例外时直发，且必须留直发原因、通知所属教研室。
   来源写进表里是为了**可审计 + 统计下钻**（学院 → 教研室 → 教师）。

2. `maintenance_assignment.department_task_id` 放宽为可空
   —— 学院直发个人**不产生 department_task**（不占用教研室承接任务），
   故不能再强制挂教研室任务；既有「教研室配置」链路继续写满该列。

3. `task_batch.status` / `department_task.status` 状态口径对齐方案第十四章：
   - task_batch:   旧 draft/pending/published/closed/cancelled
                  → 新 draft/published/in_progress/partial/completed/cancelled
   - department_task: 旧 pending/accepted/completed/closed/cancelled
                     → 新 pending/accepted/in_progress/completed/cancelled
   旧值数据迁移：`pending` → `published`（批量已下发即视为已发布）、
   `closed` → `completed`（任务结束）；
   `accepted` → `accepted`（新值域含 accepted，保持不变）。

本迁移不碰：审核机制 / 审核授权 / 档案落库 / 档案按卷 / 正式档号 / 既有 `archive_annual_task` 链路。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0030_college_portal"
down_revision = "0029_merge_form_and_maintenance"
branch_labels = None
depends_on = None

# 方案第十四章
_BATCH_STATUSES = "'draft','published','in_progress','partial','completed','cancelled'"
_DEPT_TASK_STATUSES = "'pending','accepted','in_progress','completed','cancelled'"
_SOURCES = "'DEPARTMENT_CONFIG','COLLEGE_DIRECT','SYSTEM_FALLBACK'"


def upgrade() -> None:
    # ---------------------------------------------------------- 状态口径对齐
    op.execute("UPDATE task_batch SET status = 'published' WHERE status = 'pending'")
    op.execute("UPDATE task_batch SET status = 'completed' WHERE status = 'closed'")
    op.drop_constraint("ck_task_batch_status", "task_batch", type_="check")
    op.create_check_constraint(
        "ck_task_batch_status", "task_batch", f"status IN ({_BATCH_STATUSES})"
    )

    op.execute("UPDATE department_task SET status = 'completed' WHERE status = 'closed'")
    op.drop_constraint("ck_department_task_status", "department_task", type_="check")
    op.create_check_constraint(
        "ck_department_task_status",
        "department_task",
        f"status IN ({_DEPT_TASK_STATUSES})",
    )

    # ------------------------------------------------ 维护配置来源 + 放宽挂接
    op.add_column(
        "maintenance_assignment",
        sa.Column(
            "source_type",
            sa.String(length=20),
            nullable=False,
            server_default="DEPARTMENT_CONFIG",
        ),
    )
    op.create_check_constraint(
        "ck_maintenance_assignment_source",
        "maintenance_assignment",
        f"source_type IN ({_SOURCES})",
    )
    op.alter_column(
        "maintenance_assignment",
        "department_task_id",
        existing_type=sa.BIGINT(),
        nullable=True,
    )
    # 直发原因落库，保证「可审计」（方案第五章：必须留直发原因）
    op.add_column("maintenance_assignment", sa.Column("source_reason", sa.Text(), nullable=True))

    # ------------------------------------------------------------ 维护项来源
    op.add_column(
        "maintenance_item",
        sa.Column(
            "source_type",
            sa.String(length=20),
            nullable=False,
            server_default="DEPARTMENT_CONFIG",
        ),
    )
    op.create_check_constraint(
        "ck_maintenance_item_source", "maintenance_item", f"source_type IN ({_SOURCES})"
    )


def downgrade() -> None:
    op.drop_constraint("ck_maintenance_item_source", "maintenance_item", type_="check")
    op.drop_column("maintenance_item", "source_type")

    op.alter_column(
        "maintenance_assignment",
        "department_task_id",
        existing_type=sa.BIGINT(),
        nullable=False,
    )
    op.drop_constraint("ck_maintenance_assignment_source", "maintenance_assignment", type_="check")
    op.drop_column("maintenance_assignment", "source_type")
    op.drop_column("maintenance_assignment", "source_reason")

    op.drop_constraint("ck_department_task_status", "department_task", type_="check")
    op.create_check_constraint(
        "ck_department_task_status",
        "department_task",
        "status IN ('pending','accepted','completed','closed','cancelled')",
    )

    op.drop_constraint("ck_task_batch_status", "task_batch", type_="check")
    op.create_check_constraint(
        "ck_task_batch_status",
        "task_batch",
        "status IN ('draft','pending','published','closed','cancelled')",
    )
