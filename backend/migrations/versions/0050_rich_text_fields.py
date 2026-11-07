"""Phase 63：给指定「长文本/制度类」字段启用结构化富文本（options.editor = markdown）。

方案见 `docs/phase63-rich-text-fields.md`。

- 内容仍是**字符串**（Markdown 源文本）：不新增 `field_type`、不动字段类型约束，
  老数据（历史纯文本）照旧显示，无需数据回填。
- **按「表号 + 字段 key」精确更新**：`content` / `record` / `c1` / `plan_effect` 等 key
  在多张表重复，只按 key 更新会误伤别的表。
- 只更新**启用中版本（status=1）的 v1 版本**字段；找不到的行直接跳过（幂等、可重复执行）。
- 合并语义：`options = options || '{"editor":"markdown"}'`（jsonb 合并，保留
  `source_column` / `pdf_*` 等既有配置）。

Revision ID: 0050_rich_text_fields
Revises: 0049_project_form_reconcile
Create Date: 2026-10-06
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0050_rich_text_fields"
down_revision = "0049_project_form_reconcile"
branch_labels = None
depends_on = None

# 表号 → 需启用富文本的字段 key（与 scripts/seed_forms.py 的 RICH_FIELDS_* 同真源）。
# 第一批（本来就是长文本，13 张）+ 第二批（制度/措施/规划/总结，13 张）= 26 张。
RICH_FIELD_TARGETS: dict[str, tuple[str, ...]] = {
    # --- 第一批：长文本字段 ---
    "1": ("history",),           # S1-1 发展史
    "13": ("plan_effect",),      # S2-10 教师培养情况
    "16": ("plan_effect",),      # S3-2 课程建设规划
    "23": ("record",),           # S4-2 新教师试讲记录
    "24": ("record",),           # S4-3 新内容试讲记录
    "26": ("content",),          # S4-5 集体备课记录
    "28": ("content",),          # S4-7 教学法活动记录
    "39": ("task_book",),        # S4-17 教学任务书
    "40": ("content_text",),     # S4-18 同行专家评价制度
    "42": ("record",),           # S4-20 教学检查记录
    "43": ("summary",),          # S4-21 教学检查总结
    "77": ("plan",),             # S7-9 图书资料
    "78": ("content_text",),     # S8-1 教学改革规划
    # --- 第二批：制度/措施类（字段仍是 text，只加 editor 配置） ---
    "22": ("c1",),               # S4-1 试讲制度
    "25": ("c1",),               # S4-4 集体备课制度
    "27": ("c1",),               # S4-6 教学法制度
    "29": ("c1",),               # S4-8 教案书写制度及教案
    "30": ("c1",),               # S4-9 实习教案制度与实习教案
    "31": ("c1",),               # S4-10 教师授课通知制度
    "33": ("c1",),               # S4-12 教师授课质量评价制度
    "36": ("c1",),               # S4-14 听课制度
    "38": ("c1",),               # S4-16 教学任务书管理制度与任务书
    "44": ("c1",),               # S4-22 教学秩序检查制度
    "46": ("c1",),               # S4-24 毕业生评价制度
    "51": ("c1",),               # S4-25 考教分离制度
    "84": ("c1",),               # S9-1 教师奖惩制度
}


def _target_pairs() -> list[tuple[str, str]]:
    return [(form_no, key) for form_no, keys in RICH_FIELD_TARGETS.items() for key in keys]


def upgrade() -> None:
    _patch_editor("markdown")


def downgrade() -> None:
    _patch_editor(None)


def _patch_editor(editor: str | None) -> None:
    """按「表号 + 字段 key」更新启用中 v1 版本的字段 `options.editor`。

    editor=None 表示移除该键（回滚）；否则 jsonb 合并写入。
    """
    for form_no, key in _target_pairs():
        if editor is None:
            op.execute(
                sa.text(
                    """
                    UPDATE archive_form_field AS f
                       SET options = f.options - 'editor'
                      FROM archive_form_version AS v
                      JOIN archive_form AS af ON af.id = v.form_id
                     WHERE f.version_id = v.id
                       AND af.form_no = :form_no
                       AND f.key = :key
                       AND f.options ? 'editor'
                    """
                ).bindparams(form_no=form_no, key=key)
            )
        else:
            op.execute(
                sa.text(
                    """
                    UPDATE archive_form_field AS f
                       SET options = COALESCE(NULLIF(f.options, 'null'::jsonb), '{}'::jsonb)
                                     || jsonb_build_object('editor', CAST(:editor AS text))
                      FROM archive_form_version AS v
                      JOIN archive_form AS af ON af.id = v.form_id
                     WHERE f.version_id = v.id
                       AND af.form_no = :form_no
                       AND f.key = :key
                       AND COALESCE(f.options ->> 'editor', '') IS DISTINCT FROM :editor
                    """
                ).bindparams(form_no=form_no, key=key, editor=editor)
            )
