# -*- coding: utf-8 -*-
"""把项目里的 Markdown 使用说明转成排版可交付的 DOCX（python-docx，无外部依赖）。

支持：标题（# ## ### ####）、段落、无序 / 有序列表、表格（含表头）、代码块、
引用块、**加粗**、`行内代码`、水平分割线。

用法：
    python scripts/md2docx.py 使用说明.md 使用说明.docx
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

BODY_FONT = "宋体"
HEAD_FONT = "微软雅黑"
CODE_FONT = "Consolas"
ACCENT = RGBColor(0x1F, 0x4E, 0x79)


def set_run_font(run, name: str, size: float | None = None, bold: bool | None = None) -> None:
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold


def style_document(doc: Document) -> None:
    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.2)
    section.left_margin = Cm(2.4)
    section.right_margin = Cm(2.4)

    normal = doc.styles["Normal"]
    normal.font.name = BODY_FONT
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    normal.paragraph_format.line_spacing = 1.45
    normal.paragraph_format.space_after = Pt(4)

    for level, size in ((1, 20), (2, 15), (3, 12.5), (4, 11)):
        style = doc.styles[f"Heading {level}"]
        style.font.name = HEAD_FONT
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = ACCENT
        style.element.rPr.rFonts.set(qn("w:eastAsia"), HEAD_FONT)
        style.paragraph_format.space_before = Pt(12 if level <= 2 else 8)
        style.paragraph_format.space_after = Pt(6)


INLINE = re.compile(r"(\*\*.+?\*\*|`[^`]+`)")
ORDERED = re.compile(r"^\d+[.)]\s+(.*)$")


def add_inline(paragraph, text: str, font: str = BODY_FONT, size: float | None = None) -> None:
    for piece in INLINE.split(text):
        if not piece:
            continue
        if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
            run = paragraph.add_run(piece[2:-2])
            set_run_font(run, font, size=size, bold=True)
        elif piece.startswith("`") and piece.endswith("`") and len(piece) > 2:
            run = paragraph.add_run(piece[1:-1])
            set_run_font(run, CODE_FONT, size=(size - 1) if size else 9.5)
            run.font.color.rgb = RGBColor(0xB0, 0x30, 0x30)
        else:
            run = paragraph.add_run(piece)
            set_run_font(run, font, size=size)


def shade(cell, hex_color: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_color)
    tc_pr.append(shd)


def split_row(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _row_flags(row, *, header: bool = False) -> None:
    """表头跨页重复；每一行都禁止在页内拆开。"""
    tr_pr = row._tr.get_or_add_trPr()
    cant_split = OxmlElement("w:cantSplit")
    cant_split.set(qn("w:val"), "true")
    tr_pr.append(cant_split)
    if header:
        tbl_header = OxmlElement("w:tblHeader")
        tbl_header.set(qn("w:val"), "true")
        tr_pr.append(tbl_header)


def add_table(doc: Document, header: list[str], rows: list[list[str]]) -> None:
    table = doc.add_table(rows=1, cols=len(header))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    _row_flags(table.rows[0], header=True)
    for idx, text in enumerate(header):
        cell = table.rows[0].cells[idx]
        cell.text = ""
        paragraph = cell.paragraphs[0]
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        run = paragraph.add_run(text.replace("**", ""))
        set_run_font(run, HEAD_FONT, size=9.5, bold=True)
        shade(cell, "DCE6F1")
    for row in rows:
        new_row = table.add_row()
        _row_flags(new_row)
        cells = new_row.cells
        for idx, text in enumerate(row[: len(header)]):
            paragraph = cells[idx].paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(0)
            add_inline(paragraph, text)
            for run in paragraph.runs:
                run.font.size = Pt(9.5)
    doc.add_paragraph()


def add_code_block(doc: Document, lines: list[str]) -> None:
    paragraph = doc.add_paragraph()
    paragraph.paragraph_format.left_indent = Cm(0.6)
    paragraph.paragraph_format.line_spacing = 1.15
    for idx, line in enumerate(lines):
        run = paragraph.add_run(line)
        set_run_font(run, CODE_FONT, size=9)
        if idx != len(lines) - 1:
            run.add_break()
    p_pr = paragraph._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), "F2F2F2")
    p_pr.append(shd)


def add_image(doc: Document, alt: str, src: str, out_path: Path) -> None:
    """插入截图：16cm 宽居中，图下一行小字图注；缺图时降级为提示文字，不中断生成。"""
    path = Path(src)
    if not path.is_absolute():
        path = out_path.parent / src
    if not path.exists():
        paragraph = doc.add_paragraph()
        add_inline(paragraph, f"[缺少图片：{src}]")
        return
    doc.add_picture(str(path), width=Cm(16.0))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
    # 图片与图注必须同页：否则分页时会出现「上一页只剩图、下一页只剩图注」
    doc.paragraphs[-1].paragraph_format.keep_with_next = True
    if alt:
        caption = doc.add_paragraph()
        caption.alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption.paragraph_format.space_after = Pt(10)
        run = caption.add_run(alt)
        set_run_font(run, BODY_FONT, 9)
        run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)


def convert(md_text: str, out_path: Path) -> None:
    doc = Document()
    style_document(doc)
    lines = md_text.splitlines()
    i = 0
    order_counter = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped or stripped == "---":
            i += 1
            continue

        # 有序列表换段就重新从 1 开始编号
        if not ORDERED.match(stripped):
            order_counter = 0

        image = re.match(r"^!\[(.*?)\]\((.+?)\)\s*$", stripped)
        if image:
            add_image(doc, image.group(1), image.group(2), out_path)
            i += 1
            continue

        if stripped.startswith("```"):
            block: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            i += 1
            add_code_block(doc, block)
            continue

        if stripped.startswith("|") and i + 1 < len(lines) and set(lines[i + 1].strip()) <= set("|-: "):
            header = split_row(stripped)
            i += 2
            rows: list[list[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(split_row(lines[i]))
                i += 1
            add_table(doc, header, rows)
            continue

        heading = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if heading:
            level = len(heading.group(1))
            size = {1: 20, 2: 15, 3: 12.5, 4: 11}[level]
            paragraph = doc.add_heading(level=level)
            add_inline(paragraph, heading.group(2).strip(), font=HEAD_FONT, size=size)
            for run in paragraph.runs:
                run.font.bold = True
                run.font.color.rgb = ACCENT
                run.font.name = HEAD_FONT
                run._element.rPr.rFonts.set(qn("w:eastAsia"), HEAD_FONT)
                run.font.size = Pt(size)
            i += 1
            continue

        if stripped.startswith(">"):
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.left_indent = Cm(0.6)
            add_inline(paragraph, stripped.lstrip("> "))
            for run in paragraph.runs:
                run.font.color.rgb = RGBColor(0x59, 0x59, 0x59)
                run.font.size = Pt(9.5)
            i += 1
            continue

        bullet = re.match(r"^[-*]\s+(.*)$", stripped)
        if bullet:
            paragraph = doc.add_paragraph(style="List Bullet")
            add_inline(paragraph, bullet.group(1))
            paragraph.paragraph_format.space_after = Pt(2)
            i += 1
            continue

        ordered = ORDERED.match(stripped)
        if ordered:
            # 手写序号 + 悬挂缩进：避免 Word 的 List Number 全篇共用一个计数器（会从 21 接着数）
            order_counter += 1
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.left_indent = Cm(0.95)
            paragraph.paragraph_format.first_line_indent = Cm(-0.55)
            paragraph.paragraph_format.space_after = Pt(2)
            number_run = paragraph.add_run(f"{order_counter}. ")
            set_run_font(number_run, BODY_FONT)
            add_inline(paragraph, ordered.group(1))
            i += 1
            continue

        paragraph = doc.add_paragraph()
        paragraph.paragraph_format.first_line_indent = Cm(0)
        add_inline(paragraph, stripped)
        i += 1

    doc.save(out_path)


def main() -> int:
    src = Path(sys.argv[1] if len(sys.argv) > 1 else "使用说明.md")
    dst = Path(sys.argv[2] if len(sys.argv) > 2 else src.with_suffix(".docx"))
    convert(src.read_text(encoding="utf-8"), dst)
    print(f"已生成 {dst}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
