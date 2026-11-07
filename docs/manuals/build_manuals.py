from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parent
DOCS = [
    ("TAMS-教师使用说明.md", "TAMS-教师使用说明.docx", "教师使用说明"),
    ("TAMS-教研室管理员使用说明.md", "TAMS-教研室管理员使用说明.docx", "教研室管理员使用说明"),
    ("TAMS-学院管理员使用说明.md", "TAMS-学院管理员使用说明.docx", "学院管理员使用说明"),
    ("TAMS-超级管理员使用说明.md", "TAMS-超级管理员使用说明.docx", "超级管理员使用说明"),
]
BODY_FONT = "宋体"
HEAD_FONT = "微软雅黑"
ACCENT = "1F4E79"
ACCENT_LIGHT = "DCE6F1"
TEXT = "1A1A1A"
MUTED = "666666"
BORDER = "B8CCE4"


def set_run_font(run, *, font=BODY_FONT, size=None, bold=None, color=None):
    run.font.name = font
    run._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), font)
    run._element.get_or_add_rPr().rFonts.set(qn("w:ascii"), font)
    run._element.get_or_add_rPr().rFonts.set(qn("w:hAnsi"), font)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color:
        run.font.color.rgb = RGBColor.from_string(color)


def shade(cell, fill):
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill)


def cell_margins(cell, top=80, start=100, bottom=80, end=100):
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_mar = tc_pr.first_child_found_in("w:tcMar")
    if tc_mar is None:
        tc_mar = OxmlElement("w:tcMar")
        tc_pr.append(tc_mar)
    for key, value in (("top", top), ("start", start), ("bottom", bottom), ("end", end)):
        node = tc_mar.find(qn(f"w:{key}"))
        if node is None:
            node = OxmlElement(f"w:{key}")
            tc_mar.append(node)
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")


def set_table_borders(table, color=BORDER, size="4"):
    tbl_pr = table._tbl.tblPr
    borders = tbl_pr.find(qn("w:tblBorders"))
    if borders is None:
        borders = OxmlElement("w:tblBorders")
        tbl_pr.append(borders)
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        node = borders.find(qn(f"w:{edge}"))
        if node is None:
            node = OxmlElement(f"w:{edge}")
            borders.append(node)
        node.set(qn("w:val"), "single")
        node.set(qn("w:sz"), size)
        node.set(qn("w:color"), color)


def set_repeat_table_header(row):
    tr_pr = row._tr.get_or_add_trPr()
    tbl_header = OxmlElement("w:tblHeader")
    tbl_header.set(qn("w:val"), "true")
    tr_pr.append(tbl_header)


def set_cell_text(cell, text, *, bold=False, color=TEXT, size=9.5, align=None):
    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.15
    if align is not None:
        p.alignment = align
    add_inline_runs(p, text, base_size=size, base_color=color, base_bold=bold)


def add_inline_runs(paragraph, text, *, base_size=10.5, base_color=TEXT, base_bold=False):
    parts = re.split(r"(\*\*.*?\*\*|`.*?`)", text)
    for part in parts:
        if not part:
            continue
        bold = base_bold
        font = BODY_FONT
        value = part
        if part.startswith("**") and part.endswith("**"):
            value = part[2:-2]
            bold = True
        elif part.startswith("`") and part.endswith("`"):
            value = part[1:-1]
            font = "Consolas"
        run = paragraph.add_run(value)
        set_run_font(run, font=font, size=base_size, bold=bold, color=base_color)


def add_field(paragraph, instruction: str):
    run = paragraph.add_run()
    fld_char_begin = OxmlElement("w:fldChar")
    fld_char_begin.set(qn("w:fldCharType"), "begin")
    instr_text = OxmlElement("w:instrText")
    instr_text.set(qn("xml:space"), "preserve")
    instr_text.text = instruction
    fld_char_sep = OxmlElement("w:fldChar")
    fld_char_sep.set(qn("w:fldCharType"), "separate")
    fld_char_end = OxmlElement("w:fldChar")
    fld_char_end.set(qn("w:fldCharType"), "end")
    run._r.append(fld_char_begin)
    run._r.append(instr_text)
    run._r.append(fld_char_sep)
    run._r.append(fld_char_end)
    set_run_font(run, size=9, color=MUTED)


