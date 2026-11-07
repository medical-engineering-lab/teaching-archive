"""Phase 173：从权威 85 表 docx 生成 **v2 规范化模板**（只读源文件）。

v1 模板保留历史档案的版式，**永不覆盖**；v2 只做三件事：

1. 抽该表的物理表格（与 v1 同一套 `physical_positions`，版式完全一致）；
2. 清掉**不该进 PDF 的填写提示**（表 1 框里的「创建、发展、主要大事迹」这类）；
3. 在绑定坐标插入 `{{field:key}}` 占位 —— 纯粹给人核对坐标用，
   真实填充时由 `replace_cell_content` 整个格子覆盖，占位符不会残留。

用法（backend 目录下）::

    python scripts/build_form_template_v2.py                 # dry-run：列出计划
    python scripts/build_form_template_v2.py --write         # 写入存储
    python scripts/build_form_template_v2.py --write --register   # 回填 v2 版本 template_path

`--register` 只改 `version_no=2` 那一行；v1 的 `template_path` 一个字节都不动。
"""

from __future__ import annotations

import argparse
import copy
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402

from app.services.form_field_layout import (  # noqa: E402
    DOC_HINT_FIELDS,
    MODE_APPEND,
    V2_FIELD_SETS,
    V2_FORM_NOS,
    pdf_binding_of,
    v2_template_object_key,
)
from app.services.form_template_layout import append_before_section_properties  # noqa: E402
from scripts.build_form_templates import plan  # noqa: E402
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX  # noqa: E402
from scripts.source_template_style import (  # noqa: E402
    apply_source_header_rows,
    apply_source_title,
)

#: 表 26 的「记录」大格源文件用 36 个空段撑高。A4 + 12pt 宋体下，
#: 保留 20 个即可让短记录与落款同页，再少会让落款离开版心底边。
FORM_26_RECORD_SPACER_LIMIT = 20


def _tables_of(source: Path, form_no: str) -> list[int]:
    for entry_no, _name, positions in plan(source):
        if entry_no == form_no:
            return positions
    return []


def _clear_paragraph(paragraph: Any, text_value: str) -> None:
    """把段落文本换成 `text_value`，保留段落属性（对齐/缩进/行高）。"""
    for child in list(paragraph._p):
        if child.tag in (qn("w:r"), qn("w:hyperlink")):
            paragraph._p.remove(child)
    if text_value:
        paragraph.add_run(text_value)


def _normalize_record_cell(out: Any, form_no: str) -> None:
    """表 26 的「记录」大格：正文占位挪到「记 录：」下面，记录人/日期落到内嵌行。

    源表这一格里已经排好了「记 录：」正文区 + 右下角「记录人：」「年 月 日」，
    直接往格尾追加正文会跑到记录人下面去 —— 所以在这里把占位符**钉到具体段落**。
    """
    if form_no != "26" or not out.tables:
        return
    table = out.tables[0]
    try:
        cell = table.cell(1, 0)
    except (IndexError, ValueError):
        return
    paragraphs = cell.paragraphs
    record_index = next(
        (index for index, item in enumerate(paragraphs) if item.text.strip() == "记 录："), None
    )
    if record_index is not None and record_index + 1 < len(paragraphs):
        _clear_paragraph(paragraphs[record_index + 1], "{{field:content}}")
    for index, paragraph in enumerate(paragraphs):
        text_value = paragraph.text.strip()
        if text_value in ("记录人：", "记 录 人："):
            _clear_paragraph(paragraph, "记录人：{{field:recorder}}")
            if index + 1 < len(paragraphs):
                _clear_paragraph(paragraphs[index + 1], "记录日期：{{field:record_date}}")
    blank_paragraphs = [paragraph for paragraph in paragraphs if not paragraph.text.strip()]
    for paragraph in blank_paragraphs[FORM_26_RECORD_SPACER_LIMIT:]:
        paragraph._element.getparent().remove(paragraph._element)  # noqa: SLF001


