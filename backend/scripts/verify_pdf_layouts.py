"""Phase 176 验收脚本：模板**版面**与**PDF 分页**自检。

用法（backend 目录下）::

    python scripts/verify_pdf_layouts.py                # docx 层（离线，必跑）
    python scripts/verify_pdf_layouts.py --pdf          # 额外跑 PDF 层（需 LibreOffice）
    python scripts/verify_pdf_layouts.py --pdf --form 1 # 只验一张表
    python scripts/verify_pdf_layouts.py --pdf --all    # PDF 层覆盖全部 80 张表（慢）

## 两层各查什么

**docx 层（不需要 LibreOffice，任何机器都能跑）**

1. 页尺寸 / 边距 = 源 docx 该表所属 section（历史 bug：Letter 默认值盖掉 A4）；
2. 没有超过安全高度的固定行高（否则「标题 + 超大行 + 落款」必然翻页）；
3. 模板里没有 `w:pageBreakBefore` —— 标题段不该被强制分页。

**PDF 层（需 `soffice`，缺则整段 SKIP）**

4. 用真实填充路径把绑定字段换成带标记的正文，转 PDF，**首页必须同时出现
   「表N」标题与正文标记** —— 这正是用户报的「标题单独占一页」的直接反例。

Phase 188 第 5 批起，PDF 层不再只认 5 张 v2 表（`{{field:key}}` 占位符）：
**凡是字段配了 `pdf_binding` 的表**都走同一条真实填充路径 —— 表 38/40/78/42/43 的
1×1 书写框、表 11/19 的矩阵、表 79-1/79-2 的单元格，都能验「填完值之后还是不是原表」。
没有绑定的表（行式表由表头匹配填充、表 39 只能合成）仍只渲染空模板。
"""

from __future__ import annotations

import argparse
import io
import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402

from app.models.form import ArchiveFormField  # noqa: E402
from app.services.form_field_layout import (  # noqa: E402
    V2_FIELD_SETS,
    V2_FORM_NOS,
    has_pdf_binding,
)
from scripts.build_form_template_v2 import build_template_v2_docx  # noqa: E402
from scripts.build_form_templates import build_template_docx, plan  # noqa: E402
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX  # noqa: E402
from scripts.normalize_form_templates import audit_template_layout  # noqa: E402
from scripts.seed_forms import SEED_FORM_FIELDS, catalog_entries  # noqa: E402

#: PDF 层用的正文标记 —— 首页找不到它，就说明正文被挤到第二页去了。
MARKER = "版面校验正文"
DEFAULT_TIMEOUT = 180

META = {"year_label": "2026-2027", "term_label": "全学年", "responsible": "张三"}


# --------------------------------------------------------------------------- #
# docx 层
# --------------------------------------------------------------------------- #
def forced_page_breaks(data: bytes) -> list[str]:
    """模板里被 `w:pageBreakBefore` 强制分页的段落文字。"""
    doc = Document(io.BytesIO(data))
    found: list[str] = []
    for paragraph in doc.paragraphs:
        ppr = paragraph._p.pPr  # noqa: SLF001
        if ppr is None or ppr.find(qn("w:pageBreakBefore")) is None:
            continue
        found.append(paragraph.text.strip() or "(空段)")
    return found


def docx_problems(
    data: bytes, source: Path, form_no: str, positions: list[int]
) -> list[str]:
    # form_no 决定是否按「逐表总预算」判合计高度 —— 表 38 / 77 只有带清单才验得出来
    problems = audit_template_layout(data, source, positions, form_no=form_no)
    breaks = forced_page_breaks(data)
    if breaks:
        # audit 只报数量，这里补上**具体是哪个段落**被强制分页
        problems.append(f"有段落被强制分页：{breaks}")
    if not problems:
        doc = Document(io.BytesIO(data))
        if not doc.tables:
            problems.append("模板没有表格（抽取失败？）")
    return problems


# --------------------------------------------------------------------------- #
# PDF 层
# --------------------------------------------------------------------------- #
def _specs_of(form_no: str) -> list[dict[str, Any]]:
    """该表用来验收的字段配置：v2 样板表取 `V2_FIELD_SETS`，其余取种子配置。"""
    return V2_FIELD_SETS.get(form_no) or SEED_FORM_FIELDS.get(form_no) or []


def _fillable(form_no: str) -> bool:
    """能不能走**真实绑定填充**：有占位符（v2）或至少一个 `pdf_binding`。"""
    if form_no in V2_FIELD_SETS:
        return True
    return any(has_pdf_binding(spec.get("options")) for spec in _specs_of(form_no))


def _fields_of(form_no: str) -> list[ArchiveFormField]:
    return [
        ArchiveFormField(
            key=spec["key"],
            label=spec["label"],
            field_type=spec["field_type"],
            required=bool(spec.get("required")),
            options=spec.get("options"),
            sort_order=index,
        )
        for index, spec in enumerate(_specs_of(form_no), start=1)
    ]


