"""add academic year term deadlines

Revision ID: 0005_term_deadlines
Revises: 0004_term_frequency
Create Date: 2026-09-28

方案 C 完整版口径（用户 2026-09-28 拍板）：**学期截止时间配置化**，不硬编码。

在 `academic_year` 上增加第一/第二学期截止日，作为学年的子维度配置：

- `term1_deadline`：第一学期截止（创建学年时默认写入次年 01-31）
- `term2_deadline`：第二学期截止（默认写入学年 `end_date`）

默认值只是**创建时写入的数据**，之后通过 `PUT /academic-years/{year}` 随校历调整；
任务生成**只读取**这两个字段，代码里不再出现 01-31 / 07-31 之类的固定规则。

既有数据留空（NULL），生成时回退学年 `end_date`，语义与升级前一致。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_term_deadlines"
down_revision: str | None = "0004_term_frequency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("academic_year", sa.Column("term1_deadline", sa.Date(), nullable=True))
    op.add_column("academic_year", sa.Column("term2_deadline", sa.Date(), nullable=True))
    op.create_check_constraint(
        "ck_academic_year_term_order",
        "academic_year",
        "term1_deadline IS NULL OR term2_deadline IS NULL OR term1_deadline < term2_deadline",
    )


def downgrade() -> None:
    op.drop_constraint("ck_academic_year_term_order", "academic_year", type_="check")
    op.drop_column("academic_year", "term2_deadline")
    op.drop_column("academic_year", "term1_deadline")
