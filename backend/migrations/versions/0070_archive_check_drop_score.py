"""2026-12-09：`archive_check_score` 去掉 `score` 列（Phase 347）。

用户原话：

> 把查看和打分合并，看完就可以打分，去掉填入分数的功能

```text
为什么是删列而不是留着不用：
  这张表当天（Phase 346）才建、里面没有一条真实数据（只有自检时撤销掉的软删行）。
  留着一个 UI 永远不再写的 `score`，后来人只会问"为什么这一列恒为 NULL"，
  或者在别处又把它捡起来用 —— 等级本身就是结论，再要个分数只会让检查员纠结
  "85 分算 A 还是 B"。趁没有数据把它删干净，比留下一个废止字段成本低得多。

删列前先删它自己的 CHECK 约束（`ck_archive_check_score_range`），否则 PostgreSQL
会因为约束仍引用该列而拒绝 DROP COLUMN。
```

Revision ID: 0070_archive_check_drop_score
Revises: 0069_archive_check_score
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0070_archive_check_drop_score"
down_revision = "0069_archive_check_score"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return any(item["name"] == column for item in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_column("archive_check_score", "score"):
        return
    op.execute(
        "ALTER TABLE archive_check_score DROP CONSTRAINT IF EXISTS ck_archive_check_score_range"
    )
    op.drop_column("archive_check_score", "score")


def downgrade() -> None:
    if _has_column("archive_check_score", "score"):
        return
    op.add_column("archive_check_score", sa.Column("score", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_archive_check_score_range",
        "archive_check_score",
        "score IS NULL OR (score >= 0 AND score <= 100)",
    )