def _content_of(form_no: str) -> dict[str, Any]:
    """带标记的内容：doc 写正文、矩阵写满基础格、行式表写一行。

    矩阵只填**非合计/% 的数值列**——那正是填写人该填的部分（合计与百分比由
    `compute_matrix_cells` 算），也是「填完值 PDF 是否还在原表格里」的关键证据。
    """
    content: dict[str, Any] = {}
    cells: dict[str, Any] = {}
    for spec in _specs_of(form_no):
        key = spec["key"]
        options = spec.get("options") or {}
        if spec["field_type"] == "matrix":
            rows = [str(item) for item in options.get("rows") or []]
            columns = [str(item) for item in options.get("columns") or []]
            for row_name in rows:
                for column_name in columns:
                    if "合计" in column_name or "%" in column_name:
                        continue
                    cells[f"{row_name}__{column_name}"] = f"{MARKER}{len(cells) % 10}"
        else:
            content[key] = f"{MARKER}：{spec['label']}"
    if cells:
        content["cells"] = cells
    return content


def _filled_docx(data: bytes, form_no: str) -> tuple[bytes, Any]:
    """走真实填充路径（与 `build_form_docx_bytes` 同一函数），返回 `(docx 字节, 结果)`。"""
    from app.services import form_pdf_service

    fields = _fields_of(form_no)
    content = _content_of(form_no)
    doc = Document(io.BytesIO(data))
    result = form_pdf_service.fill_template_by_bindings(doc, fields=fields, content=content)
    return form_pdf_service._save_docx_with_simsun(doc, form_no=form_no), result  # noqa: SLF001


def _page_has_visual_content(page: Any) -> bool:
    """PDF 页面是否还有可见内容：文字、矢量表格线 / 图形、图片任一即可。"""
    return bool(
        page.get_text().strip()
        or page.get_drawings()
        or page.get_images(full=True)
    )


#: PDF 里允许出现的字体（Phase 185 分区策略：正文宋体 / 标题楷体 / 表头 Times New Roman）。
#: 以前的检查只认 SimSun —— 那是 Phase 174「全文宋体」时期的口径，Phase 185 之后
#: 标题楷体、表头拉丁字体都是**故意的**，按老口径会把正确版式报成错。
ALLOWED_FONTS = (
    "SimSun",
    "宋体",
    "KaiTi",
    "KaiTi_GB2312",
    "楷体",
    "楷体_GB2312",
    "TimesNewRoman",
    "Times New Roman",
)


def _foreign_fonts(fonts: set[str]) -> list[str]:
    def allowed(name: str) -> bool:
        return any(token in name for token in ALLOWED_FONTS)

    return sorted(name for name in fonts if not allowed(name))


def _pdf_layout_problems(document: Any, form_no: str, *, marker_required: bool) -> list[str]:
    """对已打开的 PDF 做版面体检（填充版与空表版共用）。"""
    pages = document.page_count
    first = document[0].get_text()
    rect = document[0].rect
    fonts = {
        str(item[3]).split("+")[-1]
        for page in document
        for item in page.get_fonts()
        if len(item) > 3 and item[3]
    }
    last_page = document[pages - 1]
    whole = "\n".join(page.get_text() for page in document)

    problems: list[str] = []
    if f"表{form_no}" not in first.replace(" ", ""):
        problems.append("首页没有表标题")
    if marker_required and MARKER not in first:
        problems.append(f"首页没有正文标记（{pages} 页，标题与正文被分页）")
    problems.extend(_page_size_problems(rect.width, rect.height))
    foreign = _foreign_fonts(fonts)
    if foreign:
        problems.append(f"出现非约定字体：{foreign}")
    if not _page_has_visual_content(last_page):
        problems.append(f"末页空白（共 {pages} 页，空白尾页）")
    for token in ("<h1", "<p ", "<span", "{{field:"):
        if token in whole:
            problems.append(f"PDF 里印出了源码：{token}")
    # 方案硬指标：表 1 只有一页
    if form_no == "1" and pages != 1:
        problems.append(f"表1 应为 1 页，实际 {pages} 页")
    return problems


def pdf_problems(data: bytes, form_no: str, *, timeout: int) -> list[str]:
    """有 v2 字段配置的表：走**真实填充路径**再转 PDF（能验「标题与正文同页」）。"""
    from app.services import form_pdf_service

    filled, result = _filled_docx(data, form_no)
    if not result.ok:
        # ok=False 时线上会**丢弃模板**改画合成版 —— 那样 PDF 再漂亮也证明不了模板
        return [f"模板填充未命中（线上会退回合成版）：missing={result.missing}"]

    pdf = form_pdf_service.render_docx_to_pdf_bytes(filled, timeout=timeout)
    import fitz

    document = fitz.open(stream=pdf, filetype="pdf")
    try:
        return _pdf_layout_problems(document, form_no, marker_required=True)
    finally:
        document.close()


