"""backfill academic year term periods

Revision ID: 0026_academic_year_term_backfill
Revises: 0025_academic_year_terms
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026_academic_year_term_backfill"
down_revision: str | None = "0025_academic_year_terms"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 旧数据只有学期截止、没有学期周期；统一补成常见校历口径：
    # 第一学期 = 学年开始 ~ 次年 01-31，第二学期 = 次年 02-01 ~ 学年结束。
    op.execute(
        """
        UPDATE academic_year
        SET term1_deadline = COALESCE(term1_deadline, make_date(end_year, 1, 31)),
            term2_deadline = COALESCE(term2_deadline, end_date),
            term1_start_date = start_date,
            term1_end_date = COALESCE(term1_deadline, make_date(end_year, 1, 31)),
            term2_start_date = COALESCE(term1_deadline, make_date(end_year, 1, 31)) + INTERVAL '1 day',
            term2_end_date = end_date
        """
    )


def downgrade() -> None:
    # 仅数据回填，无需回滚。
    pass