"""2026-12-07：补 `department.kind`（机构三类：COLLEGE / TEACHING / FUNCTIONAL）。

```text
为什么会有这条迁移：Phase 307（2026-12-04）给 `Department` 模型加了 `kind` 列，
但**没有配套迁移** —— 当时开发库是直接改库补上的（`ALTER TABLE department ADD COLUMN`），
所以本地跑得好好的，而任何一台「全新 `alembic upgrade head`」的库都缺这一列：
部门列表 / 组织树 / 发布学年任务（选院系 or 职能部门）一查就报
`column department.kind does not exist`。

2026-12-07 往服务器交付时踩到了这个坑（迁移库 vs 本地库列差异对比只差这一列），
因此补成正式迁移；改动是**加列 + 回填**，对已有库幂等（先判存在）。
```

- 默认 `TEACHING`（教研室）：历史数据里绝大多数是教研室，院系节点回填成 `COLLEGE`，
  职能部门（学生部门 / 实验中心 / 科研 / 教学运行）按 `type` 或名称无法可靠判定，保持 `TEACHING`
  并在业务里由「表格配置 → 组织」里手工改正（早先 `_deploy_*` 脚本也是这么处理的）。

Revision ID: 0068_department_kind
Revises: 0067_category_entry_mode
Create Date: 2026-12-07
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0068_department_kind"
down_revision = "0067_category_entry_mode"
branch_labels = None
depends_on = None


def _has_column(table: str, column: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    return any(item["name"] == column for item in inspector.get_columns(table))


def upgrade() -> None:
    if not _has_column("department", "kind"):
        op.add_column(
            "department",
            sa.Column(
                "kind",
                sa.String(length=20),
                nullable=False,
                server_default="TEACHING",
            ),
        )
    # 院系节点（parent_id 为空）一定是 COLLEGE；其余保持默认（教研室 / 职能部门由业务维护）
    op.execute("update department set kind = 'COLLEGE' where parent_id is null and kind = 'TEACHING'")


def downgrade() -> None:
    if _has_column("department", "kind"):
        op.drop_column("department", "kind")
