"""Phase 48 主题编号按主题（名称）重排：修复「每张表单独当一个主题」

Revision ID: 0048_theme_by_name
Revises: 0037_member_attachments
Create Date: 2026-10-05

线上现象（2026-10-05 部署后反馈）：表库分组出现

    S1 基本建设 / S2 基本建设 / S3 基本建设 / S4 师资队伍 / S5 师资队伍 / S6 师资队伍

根因：迁移 0033 的回填把 `theme_code` 按**栏目节点**编号（`ROW_NUMBER() OVER
(ORDER BY c.id)`），而库里存在**多个同名的一级栏目节点**（基本建设 ×3、师资队伍 ×3），
于是每张表各拿一个 `S` 编号，看起来"每张表一个主题"。

本迁移按用户口径重排（方案：主题编号按主题生成，不按表生成）：

1. `theme_code` 改为**按一级主题名称**去重分配：`S1` = 基本建设、`S2` = 师资队伍…
   同名主题永远共用一个编号；
2. `theme_seq` 改为**主题内**序号（同一主题下所有表共享 `S{n}`，表按创建顺序排
   `S1-1`、`S1-2`、`S1-3`…），与运行时 `archive_code_service._theme_catalog` 同一口径；
3. 先清空再回填，保证没有残留旧编号；
4. 新增**部分唯一索引** `uq_form_theme_seq (theme_code, theme_seq)`（仅 `theme_code`
   非空行参与）——同一主题内序号唯一，编号键 `(学院, 教研, 表格/主题编号, 学年, 工号)`
   因此唯一；
5. **不改旧 `form_no`、不删旧数据**（无主题归属的表保持 NULL，展示回退 `form_no`）。
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0038_theme_by_name"
down_revision = "0037_member_attachments"
branch_labels = None
depends_on = None

# 先清空再回填：theme_code/theme_seq 只有这一份真源，残留旧值会造成"半新半旧"。
_RESET_SQL = "UPDATE archive_form SET theme_code = NULL, theme_seq = NULL"

# 回填口径（与 archive_code_service._theme_catalog 一致）：
#   1) 表 → form_catalog_topic 的主题节点，沿父链走到最顶层（根）；
#   2) 主题按**名称**去重，名称顺序按同名节点中最小 id；
#   3) 一张表挂多个主题时取编号最小的那个；
#   4) theme_seq = 主题内序号（按 archive_form.id 排，即建表顺序）。
_BACKFILL_SQL = """
WITH RECURSIVE chain AS (
    SELECT t.form_id,
           t.topic_id,
           c.id      AS node_id,
           c.parent_id,
           c.name    AS root_name,
           0         AS depth
    FROM form_catalog_topic t
    JOIN archive_category c ON c.id = t.topic_id
    WHERE c.deleted_at IS NULL
    UNION ALL
    SELECT ch.form_id, ch.topic_id, p.id, p.parent_id, p.name, ch.depth + 1
    FROM chain ch
    JOIN archive_category p ON p.id = ch.parent_id AND p.deleted_at IS NULL
    WHERE ch.depth < 10
),
root AS (
    SELECT DISTINCT ON (form_id, topic_id) form_id, topic_id, root_name
    FROM chain
    WHERE parent_id IS NULL
    ORDER BY form_id, topic_id
),
name_order AS (
    SELECT r.root_name, MIN(c.id) AS first_cat_id
    FROM root r
    JOIN archive_category c ON c.name = r.root_name AND c.deleted_at IS NULL
    GROUP BY r.root_name
),
coded AS (
    SELECT root_name, 'S' || ROW_NUMBER() OVER (ORDER BY first_cat_id) AS theme_code
    FROM name_order
),
picked AS (
    SELECT DISTINCT ON (r.form_id) r.form_id, cd.theme_code
    FROM root r
    JOIN coded cd ON cd.root_name = r.root_name
    ORDER BY r.form_id, cd.theme_code
),
seq AS (
    SELECT p.form_id, p.theme_code,
           ROW_NUMBER() OVER (PARTITION BY p.theme_code ORDER BY f.id) AS seq
    FROM picked p
    JOIN archive_form f ON f.id = p.form_id
)
UPDATE archive_form f
SET theme_code = s.theme_code,
    theme_seq  = s.seq
FROM seq s
WHERE f.id = s.form_id
"""


def upgrade() -> None:
    op.execute(_RESET_SQL)
    op.execute(_BACKFILL_SQL)
    op.create_index(
        "uq_form_theme_seq",
        "archive_form",
        ["theme_code", "theme_seq"],
        unique=True,
        postgresql_where=sa.text("theme_code IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_form_theme_seq", table_name="archive_form")