def setup_document(title: str, role_title: str) -> Document:
    doc = Document()
    section = doc.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(2.1)
    section.bottom_margin = Cm(2.0)
    section.left_margin = Cm(2.25)
    section.right_margin = Cm(2.25)
    section.header_distance = Cm(1.0)
    section.footer_distance = Cm(0.9)
    section.different_first_page_header_footer = True

    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = BODY_FONT
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = RGBColor.from_string(TEXT)
    normal.paragraph_format.line_spacing = 1.35
    normal.paragraph_format.space_after = Pt(4)

    for name, size, before, after in (("Heading 1", 16, 16, 8), ("Heading 2", 13, 12, 6), ("Heading 3", 11.5, 9, 4)):
        style = styles[name]
        style.font.name = HEAD_FONT
        style._element.rPr.rFonts.set(qn("w:eastAsia"), HEAD_FONT)
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = RGBColor.from_string(ACCENT)
        style.paragraph_format.space_before = Pt(before)
        style.paragraph_format.space_after = Pt(after)
        style.paragraph_format.keep_with_next = True

    for name in ("List Bullet", "List Number"):
        style = styles[name]
        style.font.name = BODY_FONT
        style._element.rPr.rFonts.set(qn("w:eastAsia"), BODY_FONT)
        style.font.size = Pt(10.5)
        style.paragraph_format.line_spacing = 1.3
        style.paragraph_format.space_after = Pt(3)

    header = section.header
    p = header.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = p.add_run(f"TAMS 教学档案管理系统  |  {role_title}")
    set_run_font(r, font=HEAD_FONT, size=9, color=MUTED)

    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("第 ")
    set_run_font(r, size=9, color=MUTED)
    add_field(p, "PAGE")
    r = p.add_run(" 页，共 ")
    set_run_font(r, size=9, color=MUTED)
    add_field(p, "NUMPAGES")
    r = p.add_run(" 页")
    set_run_font(r, size=9, color=MUTED)

    doc.core_properties.title = title
    doc.core_properties.subject = "TAMS 教学档案管理系统使用说明"
    doc.core_properties.author = "TAMS 教学档案管理系统"
    return doc


