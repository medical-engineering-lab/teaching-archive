"""Phase 68：维护档案去掉「锁定」+ 非表格文件统一走年度附件。

方案见 `docs/phase68-maintenance-unlock-and-entry-attachments.md`。

改动（顺序不可调换 —— 先归一再改约束，否则 CHECK 会拦住归一）：
1. `archive_form_attachment.instance_id` 放宽为可空（「仅附件型」年度没有表格实例）；
2. `archive_form_attachment` 加可空 `maintenance_item_id` + FK + 索引；
3. **回填**存量维护档案附件：按 `maintenance_item.form_instance_id` JOIN 定位年度记录
   （JOIN 条件天然只命中维护档案实例，项目 / 任务实例走 `task_item_id` 路径 → 一行不动）；
4. 加约束 `ck_form_attachment_owner`（`instance_id` 与 `maintenance_item_id` 二者必居其一）；
5. 存量 `locked` 归一：有内容（存在 `archive_revision` 或存在未软删附件）→ `finalized`；
   其余（空年度）→ `draft`；
6. 重建 `ck_maintenance_item_status`：并集**去掉 `'locked'`**（必须在第 5 步之后）；
7. `archive_revision.attachment_manifest_json` 不动（附件 id 不变，manifest 天然有效）；
8. `maintenance_item.late_allowed` **保留列**，只删业务引用（见方案 §6 第 5 条）。

Revision ID: 0052_maintenance_unlock_attach
Revises: 0051_maintenance_archive_rework
Create Date: 2026-10-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0052_maintenance_unlock_attach"
down_revision = "0051_maintenance_archive_rework"
branch_labels = None
depends_on = None

# 新并集：维护档案年度记录（去 locked） + 项目档案协作人（沿用旧值）
_ITEM_STATUSES = (
    "'pending','ready','submitted','reviewing','rejected','completed','archived','cancelled',"
    "'draft','finalized'"
)
# 旧并集（回滚用；0051 建立）
_ITEM_STATUSES_OLD = (
    "'pending','ready','submitted','reviewing','rejected','completed','archived','cancelled',"
    "'draft','finalized','locked'"
)


def upgrade() -> None:
    _relax_attachment_owner()
    _backfill_entry_attachments()
    _normalize_locked_items()
    _shrink_item_status()


def downgrade() -> None:
    _restore_item_status()
    _revert_locked_items()
    _restore_attachment_owner()


# --------------------------------------------------------------------------- 1~4


def _relax_attachment_owner() -> None:
    # 1. 先松约束，才能插「无实例」行
    op.alter_column(
        "archive_form_attachment",
        "instance_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )
    # 2. 加列 + FK + 索引
    op.add_column(
        "archive_form_attachment",
        sa.Column("maintenance_item_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_form_attachment_maintenance_item",
        "archive_form_attachment",
        "maintenance_item",
        ["maintenance_item_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_form_attachment_entry",
        "archive_form_attachment",
        ["maintenance_item_id", "deleted_at"],
    )


# --------------------------------------------------------------------------- 3


def _backfill_entry_attachments() -> None:
    # 3. 回填：只命中维护档案实例（项目 / 任务实例走 archive_form_instance.task_item_id，不匹配）
    op.execute(
        sa.text(
            """
            UPDATE archive_form_attachment a
               SET maintenance_item_id = m.id
              FROM archive_form_instance i
              JOIN maintenance_item m ON m.form_instance_id = i.id
             WHERE a.instance_id = i.id
               AND a.maintenance_item_id IS NULL
            """
        )
    )
    # 4. 二者必居其一（回填后仍全为非空 instance_id，CHECK 必定通过）
    op.create_check_constraint(
        "ck_form_attachment_owner",
        "archive_form_attachment",
        "instance_id IS NOT NULL OR maintenance_item_id IS NOT NULL",
    )


# --------------------------------------------------------------------------- 5


def _normalize_locked_items() -> None:
    # 有内容 → finalized
    op.execute(
        sa.text(
            """
            UPDATE maintenance_item mi
               SET status = 'finalized'
             WHERE mi.status = 'locked'
               AND (
                    EXISTS (
                        SELECT 1 FROM archive_revision r
                         WHERE r.maintenance_item_id = mi.id
                    )
                    OR EXISTS (
                        SELECT 1 FROM archive_form_attachment a
                         WHERE a.maintenance_item_id = mi.id
                           AND a.deleted_at IS NULL
                    )
               )
            """
        )
    )
    # 空年度 → draft
    op.execute(sa.text("UPDATE maintenance_item SET status = 'draft' WHERE status = 'locked'"))


# --------------------------------------------------------------------------- 6


def _shrink_item_status() -> None:
    # 6. 重建状态 CHECK：并集去 locked（必须在归一之后）
    op.drop_constraint("ck_maintenance_item_status", "maintenance_item", type_="check")
    op.create_check_constraint(
        "ck_maintenance_item_status", "maintenance_item", f"status IN ({_ITEM_STATUSES})"
    )


# --------------------------------------------------------------------------- down


def _restore_item_status() -> None:
    op.drop_constraint("ck_maintenance_item_status", "maintenance_item", type_="check")
    op.create_check_constraint(
        "ck_maintenance_item_status",
        "maintenance_item",
        f"status IN ({_ITEM_STATUSES_OLD})",
    )


def _revert_locked_items() -> None:
    # 归一不可逆（finalized 无法区分是「原本就 finalized」还是「由 locked 归一」），
    # 且旧并集本就接受 draft/finalized，故无需回写状态值。
    return


def _restore_attachment_owner() -> None:
    # 若已存在「无实例」附件行，直接回 NOT NULL 会失败 —— 明确报错，不静默。
    # （offline 渲染无实际数据，跳过该守卫，否则 get_bind() 在 --sql 下会崩。）
    if not op.get_context().as_sql:
        orphan = (
            op.get_bind()
            .execute(
                sa.text("SELECT count(*) FROM archive_form_attachment WHERE instance_id IS NULL")
            )
            .scalar_one()
        )
        if orphan:
            raise RuntimeError(
                "downgrade 中止：archive_form_attachment 存在 "
                f"{orphan} 行 instance_id IS NULL 的「仅附件型」年度附件，"
                "无法回退 instance_id NOT NULL；请先删除这些附件行再回滚。"
            )
    op.drop_constraint(
        "ck_form_attachment_owner", "archive_form_attachment", type_="check"
    )
    op.drop_index("ix_form_attachment_entry", table_name="archive_form_attachment")
    op.drop_constraint(
        "fk_form_attachment_maintenance_item",
        "archive_form_attachment",
        type_="foreignkey",
    )
    op.drop_column("archive_form_attachment", "maintenance_item_id")
    op.alter_column(
        "archive_form_attachment",
        "instance_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
