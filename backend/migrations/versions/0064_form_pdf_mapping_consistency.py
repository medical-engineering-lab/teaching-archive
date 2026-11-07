"""Phase 208：表 77 / 21-2 / 55 的表单字段与 PDF 模板对齐（配置 + 内容形状）。

三张表的病根不同，但都会导致「在线表里填了、PDF 里没有」或「PDF 覆盖表头 / 回退合成版」：

**A. 表 77（图书资料，composite）**

- `books` / `periodicals` 两个矩阵一个 `pdf_binding` 都没有 → 数字全丢；
- `plan`（图书资料建设计划）是 Phase 177 归属修正后遗留的**误归属字段**：源表只有
  「图书」「期刊」两张物理表，没有计划区；它还带着 1×1 框的绑定落在表 0 的 (0,0)——
  那里是表头「种类」，`replace_cell_content` 先清格再写，**每次渲染都把表头抹掉**。

本迁移：给两个矩阵写入正确绑定、删除 `plan` 字段定义行。
**`archive_form_data.content.plan` 一个字节都不删**（历史填报值仍可审计，只是不再展示/打印）。

**B. 表 21-2（大学生创新基地科研项目，repeating）**

字段 label（项目名称 / 项目负责人 / 项目成员 / 级别 / 备注）与源表表头
（科研项目名称 / 指导教师 / 学生名单 / 起止时间）**一个都对不上**，
`fill_template` 恒失败 → 填值 PDF 一直退回合成版。原表第 5 列**没有表头**，
不猜成「级别」。本迁移改四个 label、删 `level` / `remark` 字段定义行，
**不动 rows 里已填的业务值**。

**C. 表 55（毕业实习制度与实习情况，repeating → doc）**

源表是 1×1 书写框，目录却归成 `repeating`，走「按表头匹配」的行式表路径，恒失败。
本迁移把 `form_type` 改成 `doc`，并把历史 `content.rows[].c1` 归一化成顶层 `content.c1`：
完全相同的多行只留一份，不同内容用 `\\n\\n---\\n\\n` 连接（**不静默丢弃**），
原始 rows 存进 `content._legacy_rows`。

安全
----
- 只改 `archive_form_field.options/label`、删除 4 类**字段定义行**、改 1 个 `form_type`；
- 不重生成任何历史 PDF；
- 表 55 的 content 只在「顶层没有 c1 值」时归一化（幂等，重复执行无副作用）；
- 生产执行前先跑只读预览：`python scripts/preview_form_mapping_migration.py`。

Revision ID: 0064_form_pdf_mapping
Revises: 0063_pdf_bindings
Create Date: 2026-10-24
"""

from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from alembic import op

from app.services.form_field_layout import field_bindings

revision = "0064_form_pdf_mapping"
down_revision = "0063_pdf_bindings"
branch_labels = None
depends_on = None

#: 表 21-2 的字段 label 与源表表头逐字一致（`table[25]` 首行原文）
_FORM_21_2_LABELS: dict[str, str] = {
    "project": "科研项目名称",
    "leader": "指导教师",
    "members": "学生名单",
    "period": "起止时间",
}
#: 表 21-2 要下线的字段（源表第 5 列没有表头 → 不保留「级别/备注」这种猜测项）
_FORM_21_2_REMOVED: tuple[str, ...] = ("level", "remark")

#: 表 77 要下线的字段（误归属，源表无计划区）
_FORM_77_REMOVED: tuple[str, ...] = ("plan",)

#: 表 55 归一化时要合并的字段 key
_FORM_55_KEYS = ("c1",)


def _patch_field_options(
    conn: Any, form_no: str, key: str, options: dict[str, Any], label: str | None = None
) -> int:
    """把 `options` 合并进该表**所有版本**的对应字段（历史实例绑的是 v1，也要能填）。"""
    result = conn.execute(
        sa.text(
            """
            UPDATE archive_form_field f
            SET label = COALESCE(:label, f.label),
                options = COALESCE(f.options, '{}'::jsonb) || CAST(:patch AS jsonb)
            FROM archive_form_version v, archive_form a
            WHERE f.version_id = v.id
              AND v.form_id = a.id
              AND a.form_no = :form_no
              AND f.key = :key
            """
        ),
        {
            "label": label,
            "patch": json.dumps(options, ensure_ascii=False),
            "form_no": form_no,
            "key": key,
        },
    )
    return int(result.rowcount or 0)


def _delete_field_rows(conn: Any, form_no: str, keys: tuple[str, ...]) -> int:
    """删除字段**定义行**（不动任何填报内容 —— 数据在 `archive_form_data.content` 里）。"""
    result = conn.execute(
        sa.text(
            """
            DELETE FROM archive_form_field f
            USING archive_form_version v, archive_form a
            WHERE f.version_id = v.id
              AND v.form_id = a.id
              AND a.form_no = :form_no
              AND f.key = ANY(:keys)
            """
        ),
        {"form_no": form_no, "keys": list(keys)},
    )
    return int(result.rowcount or 0)


def _form_55_rows(conn: Any) -> list[Any]:
    return list(
        conn.execute(
            sa.text(
                """
                SELECT d.id, d.instance_id, d.content
                FROM archive_form_data d
                JOIN archive_form_instance i ON i.id = d.instance_id
                JOIN archive_form f ON f.id = i.form_id
                WHERE f.form_no = '55'
                ORDER BY d.id
                """
            )
        ).all()
    )


