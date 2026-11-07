"""Phase 173：`archive_form_version` 增加 `layout_options`（版面配置）。

背景
----
PDF 渲染此前只有「模板路径」一个开关：有模板就去填，填不进去就在**已加载的模板**后面
继续追加合成标题 / meta / 字段 —— 于是交付件 = 原模板 + 合成页（标题重复、内容重复、
第二页是空白模板）。

修这个 bug 需要版本级的版面配置（`render_mode` / meta 段落绑定 / 文末 footer 字段），
而 `archive_form_field.options` 是**字段级**的，放不下版本级的东西，故新增一列。

安全
----
- 新列 **nullable、无默认值**：历史行一律 NULL，渲染器把 NULL 当「全默认」处理；
- 不给任何历史档案回填，历史 PDF 不重生成、不覆盖；
- 回滚直接 drop column，无数据依赖。

Revision ID: 0060_form_layout_options
Revises: 0059_notification_auto_submitted
Create Date: 2026-10-21
"""

from __future__ import annotations

from alembic import op

revision = "0060_form_layout_options"
down_revision = "0059_notification_auto_submitted"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 用原生 DDL 而非 sa.Column 重放：JSONB 在 alembic 的 batch 模式下类型不被识别
    op.execute("ALTER TABLE archive_form_version ADD COLUMN layout_options JSONB")


def downgrade() -> None:
    op.execute("ALTER TABLE archive_form_version DROP COLUMN IF EXISTS layout_options")
