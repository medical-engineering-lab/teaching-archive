"""2026-12-09：新增 `archive_check_score`（档案检查打分台账，Phase 346）。

```text
为什么是独立表而不是给 archive 加一列 `check_level`：
  ① 档案表已经是全系统最宽的表（40+ 列），再挂"谁检查的/什么时候/给了多少分/批注"
     至少 5 列，且这些字段与档案生命周期无关；
  ② 一份档案将来可能出现"复核"需求（同一份被两名检查员各打一次），
     独立表加一列 `round` 就够，加在 archive 上要改语义；
  ③ 统计要按学年 / 按教研室分组，独立表可以直接建覆盖索引。

唯一约束用**部分唯一索引**（`deleted_at IS NULL`）——软删不留冲突，
重评走 UPDATE 而非插入新行，保证统计口径里一份档案只计一次。
```

Revision ID: 0069_archive_check_score
Revises: 0068_department_kind
Create Date: 2026-12-09
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0069_archive_check_score"
down_revision = "0068_department_kind"
branch_labels = None
depends_on = None


def _has_table(table: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(table)


def upgrade() -> None:
    if _has_table("archive_check_score"):
        return
    op.create_table(
        "archive_check_score",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("archive_id", sa.BigInteger(), nullable=False),
        sa.Column("inspector_id", sa.BigInteger(), nullable=False),
        sa.Column("level", sa.String(length=1), nullable=False),
        sa.Column("score", sa.Integer(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("archive_year", sa.SmallInteger(), nullable=False),
        sa.Column("college_id", sa.BigInteger(), nullable=False),
        sa.Column("department_id", sa.BigInteger(), nullable=False),
        sa.Column("scope_kind", sa.String(length=16), nullable=False),
        sa.Column(
            "checked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["archive_id"], ["archive.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["inspector_id"], ["sys_user.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["college_id"], ["department.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["department_id"], ["department.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("level IN ('A','B','C','D')", name="ck_archive_check_score_level"),
        sa.CheckConstraint(
            "score IS NULL OR (score >= 0 AND score <= 100)",
            name="ck_archive_check_score_range",
        ),
        sa.CheckConstraint(
            "scope_kind IN ('college','department')", name="ck_archive_check_score_scope"
        ),
    )
    op.create_index(
        "uq_archive_check_score_active",
        "archive_check_score",
        ["archive_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_archive_check_score_year", "archive_check_score", ["archive_year"])
    op.create_index(
        "ix_archive_check_score_dept",
        "archive_check_score",
        ["college_id", "department_id", "archive_year"],
    )
    op.create_index(
        "ix_archive_check_score_inspector", "archive_check_score", ["inspector_id"]
    )


def downgrade() -> None:
    if _has_table("archive_check_score"):
        op.drop_table("archive_check_score")