def pdf_problems_blank(data: bytes, form_no: str, *, timeout: int) -> list[str]:
    """没有绑定配置的表：只渲染**空模板**，验纸型 / 字体 / 空白页 / HTML 源码。

    不能因为「没有占位符、也没有绑定」就跳过 —— 纸型与分页照样能验。
    """
    from app.services import form_pdf_service

    pdf = form_pdf_service.render_docx_to_pdf_bytes(data, timeout=timeout)
    import fitz

    document = fitz.open(stream=pdf, filetype="pdf")
    try:
        return _pdf_layout_problems(document, form_no, marker_required=False)
    finally:
        document.close()


def pdf_layer_problems(data: bytes, form_no: str, *, timeout: int) -> list[str]:
    """按表型走唯一 PDF 验收路径：能真实填充的走填充版，其余跑空模板。"""
    if _fillable(form_no):
        return pdf_problems(data, form_no, timeout=timeout)
    return pdf_problems_blank(data, form_no, timeout=timeout)


#: A4 的两组边长（pt）。8.27×72=595.4，11.69×72=841.7。
A4_PORTRAIT_PT = (595.4, 841.7)
A4_LANDSCAPE_PT = (841.7, 595.4)
PAGE_TOLERANCE_PT = 2.0


def _page_size_problems(width: float, height: float) -> list[str]:
    """纸型必须是 A4（横竖按长边判断），不能是 Letter 的 612×792。"""
    expected = A4_LANDSCAPE_PT if width > height else A4_PORTRAIT_PT
    if abs(width - expected[0]) > PAGE_TOLERANCE_PT or abs(height - expected[1]) > PAGE_TOLERANCE_PT:
        orientation = "横向" if width > height else "纵向"
        return [
            f"纸张不是 A4 {orientation}：{width:.1f}×{height:.1f}pt"
            f"（应为 {expected[0]:.0f}×{expected[1]:.0f}）"
        ]
    return []


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main() -> None:
    parser = argparse.ArgumentParser(description="Phase 176 版面验收")
    parser.add_argument("--pdf", action="store_true", help="额外跑 PDF 层（需 LibreOffice）")
    parser.add_argument("--all", action="store_true", help="PDF 层覆盖全部表（默认只跑 v2 五张）")
    parser.add_argument("--form", default=None, help="只验一张表（如 1 / 23）")
    parser.add_argument("--source", default=None, help="权威 85 表 docx 路径")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="单次转换超时（秒）")
    args = parser.parse_args()

    source = Path(args.source or os.environ.get("TAMS_FORM_DOCX") or str(DEFAULT_SOURCE_DOCX))
    if not source.exists():
        raise SystemExit(f"找不到权威 docx：{source}")

    type_of = {entry["form_no"]: entry["form_type"] for entry in catalog_entries()}
    jobs = plan(source)
    if args.form:
        jobs = [job for job in jobs if job[0] == args.form]
        if not jobs:
            raise SystemExit(f"表 {args.form} 不在抽取计划里")

    if args.form:
        pdf_targets = {jobs[0][0]}
    elif args.all:
        pdf_targets = {job[0] for job in jobs}
    else:
        # 默认：所有「能真实填充」的表（v2 5 张 + Phase 188 第 5 批的 9 张 doc/matrix 表）
        pdf_targets = {job[0] for job in jobs if _fillable(job[0])} | set(V2_FORM_NOS)

    if args.pdf:
        from app.services.conversion_engine import find_soffice

        if find_soffice() is None:
            print("SKIP PDF 层：未找到 LibreOffice（soffice）。docx 层照常执行。")
            args.pdf = False

    failures = 0
    for form_no, name, positions in jobs:
        data = (
            build_template_v2_docx(source, form_no)
            if form_no in V2_FORM_NOS
            else build_template_docx(source, positions, form_no, name)
        )
        problems = docx_problems(data, source, form_no, positions)

        if args.pdf and form_no in pdf_targets:
            try:
                problems.extend(pdf_layer_problems(data, form_no, timeout=args.timeout))
            except Exception as error:  # noqa: BLE001 - 验收脚本要报告全部失败点
                problems.append(f"PDF 层异常：{type(error).__name__}: {error}")

        if problems:
            failures += 1
            print(f"  [FAIL] 表{form_no} {name}: {problems}")
        else:
            print(f"  [ OK ] 表{form_no} {name}（{type_of.get(form_no, '?')}，表格 {len(positions)} 张）")

    scope = "docx + PDF" if args.pdf else "docx"
    print(f"\n验收（{scope}）：{len(jobs)} 张表，失败 {failures} 张")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
