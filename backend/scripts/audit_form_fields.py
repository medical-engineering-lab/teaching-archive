"""Phase 173：全量表字段审计（离线优先，可选 `--db` 查线上）。

查四件事：

1. **源表有表格但没配字段** —— 目录里有、源 docx 里也有物理表格，`SEED_FORM_FIELDS`
   却一条也没有（Phase 188 起「原文无表格」的只有 39 这张附件型逻辑表）；
2. **提示语被当成字段名** —— 单字段表的 `label` 里有「、」或以「填写」开头，
   基本就是源表框内那行提示语（Phase 173 前的表 1/13/22… 全是这个毛病）；
3. **`pdf_binding` 坐标越界** —— 配了绑定但源表里没有那个格子；
4. **非行式表未配绑定** —— doc / rich / matrix / composite 且源表有表格，
   一个绑定都没有 ⇒ PDF 永远走合成版，原表版式丢失；
5. **`replace_cell_content` 覆盖表头**（Phase 208）—— 目标格文字属于该表首行标签集合时
   报 ERROR（表 77 的 `plan` 曾绑到 (0,0)「种类」，每次渲染都会把表头抹掉）。

用法（backend 目录下）::

    python scripts/audit_form_fields.py                 # 只用种子配置 + 源 docx
    python scripts/audit_form_fields.py --db            # 额外核对数据库实况
    python scripts/audit_form_fields.py --strict        # 有 ERROR 就退出码 1

源 docx 不存在时自动退化为「只查种子配置」（坐标类检查跳过）。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.form_field_layout import (  # noqa: E402
    MODE_REPLACE,
    binding_error_of,
    pdf_binding_of,
)
from scripts.form_docx_source import NO_TABLE_FORM_NOS  # noqa: E402
from scripts.seed_forms import SEED_FORM_FIELDS, catalog_entries, form_type_for  # noqa: E402

# 源文件没有独立物理表的表（Phase 188 起只有 39）：不生成模板，PDF 走合成版是预期行为。
# 口径唯一真源在 `scripts.form_docx_source.LOGICAL_ONLY_FORMS`，这里只做兼容别名。
NO_TABLE_FORMS = frozenset(NO_TABLE_FORM_NOS)
# 行式表（repeating / semester_table）由表头匹配填充，不需要 pdf_binding
ROW_TABLE_TYPES = frozenset({"repeating", "semester_table"})
# 「源表有表格、PDF 应绑定」的表型
BINDING_REQUIRED_TYPES = frozenset({"doc", "rich", "matrix", "composite"})

#: `(源文件, 表号)` → `(解析后的 docx, [物理表…])`；一次审计只解析一遍源文件。
_SOURCE_TABLE_CACHE: dict[tuple[str, str], tuple[Any, list[Any]]] = {}


def _squash(text_value: Any) -> str:
    """比对口径：去全部空白（源表用多空格做版式对齐）。"""
    import re

    return re.sub(r"\s+", "", str(text_value or ""))


@dataclass(frozen=True)
class Finding:
    level: str  # ERROR / WARN
    form_no: str
    form_name: str
    code: str
    message: str


def _table_shape(source: Any, form_no: str) -> list[tuple[int, int]] | None:
    """源 docx 里该表的 (行数, 列数) 列表；拿不到源文件时返回 None。"""
    from docx import Document

    from scripts.form_docx_source import physical_positions

    positions = physical_positions(source).get(form_no)
    if positions is None:
        return None
    doc = Document(str(source))
    shapes: list[tuple[int, int]] = []
    for position in positions:
        table = doc.tables[position]
        shapes.append((len(table.rows), len(table.columns)))
    return shapes


def _looks_like_hint(label: str) -> bool:
    text_value = (label or "").strip()
    if not text_value:
        return False
    if text_value.startswith("填写"):
        return True
    # 「制度、措施」「规划、措施、效果」「思路、目标、措施」——名词罗列，不像字段名
    return "、" in text_value and len(text_value) <= 12


def _source_tables(source: Any, form_no: str) -> list[Any]:
    """源 docx 里该表的物理表列表（带缓存）；源文件缺失时返回空列表。"""
    from docx import Document

    from scripts.form_docx_source import physical_positions

    key = (str(source), form_no)
    cached = _SOURCE_TABLE_CACHE.get(key)
    if cached is None:
        positions = physical_positions(source).get(form_no) or []
        document = Document(str(source))
        cached = (document, [document.tables[position] for position in positions])
        _SOURCE_TABLE_CACHE[key] = cached
    return cached[1]


def _overwrite_finding(
    *,
    source: Any,
    form_no: str,
    form_name: str,
    key: str,
    label: str,
    binding: Any,
    options: dict[str, Any],
) -> Finding | None:
    """`replace_cell_content` 会不会把原表文字清掉（Phase 208）。

    `replace_cell_content` 的语义是**先清格再写**（`_write_cell_text` 里 `cell.text = ""`），
    所以绑到表头格 = 每次渲染都抹掉表头。表 77 的 `plan` 就是这么绑到 (0,0)「种类」的。

    判据：

    - 只管 `replace_cell_content`（`append` 不清格；`matrix_cell` / `row_table` 写的是表体）；
    - **1×1 文档框跳过** —— 那一个格子本来就是正文格（表 16 框里有历史示例数据）；
    - 目标格文字属于该表**首行标签集合**、且不是字段自己的名字 → **ERROR**（表头被覆盖）；
    - 其它非空文字（模板自带小标题 / 示例）→ **WARN**，只记录不改动。
    """
    if binding.mode != MODE_REPLACE:
        return None
    tables = _source_tables(source, form_no)
    if binding.table_index >= len(tables):
        return None
    table = tables[binding.table_index]
    if len(table.rows) <= 1 and len(table.columns) <= 1:
        return None
    try:
        cell = table.cell(binding.row, binding.column)
    except (IndexError, ValueError):
        return None
    cell_text = _squash(cell.text)
    if not cell_text:
        return None

    header_labels = {
        _squash(row_cell.text) for row_cell in table.rows[0].cells if _squash(row_cell.text)
    }
    if cell_text in header_labels and cell_text != _squash(label):
        return Finding(
            "ERROR",
            form_no,
            form_name,
            "binding_overwrites_header",
            f"{key}：({binding.row},{binding.column}) 是表头「{cell.text.strip()}」，"
            "replace_cell_content 会把它清掉",
        )
    hint = _squash(options.get("ui_hint"))
    if hint and cell_text == hint:
        return None
    return Finding(
        "WARN",
        form_no,
        form_name,
        "binding_clears_text",
        f"{key}：({binding.row},{binding.column}) 会清空格内既有文本"
        f"「{cell.text.strip()[:24]}」",
    )


def audit(
    *,
    source: Path | None,
    fields_by_form: dict[str, list[dict[str, Any]]] | None = None,
) -> list[Finding]:
    """纯函数式审计：只读配置（+ 可选源 docx），不碰数据库。

    样板表（表 1/23/24/26/28）按 **v2 字段集**核对 —— 新实例用的就是 v2；
    其余表按 v1 种子配置。
    """
    from app.services.form_field_layout import V2_FIELD_SETS, V2_FORM_NOS

    if fields_by_form is None:
        fields_by_form = {
            **SEED_FORM_FIELDS,
            **{form_no: V2_FIELD_SETS[form_no] for form_no in V2_FORM_NOS},
        }
    findings: list[Finding] = []
    shapes_cache: dict[str, list[tuple[int, int]] | None] = {}

    def shapes_of(form_no: str) -> list[tuple[int, int]] | None:
        if form_no not in shapes_cache:
            if source is None or not source.exists():
                shapes_cache[form_no] = None
            else:
                try:
                    shapes_cache[form_no] = _table_shape(source, form_no)
                except Exception:  # noqa: BLE001 - 审计脚本不能因为一张表读不出来就整体崩
                    shapes_cache[form_no] = None
        return shapes_cache[form_no]

    for entry in catalog_entries():
        form_no = entry["form_no"]
        form_name = entry["name"]
        form_type = form_type_for(form_no)
        fields = fields_by_form.get(form_no, [])
        shapes = shapes_of(form_no)

        if not fields:
            if form_no in NO_TABLE_FORMS:
                continue
            if shapes is None or shapes:
                findings.append(
                    Finding(
                        "ERROR",
                        form_no,
                        form_name,
                        "no_fields",
                        "源表有表格但一个字段都没配" if shapes else "目录表没有任何字段配置",
                    )
                )
            continue

        if len(fields) == 1 and _looks_like_hint(fields[0].get("label", "")):
            findings.append(
                Finding(
                    "ERROR",
                    form_no,
                    form_name,
                    "hint_as_label",
                    f"单字段表的字段名像填写提示：{fields[0].get('label')!r}",
                )
            )

        bound = 0
        for spec in fields:
            options = spec.get("options") or {}
            error = binding_error_of(options)
            key = spec.get("key", "")
            if error:
                findings.append(Finding("ERROR", form_no, form_name, "bad_binding", f"{key}：{error}"))
                continue
            binding = pdf_binding_of(options)
            if binding is None:
                continue
            bound += 1
            if shapes is None:
                continue
            if binding.table_index >= len(shapes):
                findings.append(
                    Finding(
                        "ERROR",
                        form_no,
                        form_name,
                        "binding_table",
                        f"{key}：table_index={binding.table_index} 超出源表表格数 {len(shapes)}",
                    )
                )
                continue
            rows_count, columns_count = shapes[binding.table_index]
            if binding.row >= rows_count or binding.column >= columns_count:
                findings.append(
                    Finding(
                        "ERROR",
                        form_no,
                        form_name,
                        "binding_cell",
                        f"{key}：({binding.row},{binding.column}) 超出 "
                        f"table[{binding.table_index}] 的 {rows_count}×{columns_count}",
                    )
                )
                continue
            overwrite = _overwrite_finding(
                source=source,
                form_no=form_no,
                form_name=form_name,
                key=str(key),
                label=str(spec.get("label") or ""),
                binding=binding,
                options=options,
            )
            if overwrite is not None:
                findings.append(overwrite)

        if form_type in BINDING_REQUIRED_TYPES and bound == 0 and shapes:
            findings.append(
                Finding(
                    "WARN",
                    form_no,
                    form_name,
                    "no_binding",
                    "非行式表且源表有表格，但没有任何 pdf_binding → PDF 会走合成版",
                )
            )

    return findings


def audit_db() -> list[Finding]:
    """核对线上实况（可选）：v2 样板表是否真的建好、字段是否齐全。"""
    import asyncio

    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.form import ArchiveForm, ArchiveFormField, ArchiveFormVersion
    from app.services.form_field_layout import V2_FIELD_SETS, V2_FORM_NOS

    findings: list[Finding] = []

    async def run() -> None:
        factory = get_session_factory()
        async with factory() as session:
            for form_no in V2_FORM_NOS:
                form = (
                    await session.execute(select(ArchiveForm).where(ArchiveForm.form_no == form_no))
                ).scalars().first()
                if form is None:
                    findings.append(Finding("ERROR", form_no, form_no, "db_missing_form", "库里没有这张表"))
                    continue
                version = (
                    await session.execute(
                        select(ArchiveFormVersion).where(
                            ArchiveFormVersion.form_id == form.id,
                            ArchiveFormVersion.version_no == 2,
                        )
                    )
                ).scalars().first()
                if version is None:
                    findings.append(
                        Finding("ERROR", form_no, form.name, "db_missing_v2", "没有 version_no=2 的版本")
                    )
                    continue
                keys = set(
                    (
                        await session.execute(
                            select(ArchiveFormField.key).where(
                                ArchiveFormField.version_id == version.id
                            )
                        )
                    ).scalars()
                )
                expected = {spec["key"] for spec in V2_FIELD_SETS.get(form_no, [])}
                missing = expected - keys
                if missing:
                    findings.append(
                        Finding(
                            "ERROR",
                            form_no,
                            form.name,
                            "db_missing_fields",
                            f"v2 缺少字段：{', '.join(sorted(missing))}",
                        )
                    )

    asyncio.run(run())
    return findings


def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 173 全量表字段审计")
    parser.add_argument("--source", default=None, help="权威 docx 路径（缺省按项目约定）")
    parser.add_argument("--db", action="store_true", help="额外核对数据库实况")
    parser.add_argument("--strict", action="store_true", help="有 ERROR 时以退出码 1 结束")
    args = parser.parse_args()

    import os

    from scripts.form_docx_source import DEFAULT_SOURCE_DOCX

    source = Path(args.source or os.environ.get("TAMS_FORM_DOCX") or str(DEFAULT_SOURCE_DOCX))
    if not source.exists():
        print(f"⚠ 找不到源 docx（{source}），坐标类检查跳过")
        source = None

    findings = audit(source=source)
    if args.db:
        findings.extend(audit_db())

    errors = [item for item in findings if item.level == "ERROR"]
    warns = [item for item in findings if item.level == "WARN"]

    print(f"审计完成：{len(errors)} 个 ERROR，{len(warns)} 个 WARN")
    for item in errors + warns:
        print(f"  [{item.level}] 表{item.form_no} {item.form_name} · {item.code}：{item.message}")

    if args.strict and errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