def build_template_v2_docx(source: Path, form_no: str) -> bytes:
    """纯函数：`(源 docx, 表号) -> v2 模板字节`（不落盘）。"""
    positions = _tables_of(source, form_no)
    if not positions:
        raise ValueError(f"表 {form_no} 在源 docx 里没有物理表格")

    src = Document(str(source))
    out = Document()
    name = next((entry_name for entry_no, entry_name, _ in plan(source) if entry_no == form_no), form_no)
    # Phase 185：与 v1 同源的「表号行 + 标题段」，不再合成 `表N 表名`
    if not apply_source_title(out, form_no):
        out.add_paragraph(f"表{form_no}　{name}")
    for position in positions:
        element = copy.deepcopy(src.tables[position]._element)
        append_before_section_properties(out, element)

    # 清提示语：DOC 类表的书写框（第 0 张表 (0,0)）原文就是提示语
    if form_no in DOC_HINT_FIELDS:
        hint = DOC_HINT_FIELDS[form_no][2]
        target = out.tables[0].cell(0, 0)
        if target.text.strip().startswith(hint[:4]):
            target.text = ""

    # 插入占位符（append 模式的字段与别的字段共格，不插）
    spec_by_key = {spec["key"]: spec for spec in V2_FIELD_SETS.get(form_no, [])}
    placed: set[tuple[int, int, int]] = set()
    for key, spec in spec_by_key.items():
        binding = pdf_binding_of(spec.get("options"))
        if binding is None or binding.mode == MODE_APPEND:
            continue
        spot = (binding.table_index, binding.row, binding.column)
        if spot in placed:
            continue
        if binding.table_index >= len(out.tables):
            continue
        try:
            cell = out.tables[binding.table_index].cell(binding.row, binding.column)
        except (IndexError, ValueError):
            continue
        cell.text = f"{{{{field:{key}}}}}"
        placed.add(spot)

    _normalize_record_cell(out, form_no)

    import io

    from app.services import docx_font
    from app.services.form_template_layout import (
        SOURCE_STYLE_RESERVE_INCHES,
        prepare_template_layout,
    )

    # Phase 185：表头行打标（跨页重复 + 字体分区），必须在 normalize 之前
    apply_source_header_rows(out, form_no)
    # Phase 176：与 v1 同一套页面整理（源 A4 section + 收紧超高固定行高），
    # 必须在保存前做 —— 页面设置与行高都在 docx 骨架里，运行时补不回来。
    prepare_template_layout(
        out, src, positions, form_no=form_no, reserve_in=SOURCE_STYLE_RESERVE_INCHES
    )
    # Phase 174：v2 模板同样在生成期压成宋体（含占位段落，填充后仍是宋体）
    docx_font.normalize_document_fonts(out)
    stream = io.BytesIO()
    out.save(stream)
    return stream.getvalue()


def plan_v2(source: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for form_no in V2_FORM_NOS:
        positions = _tables_of(source, form_no)
        rows.append(
            {
                "form_no": form_no,
                "positions": positions,
                "fields": len(V2_FIELD_SETS.get(form_no, [])),
                "bound": sum(
                    1
                    for spec in V2_FIELD_SETS.get(form_no, [])
                    if pdf_binding_of(spec.get("options")) is not None
                ),
                "object_key": v2_template_object_key(form_no),
            }
        )
    return rows


async def register_v2_paths(form_nos: list[str]) -> int:
    """把 v2 版本的 `template_path` 指向新对象（只动 version_no=2）。"""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.form import ArchiveForm, ArchiveFormVersion

    factory = get_session_factory()
    async with factory() as session:
        forms = {
            row.form_no: row
            for row in (
                await session.execute(select(ArchiveForm).where(ArchiveForm.form_no.in_(form_nos)))
            ).scalars()
        }
        updated = 0
        for form_no in form_nos:
            form = forms.get(form_no)
            if form is None:
                continue
            version = (
                await session.execute(
                    select(ArchiveFormVersion).where(
                        ArchiveFormVersion.form_id == form.id,
                        ArchiveFormVersion.version_no == 2,
                    )
                )
            ).scalars().first()
            if version is not None:
                version.template_path = v2_template_object_key(form_no)
                updated += 1
        await session.commit()
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description="85 表 v2 规范化模板生成")
    parser.add_argument("--write", action="store_true", help="写入存储（默认 dry-run）")
    parser.add_argument("--register", action="store_true", help="回填 v2 版本 template_path")
    parser.add_argument("--source", default=None, help="权威 docx 路径")
    parser.add_argument("--form", default=None, help="只处理一张表（如 1 / 23）")
    args = parser.parse_args()

    import os

    source = Path(args.source or os.environ.get("TAMS_FORM_DOCX") or str(DEFAULT_SOURCE_DOCX))
    if not source.exists():
        raise SystemExit(f"找不到权威 docx：{source}")

    rows = plan_v2(source)
    if args.form:
        rows = [row for row in rows if row["form_no"] == args.form]

    for row in rows:
        print(
            f"表{row['form_no']}: 物理表格 {row['positions']}，"
            f"字段 {row['fields']} 个（已绑定 {row['bound']}）→ {row['object_key']}"
        )

    if not args.write:
        print("dry-run 结束；加 --write 实际写入。")
        return

    from app.core.storage_drivers import get_storage_driver

    driver = get_storage_driver()
    written: list[str] = []
    for row in rows:
        data = build_template_v2_docx(source, row["form_no"])
        with tempfile.TemporaryDirectory(prefix="tams-tpl-v2-") as tmp:
            path = Path(tmp) / "template.docx"
            path.write_bytes(data)
            driver.put_stream(path, row["object_key"])
        written.append(row["form_no"])
    print(f"已写入 {len(written)} 个 v2 模板：{', '.join(written)}")

    if args.register:
        import asyncio

        count = asyncio.run(register_v2_paths(written))
        print(f"已回填 {count} 个 v2 版本的 template_path（v1 未改动）")
    else:
        print("未回填数据库（--register 可指向 v2 对象键）。")


if __name__ == "__main__":
    main()