def add_cover(doc: Document, title: str, metadata: list[str]):
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_after = Pt(36)
    p = doc.add_paragraph(style="Title")
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(16)
    r = p.add_run(title)
    set_run_font(r, font=HEAD_FONT, size=24, bold=True, color="000000")
    p_pr = p._p.get_or_add_pPr()
    existing_border = p_pr.find(qn("w:pBdr"))
    if existing_border is not None:
        p_pr.remove(existing_border)
    border = OxmlElement("w:pBdr")
    for edge in ("top", "left", "bottom", "right"):
        node = OxmlElement(f"w:{edge}")
        node.set(qn("w:val"), "nil")
        node.set(qn("w:sz"), "0")
        node.set(qn("w:space"), "0")
        border.append(node)
    p_pr.append(border)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(30)
    r = p.add_run("TAMS 教学档案管理系统")
    set_run_font(r, font=HEAD_FONT, size=12, color=MUTED)

    table = doc.add_table(rows=0, cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    set_table_borders(table)
    for item in metadata:
        if "：" in item:
            label, value = item.split("：", 1)
        else:
            label, value = item, ""
        row = table.add_row()
        row.cells[0].width = Cm(3.2)
        row.cells[1].width = Cm(11.8)
        set_cell_text(row.cells[0], label, bold=True, color=ACCENT, size=10)
        shade(row.cells[0], ACCENT_LIGHT)
        set_cell_text(row.cells[1], value, size=10)
        for cell in row.cells:
            cell_margins(cell, top=120, bottom=120)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(28)
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("内部使用说明")
    set_run_font(r, size=9, color=MUTED)
    doc.add_page_break()


def add_table(doc: Document, rows: list[list[str]]):
    if not rows:
        return
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=0, cols=cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    set_table_borders(table)
    for ridx, row_data in enumerate(rows):
        cells = table.add_row().cells
        for cidx in range(cols):
            text = row_data[cidx] if cidx < len(row_data) else ""
            cell = cells[cidx]
            cell_margins(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            if ridx == 0:
                shade(cell, ACCENT)
                set_cell_text(cell, text, bold=True, color="FFFFFF", size=9.5)
            else:
                if ridx % 2 == 0:
                    shade(cell, "F5F8FC")
                set_cell_text(cell, text, size=9.5)
    set_repeat_table_header(table.rows[0])
    doc.add_paragraph().paragraph_format.space_after = Pt(1)


def add_callout(doc: Document, text: str):
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(table, color=BORDER, size="6")
    cell = table.rows[0].cells[0]
    shade(cell, "EEF3F8")
    cell_margins(cell, top=130, start=150, bottom=130, end=150)
    set_cell_text(cell, text, size=10, color="1F1F1F")
    doc.add_paragraph().paragraph_format.space_after = Pt(1)


def add_paragraph(doc: Document, text: str):
    p = doc.add_paragraph()
    p.paragraph_format.first_line_indent = Cm(0.74)
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    add_inline_runs(p, text)


def build(md_path: Path, out_path: Path, role_title: str):
    lines = md_path.read_text(encoding="utf-8").splitlines()
    title = lines[0][2:].strip() if lines and lines[0].startswith("# ") else role_title
    idx = 1
    metadata: list[str] = []
    while idx < len(lines) and lines[idx].strip() not in ("[[PAGEBREAK]]", "<!-- PAGEBREAK -->"):
        if lines[idx].strip():
            metadata.append(lines[idx].strip())
        idx += 1
    idx += 1

    doc = setup_document(title, role_title)
    add_cover(doc, title, metadata)

    while idx < len(lines):
        line = lines[idx]
        stripped = line.strip()
        if not stripped:
            idx += 1
            continue
        if stripped in ("[[PAGEBREAK]]", "<!-- PAGEBREAK -->"):
            doc.add_page_break()
            idx += 1
            continue
        if stripped.startswith("#### "):
            doc.add_heading(stripped[5:].strip(), level=3)
            idx += 1
            continue
        if stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=2)
            idx += 1
            continue
        if stripped.startswith("## "):
            doc.add_heading(stripped[3:].strip(), level=1)
            idx += 1
            continue
        if stripped.startswith("|"):
            table_lines = []
            while idx < len(lines) and lines[idx].strip().startswith("|"):
                table_lines.append(lines[idx].strip())
                idx += 1
            rows = []
            for tl in table_lines:
                if re.match(r"^\|[\s:|-]+\|$", tl):
                    continue
                cells = [c.strip() for c in tl.strip("|").split("|")]
                rows.append(cells)
            add_table(doc, rows)
            continue
        if stripped.startswith(">"):
            quotes = []
            while idx < len(lines) and lines[idx].strip().startswith(">"):
                quotes.append(lines[idx].strip()[1:].strip())
                idx += 1
            add_callout(doc, " ".join(quotes))
            continue
        if stripped.startswith("- "):
            while idx < len(lines) and lines[idx].strip().startswith("- "):
                p = doc.add_paragraph(style="List Bullet")
                add_inline_runs(p, lines[idx].strip()[2:].strip())
                idx += 1
            continue
        if re.match(r"^\d+\.\s+", stripped):
            number = 1
            while idx < len(lines) and re.match(r"^\d+\.\s+", lines[idx].strip()):
                p = doc.add_paragraph()
                p.paragraph_format.left_indent = Cm(0.62)
                p.paragraph_format.first_line_indent = Cm(-0.62)
                p.paragraph_format.space_after = Pt(3)
                p.paragraph_format.line_spacing = 1.3
                text = re.sub(r"^\d+\.\s+", "", lines[idx].strip())
                add_inline_runs(p, f"{number}. {text}")
                number += 1
                idx += 1
            continue

        para_lines = []
        while idx < len(lines):
            s = lines[idx].strip()
            if not s or s.startswith(("#", "|", ">", "- ")) or re.match(r"^\d+\.\s+", s) or s in ("[[PAGEBREAK]]", "<!-- PAGEBREAK -->"):
                break
            para_lines.append(s)
            idx += 1
        if para_lines:
            add_paragraph(doc, " ".join(para_lines))

    doc.save(out_path)
    print(f"built {out_path.name}: {out_path.stat().st_size} bytes")


def main():
    for src, dst, role_title in DOCS:
        build(ROOT / src, ROOT / dst, role_title)


if __name__ == "__main__":
    main()
