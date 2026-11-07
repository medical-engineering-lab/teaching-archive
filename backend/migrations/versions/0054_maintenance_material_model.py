"""Phase 72：维护档案「材料化」—— `maintenance_item` / `archive_revision` 新增材料字段。

方案见 `docs/phase72-maintenance-material-model.md` §5。

改动：
1. `maintenance_item`：`title`（材料名，老师可填）/ `entry_no`（`{工号}-{yyyyMMdd-HHmm}`，提交时生成）；
2. `archive_revision`：`title` / `entry_no`（提交时的材料名/编号快照）
   + `ck_archive_revision_change_type` 增加 `'submit'`（提交才生成归档 PDF，可多次）；
3. **存量回填**（幂等，只碰空值行）：
   - `maintenance_item.title` = 对应表单名（无表则「维护材料」）；
   - `maintenance_item.entry_no` = `{工号}-{COALESCE(submitted_at, created_at) 的业务时区本地时间}`；
   - `archive_revision.title/entry_no` = 取自所属材料。
4. 不加唯一约束（同一档案允许 N 份材料，编号唯一性靠时间戳 + id）。

术语：`maintenance_item` 语义从「年度记录」改为「**一份材料**」；
`year`/`term` 保留字段但退出业务（不分组、不筛选、不参与幂等）。

Revision ID: 0054_maintenance_material_model
Revises: 0053_project_field_config
Create Date: 2026-10-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0054_maintenance_material_model"
down_revision = "0053_project_field_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1) maintenance_item：材料名 + 编号
    op.add_column("maintenance_item", sa.Column("title", sa.String(200), nullable=True))
    op.add_column("maintenance_item", sa.Column("entry_no", sa.String(64), nullable=True))

    # 2) archive_revision：提交快照字段 + change_type 增加 'submit'
    op.add_column("archive_revision", sa.Column("title", sa.String(200), nullable=True))
    op.add_column("archive_revision", sa.Column("entry_no", sa.String(64), nullable=True))
    op.drop_constraint("ck_archive_revision_change_type", "archive_revision", type_="check")
    op.create_check_constraint(
        "ck_archive_revision_change_type",
        "archive_revision",
        "change_type IN ('save','submit','restore','attachment')",
    )

    _backfill_material_fields()


def downgrade() -> None:
    # 回填产生的 title/entry_no 是派生数据，降级直接丢弃（原列本就不存在）。
    op.drop_constraint("ck_archive_revision_change_type", "archive_revision", type_="check")
    op.create_check_constraint(
        "ck_archive_revision_change_type",
        "archive_revision",
        "change_type IN ('save','restore','attachment')",
    )
    op.drop_column("archive_revision", "entry_no")
    op.drop_column("archive_revision", "title")
    op.drop_column("maintenance_item", "entry_no")
    op.drop_column("maintenance_item", "title")


# --------------------------------------------------------------------- 存量回填


def _backfill_material_fields() -> None:
    """回填存量材料名 / 编号（**只碰空值行**，幂等）。

    - `entry_no` 的时间取 `COALESCE(submitted_at, created_at)`，按业务时区
      （Asia/Shanghai）取本地时间 —— 与服务层 `build_entry_no()` 同口径；
    - 工号取 `sys_user.employee_no`（NOT NULL，理论上不会 MISS）；
    - 离线渲染（`--sql`）下 `op.get_bind()` 不可用 → 跳过，不影响 DDL 正确性。
    """
    if op.get_context().as_sql:
        return

    bind = op.get_bind()

    # 1) 材料名：对应表单名；仅附件材料（form_id IS NULL）用「维护材料」
    #
    # 2026-10-06 修复：原写法 `FROM sys_user u LEFT JOIN archive_form f
    # ON f.id = m.form_id` 在 PostgreSQL 上直接报
    # `invalid reference to FROM-clause entry for table "m"` ——
    # UPDATE 的目标表**不能**出现在 FROM 的 JOIN ON 里（只能出现在 WHERE）。
    # 改为标量子查询，语义等价且与 `sys_user` 无关。
    bind.execute(
        sa.text(
            """
            UPDATE maintenance_item m
            SET title = COALESCE(
                (SELECT f.name FROM archive_form f WHERE f.id = m.form_id),
                '维护材料'
            )
            WHERE m.title IS NULL
            """
        )
    )

    # 2) 编号：{工号}-{yyyyMMdd-HHmm}（业务时区本地时间）
    bind.execute(
        sa.text(
            """
            UPDATE maintenance_item m
            SET entry_no = u.employee_no || '-' ||
                to_char(
                    COALESCE(m.submitted_at, m.created_at) AT TIME ZONE 'Asia/Shanghai',
                    'YYYYMMDD-HH24MI'
                )
            FROM sys_user u
            WHERE u.id = m.user_id
              AND m.entry_no IS NULL
            """
        )
    )

    # 3) 版本快照：取自所属材料
    bind.execute(
        sa.text(
            """
            UPDATE archive_revision r
            SET title = m.title,
                entry_no = m.entry_no
            FROM maintenance_item m
            WHERE r.maintenance_item_id = m.id
              AND (r.title IS NULL OR r.entry_no IS NULL)
            """
        )
    )
