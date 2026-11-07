r"""Phase 39 手工上传可选档案类型：放开「项目档案必须挂项目」约束

Revision ID: 0034_manual_archive_type
Revises: 0033_archive_code_and_amend
Create Date: 2026-10-04

需求（`C:\Users\27560\Desktop\整改建议.docx`）：
「手动上传能选择档案类型，就是项目档案还是维护档案」。

问题：`ck_archive_project_required` 要求 `archive_type='PROJECT'` 时 `project_id` 非空，
而**手工上传**没有项目（`project_id` / `task_item_id` / `maintenance_item_id` 全空），
教师在档案中心就无法把材料直接建为「项目档案」——会撞 CHECK 报错。

修法：给约束加**手工上传**例外——项目档案在没有项目时可挂：

```text
archive_type <> 'PROJECT'
  OR project_id IS NOT NULL
  OR (task_item_id IS NULL AND maintenance_item_id IS NULL)   -- 手工上传
```

即「有任务项/维护项的项目档案仍必须挂项目；纯手工上传的项目档案允许无项目」。
不新增字段、不删旧数据、不动编号体系（编号仍由 `archive_code_service` 生成，
项目档案前缀 `P-`）。
"""

from __future__ import annotations

from alembic import op

revision = "0034_manual_archive_type"
down_revision = "0033_archive_code_and_amend"
branch_labels = None
depends_on = None

_OLD = "archive_type <> 'PROJECT' OR project_id IS NOT NULL"
_NEW = (
    "archive_type <> 'PROJECT' OR project_id IS NOT NULL "
    "OR (task_item_id IS NULL AND maintenance_item_id IS NULL)"
)


def _replace_check(expression: str) -> None:
    op.execute("ALTER TABLE archive DROP CONSTRAINT IF EXISTS ck_archive_project_required")
    op.execute(
        "ALTER TABLE archive ADD CONSTRAINT ck_archive_project_required "
        f"CHECK ({expression})"
    )


def upgrade() -> None:
    _replace_check(_NEW)


def downgrade() -> None:
    _replace_check(_OLD)
