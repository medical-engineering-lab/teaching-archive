"""Phase 69：项目档案「字段级配置」真源 —— `archive` 新增 `config_json` / `config_status`。

方案见 `docs/phase69-project-dispatch-field-config.md`。

**为什么落在 `archive` 而不是方案 §4.3 写的 `task_batch`**：
`_project_admin_batch()` 明确注释「手工上传的项目档案可能没有」task_batch
（`archive.py` 的 `ck_archive_project_required` 也允许 `project_id IS NULL`），
而 `archive` 行对项目档案**恒存在**。落 batch 会让这类项目拿不到字段来源、
`capabilities` 全开，等于退回「拼锁」现状。

改动：
1. `archive.config_json`（JSONB，可空，默认 `'{}'::jsonb`）——
   `{"values": {字段: 值}, "sources": {字段: {source, by, at}}}`；
2. `archive.config_status`（varchar(20)，可空，默认 `'pending_config'`）
   + 约束 `ck_archive_config_status`（`pending_config` / `configuring` / `configured`）；
3. **存量回填**：只回填 `archive_type='PROJECT'` 且 `config_json` 为空（或空对象）的行，
   按「实际有值」的字段写 `values`，来源按立项人角色判定：
   - 学院 / 超管立项（`task_batch.created_by` 角色 ∈ {`COLLEGE_ADMIN`,`SUPER_ADMIN`}）→ `COLLEGE`（锁）；
   - 其余有值 → `DEPARTMENT`（不锁，教研室可继续改）；
   - 无法判断来源 → **不写该字段的 `sources`**（= 可改，待管理员确认）。
   存量行 `config_status` 统一置 `configuring`（**不**直接置 `configured` ——
   老项目多半是系统兜底 deadline，误判「已配置」会让配置页看着没事但其实没配完）。

Revision ID: 0053_project_field_config
Revises: 0052_maintenance_unlock_attach
Create Date: 2026-10-06
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op

revision = "0053_project_field_config"
down_revision = "0052_maintenance_unlock_attach"
branch_labels = None
depends_on = None

_CONFIG_STATUSES = "'pending_config','configuring','configured'"
# 学院 / 超管角色码：仅用于存量回填判断「学院预设」，与
# `maintenance_chain_service._batch_created_by_college` 同口径。
# 业务判断已全部改为逐字段 `config_sources`，不再用「创建人角色推整个项目」。
_COLLEGE_ROLES = ("COLLEGE_ADMIN", "SUPER_ADMIN")
# 有锁定语义、需要记来源的 6 个字段
# （form_items / member_ids 是教研室专属、永不锁，不记来源）
_TRACKED_FIELDS = (
    "archive_mode",
    "category_id",
    "form_ids",
    "deadline",
    "owner_user_id",
    "remark",
)


def upgrade() -> None:
    op.add_column(
        "archive",
        sa.Column(
            "config_json",
            sa.dialects.postgresql.JSONB(),
            nullable=True,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )
    op.add_column(
        "archive",
        sa.Column("config_status", sa.String(20), nullable=True, server_default="pending_config"),
    )
    op.create_check_constraint(
        "ck_archive_config_status",
        "archive",
        f"config_status IS NULL OR config_status IN ({_CONFIG_STATUSES})",
    )
    _backfill_project_config()


def downgrade() -> None:
    op.drop_constraint("ck_archive_config_status", "archive", type_="check")
    op.drop_column("archive", "config_status")
    op.drop_column("archive", "config_json")


# --------------------------------------------------------------------- 存量回填


def _backfill_project_config() -> None:
    """回填存量项目档案的字段来源（**只读推断，不改业务真源**）。

    - 一行都不删、不软删；`task_batch.form_ids` / `maintenance_item` 全部原样保留；
    - 只写**当前实际有值**的字段；没值的字段不写 key（= 未配置、可改）；
    - 说明（`remark`）不回填 —— 存量「学院写的」还是「教研室写的」无从判断，
      按方案 §8「无法判断来源 → 不锁」处理；
    - 离线渲染（`--sql`）下 `op.get_bind()` 不可用 → 跳过，不影响 DDL 正确性。
    """
    if op.get_context().as_sql:
        return

    bind = op.get_bind()
    rows = bind.execute(
        sa.text(
            """
            SELECT a.id, a.archive_mode, a.category_id, b.form_ids, b.deadline, b.created_by
            FROM archive a
            LEFT JOIN task_batch b ON b.id = a.project_id
            WHERE a.archive_type = 'PROJECT'
              AND a.deleted_at IS NULL
              AND (a.config_json IS NULL OR a.config_json = CAST('{}' AS jsonb))
            """
        )
    ).all()
    if not rows:
        return

    creator_ids = sorted({int(r[5]) for r in rows if r[5]})
    college_creators: set[int] = set()
    if creator_ids:
        college_creators = {
            int(uid)
            for (uid,) in bind.execute(
                sa.text(
                    """
                    SELECT DISTINCT ur.user_id
                    FROM sys_user_role ur
                    JOIN sys_role r ON r.id = ur.role_id
                    WHERE ur.user_id = ANY(:uids) AND r.code = ANY(:codes)
                    """
                ),
                {"uids": creator_ids, "codes": list(_COLLEGE_ROLES)},
            ).all()
        }

    owners = {
        int(archive_id): int(user_id)
        for archive_id, user_id in bind.execute(
            sa.text(
                """
                SELECT m.archive_id, m.user_id
                FROM archive_member m
                JOIN archive a ON a.id = m.archive_id
                WHERE a.archive_type = 'PROJECT'
                  AND a.deleted_at IS NULL
                  AND m.role = 'OWNER'
                """
            )
        ).all()
    }

    for archive_id, archive_mode, category_id, form_ids, deadline, created_by in rows:
        values: dict[str, object] = {}
        if archive_mode:
            values["archive_mode"] = str(archive_mode)
        if category_id:
            values["category_id"] = int(category_id)
        if form_ids:
            values["form_ids"] = [int(f) for f in form_ids]
        if deadline is not None:
            values["deadline"] = str(deadline)
        owner = owners.get(int(archive_id))
        if owner:
            values["owner_user_id"] = owner
        if not values:
            continue

        source = "COLLEGE" if (created_by and int(created_by) in college_creators) else "DEPARTMENT"
        sources = {
            field: {"source": source, "by": int(created_by or 0), "at": None}
            for field in _TRACKED_FIELDS
            if field in values
        }
        bind.execute(
            sa.text(
                """
                UPDATE archive
                SET config_json = CAST(:payload AS jsonb),
                    config_status = 'configuring'
                WHERE id = :archive_id
                """
            ),
            {"payload": json.dumps({"values": values, "sources": sources}), "archive_id": int(archive_id)},
        )
