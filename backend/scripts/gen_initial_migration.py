"""从 ORM 元数据生成初始迁移脚本。

本机没有 PostgreSQL 时无法使用 `alembic revision --autogenerate`（该命令需要连接数据库做对比），
因此提供该生成器：直接读取 Base.metadata，输出等价的 op.create_table / op.create_index 代码。
生成后必须人工复核，并在有数据库的环境中执行 upgrade/downgrade 验证。

用法（在 backend 目录）：
    python scripts/gen_initial_migration.py > migrations/versions/0001_init_schema.py
"""

from __future__ import annotations

from app.models import Base
from sqlalchemy import CheckConstraint, UniqueConstraint
from sqlalchemy.sql.elements import TextClause
from sqlalchemy.sql.functions import Function

PG_TYPES = {"JSONB", "UUID", "INET", "ARRAY"}


def type_expr(column_type: object) -> str:
    repr_text = repr(column_type)
    top = repr_text.split("(", 1)[0].split("[", 1)[0]
    if top == "JSONB":
        # astext_type=Text() 是默认值，省略以免迁移文件额外导入 Text
        return "postgresql.JSONB()"
    prefix = "postgresql." if top in PG_TYPES else "sa."
    return f"{prefix}{repr_text}"


def default_expr(default: object) -> str | None:
    if default is None:
        return None
    arg = getattr(default, "arg", None)
    if isinstance(arg, TextClause):
        return f'sa.text("{arg.text}")'
    if isinstance(arg, Function):
        return f'sa.text("{arg.name}()")'
    if isinstance(arg, str):
        return f'sa.text("{arg}")'
    return f'sa.text("{arg!r}")'


def column_expr(column) -> tuple[str, dict | None]:
    """返回列表达式与需要后置创建的外键信息。"""
    deferred: dict | None = None
    parts = [f'sa.Column("{column.name}"', type_expr(column.type)]

    # Identity 必须紧跟类型，位于关键字参数之前
    if getattr(column, "identity", None) is not None:
        parts.append("sa.Identity(always=False)")

    fks = list(column.foreign_keys)
    if fks:
        fk = fks[0]
        if fk.use_alter:
            deferred = {
                "table": column.table.name,
                "column": column.name,
                "target": fk.target_fullname,
                "ondelete": fk.ondelete,
                "name": fk.name,
            }
        else:
            fk_parts = [f'"{fk.target_fullname}"']
            if fk.ondelete:
                fk_parts.append(f'ondelete="{fk.ondelete}"')
            if fk.onupdate:
                fk_parts.append(f'onupdate="{fk.onupdate}"')
            if fk.name:
                fk_parts.append(f'name="{fk.name}"')
            parts.append(f'sa.ForeignKey({", ".join(fk_parts)})')

    if column.primary_key:
        parts.append("primary_key=True")
    if column.nullable is False:
        parts.append("nullable=False")
    if column.default is not None and not callable(column.default.arg):
        parts.append(f"default={column.default.arg!r}")
    if getattr(column, "identity", None) is None:
        server_default = default_expr(column.server_default)
        if server_default:
            parts.append(f"server_default={server_default}")
    if column.onupdate is not None:
        parts.append("onupdate=sa.text(\"now()\")")
    if column.comment:
        parts.append(f'comment="{column.comment}"')

    return ", ".join(parts) + ")", deferred


def index_expr(index) -> str:
    columns = []
    for col in index.columns:
        columns.append(f'"{col.name}"' if hasattr(col, "name") else f'sa.text("{col.text}")')
    parts = [f'op.create_index("{index.name}"', f'"{index.table.name}"', f'[{", ".join(columns)}]']
    if index.unique:
        parts.append("unique=True")
    where = index.dialect_kwargs.get("postgresql_where")
    if where is not None:
        text_value = where.text if hasattr(where, "text") else str(where)
        parts.append(f'postgresql_where=sa.text("{text_value}")')
    return ", ".join(parts) + ")"


def main() -> None:
    lines: list[str] = [
        '"""init schema',
        "",
        "Revision ID: 0001_init_schema",
        "Revises:",
        "Create Date: 2026-09-27",
        "",
        '"""',
        "",
        "from collections.abc import Sequence",
        "",
        "import sqlalchemy as sa",
        "from alembic import op",
        "from sqlalchemy.dialects import postgresql",
        "",
        'revision: str = "0001_init_schema"',
        "down_revision: str | None = None",
        "branch_labels: str | Sequence[str] | None = None",
        "depends_on: str | Sequence[str] | None = None",
        "",
        "",
        "def upgrade() -> None:",
    ]

    deferred_fks: list[dict] = []
    index_lines: list[str] = []

    for table in Base.metadata.sorted_tables:
        lines.append(f'    op.create_table("{table.name}",')
        for column in table.columns:
            expr, deferred = column_expr(column)
            lines.append(f"        {expr},")
            if deferred:
                deferred_fks.append(deferred)
        for constraint in sorted(table.constraints, key=lambda c: type(c).__name__):
            if isinstance(constraint, CheckConstraint):
                text_value = constraint.sqltext.text
                name = f', name="{constraint.name}"' if constraint.name else ""
                lines.append(f'        sa.CheckConstraint("{text_value}"{name}),')
            elif isinstance(constraint, UniqueConstraint):
                cols = ", ".join(f'"{c.name}"' for c in constraint.columns)
                lines.append(f"        sa.UniqueConstraint({cols}),")
        lines.append("    )")
        lines.append("")
        for index in sorted(table.indexes, key=lambda i: i.name):
            index_lines.append(f"    {index_expr(index)}")

    if index_lines:
        lines.extend(index_lines)
        lines.append("")

    for fk in deferred_fks:
        target_table, target_column = fk["target"].split(".")
        ondelete = f', ondelete="{fk["ondelete"]}"' if fk["ondelete"] else ""
        lines.append(
            f'    op.create_foreign_key("{fk["name"]}", "{fk["table"]}", "{target_table}", '
            f'["{fk["column"]}"], ["{target_column}"]{ondelete})'
        )
    if deferred_fks:
        lines.append("")

    lines.append("")
    lines.append("def downgrade() -> None:")
    for fk in deferred_fks:
        lines.append(f'    op.drop_constraint("{fk["name"]}", "{fk["table"]}", type_="foreignkey")')
    if deferred_fks:
        lines.append("")
    for index in [i for t in Base.metadata.sorted_tables for i in t.indexes]:
        lines.append(f'    op.drop_index("{index.name}", table_name="{index.table.name}")')
    lines.append("")
    for table in reversed(Base.metadata.sorted_tables):
        lines.append(f'    op.drop_table("{table.name}")')

    print("\n".join(lines))


if __name__ == "__main__":
    main()