def upgrade() -> None:
    conn = op.get_bind()

    # ---- A. 表 77 -------------------------------------------------------- #
    bindings = field_bindings("77")
    for key, binding in bindings.items():
        changed = _patch_field_options(conn, "77", key, {"pdf_binding": binding})
        print(f"[0064] 表77.{key} 写入绑定 → 影响 {changed} 行")
    removed_77 = _delete_field_rows(conn, "77", _FORM_77_REMOVED)
    print(f"[0064] 表77 删除字段定义 {list(_FORM_77_REMOVED)} → {removed_77} 行（content.plan 不动）")

    # ---- B. 表 21-2 ------------------------------------------------------ #
    for key, label in _FORM_21_2_LABELS.items():
        changed = _patch_field_options(conn, "21-2", key, {}, label=label)
        print(f"[0064] 表21-2.{key} label → {label}（{changed} 行）")
    removed_212 = _delete_field_rows(conn, "21-2", _FORM_21_2_REMOVED)
    print(f"[0064] 表21-2 删除字段定义 {list(_FORM_21_2_REMOVED)} → {removed_212} 行（rows 值不动）")

    # ---- C. 表 55 -------------------------------------------------------- #
    from app.services.form_pdf_service import normalize_legacy_doc_content

    type_changed = conn.execute(
        sa.text("UPDATE archive_form SET form_type = 'doc' WHERE form_no = '55'")
    ).rowcount
    print(f"[0064] 表55 form_type → doc（{int(type_changed or 0)} 个表定义）")

    normalized = 0
    merged_notes: list[str] = []
    for row in _form_55_rows(conn):
        content = row[2] if isinstance(row[2], dict) else {}
        patched = normalize_legacy_doc_content(content, keys=list(_FORM_55_KEYS))
        if patched is content:
            continue
        conn.execute(
            sa.text(
                "UPDATE archive_form_data SET content = CAST(:content AS jsonb) WHERE id = :id"
            ),
            {"content": json.dumps(patched, ensure_ascii=False), "id": int(row[0])},
        )
        normalized += 1
        rows = content.get("rows") or []
        merged_notes.append(
            f"instance {int(row[1])}: rows={len(rows)} → c1 长度 {len(str(patched.get('c1', '')))}"
        )
    print(f"[0064] 表55 content 归一化 → {normalized} 条实例")
    for note in merged_notes:
        print(f"[0064]   {note}")


def downgrade() -> None:
    """回滚：摘掉绑定、还原 label、删掉重建的字段定义、55 回到 rows 形状。

    说明：表 55 的 `_legacy_rows` 是原始快照，回滚时还原成 `{"rows": …}`；
    迁移之后在网页上补填的 `c1` 仍保留在同一条 content 里（不丢数据）。
    """
    conn = op.get_bind()

    # ---- C. 表 55 -------------------------------------------------------- #
    conn.execute(sa.text("UPDATE archive_form SET form_type = 'repeating' WHERE form_no = '55'"))
    for row in _form_55_rows(conn):
        content = row[2] if isinstance(row[2], dict) else {}
        legacy_rows = content.get("_legacy_rows")
        if not isinstance(legacy_rows, list):
            continue
        restored = dict(content)
        restored["rows"] = legacy_rows
        conn.execute(
            sa.text(
                "UPDATE archive_form_data SET content = CAST(:content AS jsonb) WHERE id = :id"
            ),
            {"content": json.dumps(restored, ensure_ascii=False), "id": int(row[0])},
        )

    # ---- B. 表 21-2 ------------------------------------------------------ #
    _patch_field_options(conn, "21-2", "project", {}, label="项目名称")
    _patch_field_options(conn, "21-2", "leader", {}, label="项目负责人")
    _patch_field_options(conn, "21-2", "members", {}, label="项目成员")
    _patch_field_options(conn, "21-2", "period", {}, label="起止时间")
    for key, label, field_type in (
        ("level", "级别", "text"),
        ("remark", "备注", "text"),
    ):
        _restore_field_row(conn, "21-2", key, label, field_type)

    # ---- A. 表 77 -------------------------------------------------------- #
    conn.execute(
        sa.text(
            """
            UPDATE archive_form_field f
            SET options = COALESCE(f.options, '{}'::jsonb) - 'pdf_binding'
            FROM archive_form_version v, archive_form a
            WHERE f.version_id = v.id
              AND v.form_id = a.id
              AND a.form_no = '77'
              AND f.key = ANY(:keys)
            """
        ),
        {"keys": list(field_bindings("77"))},
    )
    _restore_field_row(
        conn,
        "77",
        "plan",
        "图书资料建设计划",
        "textarea",
        options={
            "editor": "markdown",
            "ui_hint": "填写思路、目标、措施",
            "pdf_label_mode": "hidden",
            "pdf_binding": {
                "table_index": 0,
                "row": 0,
                "column": 0,
                "mode": "replace_cell_content",
            },
        },
        sort_order=3,
    )


def _restore_field_row(
    conn: Any,
    form_no: str,
    key: str,
    label: str,
    field_type: str,
    *,
    options: dict[str, Any] | None = None,
    sort_order: int = 99,
) -> None:
    """回滚时把删掉的字段定义补回来（只补**缺失**的版本，幂等）。"""
    conn.execute(
        sa.text(
            """
            INSERT INTO archive_form_field
                (version_id, key, label, field_type, required, options, sort_order)
            SELECT v.id, :key, :label, :field_type, false,
                   CAST(:options AS jsonb), :sort_order
            FROM archive_form_version v
            JOIN archive_form a ON a.id = v.form_id
            WHERE a.form_no = :form_no
              AND NOT EXISTS (
                  SELECT 1 FROM archive_form_field f
                  WHERE f.version_id = v.id AND f.key = :key
              )
            """
        ),
        {
            "form_no": form_no,
            "key": key,
            "label": label,
            "field_type": field_type,
            "options": json.dumps(options or {}, ensure_ascii=False),
            "sort_order": sort_order,
        },
    )
