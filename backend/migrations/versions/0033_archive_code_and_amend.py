"""Phase 37 档案编号 + 归档修改申请

Revision ID: 0033_archive_code_and_amend
Revises: 0032_archive_system_rework
Create Date: 2026-10-04

方案见 docs/phase37-archive-code-and-status.md 第 1 / 3 / 5 章。

本迁移内容：

1. `archive_form` 新增 `theme_code` / `theme_seq`
   - 表格编号按主题重新设计：主题 `S1`、`S2`…，表格 `S1-1`、`S1-2`…
   - 回填：`form_catalog_topic` → `archive_category(level=1)` 取主题（按 id 排序编号 S{n}），
     同主题内按 `form_no` 排序取序号；一张表多主题时取序号最小的主题
   - 无主题归属的表保持 NULL（展示时回退 `form_no`，不伪造编号）
   - `form_no` 原值不动（业务主键，uq_form_no），**旧编号不回溯修改**
2. `archive.review_kind` CHECK 放开，新增 `ARCHIVE_AMEND`
   —— 教研室管理员对已归档档案发起「修改申请」，走既有 review_grant 审核链
3. `review_record.action` CHECK 放开，新增 `amend_request` / `amend_approve` / `amend_reject`
4. `review_record.version_no` 新增列
   —— 记录修改申请审核通过时生成的新版本号（原版本不被覆盖）

不新增业务表、不删旧表旧数据、不动 `archive_type` 体系与 `review_grant` 机制。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0033_archive_code_and_amend"
down_revision = "0032_archive_system_rework"
branch_labels = None
depends_on = None


def _add_form_theme_columns() -> None:
    op.add_column(
        "archive_form", sa.Column("theme_code", sa.String(length=8), nullable=True)
    )
    op.add_column("archive_form", sa.Column("theme_seq", sa.Integer(), nullable=True))


# 回填主题编号：主题序号按 archive_category id 排序生成 S{n}；
# 同一张表属多个主题时取序号最小的那个，保证编号稳定唯一。
_BACKFILL_THEME_SQL = """
WITH topic AS (
    SELECT t.form_id,
           c.id AS cat_id,
           ROW_NUMBER() OVER (ORDER BY c.id) AS theme_idx
    FROM form_catalog_topic t
    JOIN archive_category c ON c.id = t.topic_id AND c.level = 1
),
picked AS (
    SELECT DISTINCT ON (form_id) form_id, cat_id, theme_idx
    FROM topic
    ORDER BY form_id, theme_idx
),
seq AS (
    SELECT f.id AS form_id,
           p.theme_idx,
           ROW_NUMBER() OVER (PARTITION BY p.cat_id ORDER BY f.form_no) AS seq
    FROM archive_form f
    JOIN picked p ON p.form_id = f.id
)
UPDATE archive_form f
SET theme_code = 'S' || s.theme_idx,
    theme_seq = s.seq
FROM seq s
WHERE f.id = s.form_id
"""


def _widen_review_kind() -> None:
    op.execute("ALTER TABLE archive DROP CONSTRAINT IF EXISTS ck_archive_review_kind")
    op.execute(
        "ALTER TABLE archive ADD CONSTRAINT ck_archive_review_kind "
        "CHECK (review_kind IS NULL OR review_kind IN "
        "('ARCHIVE_SUBMIT','ARCHIVE_EDIT','ARCHIVE_DELETE','ARCHIVE_AMEND'))"
    )


def _widen_review_record_action() -> None:
    op.execute("ALTER TABLE review_record DROP CONSTRAINT IF EXISTS ck_review_record_action")
    op.execute(
        "ALTER TABLE review_record ADD CONSTRAINT ck_review_record_action "
        "CHECK (action IN "
        "('approve','reject','reopen','owner_transfer',"
        "'amend_request','amend_approve','amend_reject'))"
    )
    op.add_column("review_record", sa.Column("version_no", sa.Integer(), nullable=True))


def upgrade() -> None:
    _add_form_theme_columns()
    op.execute(_BACKFILL_THEME_SQL)
    _widen_review_kind()
    _widen_review_record_action()


def downgrade() -> None:
    op.drop_column("review_record", "version_no")
    op.execute("ALTER TABLE review_record DROP CONSTRAINT IF EXISTS ck_review_record_action")
    op.execute(
        "ALTER TABLE review_record ADD CONSTRAINT ck_review_record_action "
        "CHECK (action IN ('approve','reject','reopen','owner_transfer'))"
    )
    op.execute("ALTER TABLE archive DROP CONSTRAINT IF EXISTS ck_archive_review_kind")
    op.execute(
        "ALTER TABLE archive ADD CONSTRAINT ck_archive_review_kind "
        "CHECK (review_kind IS NULL OR review_kind IN "
        "('ARCHIVE_SUBMIT','ARCHIVE_EDIT','ARCHIVE_DELETE'))"
    )
    op.drop_column("archive_form", "theme_seq")
    op.drop_column("archive_form", "theme_code")
