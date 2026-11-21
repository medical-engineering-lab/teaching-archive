"""表单 PDF 归档引擎（Phase 20）。

管线（方案定稿见 `docs/archive-forms.md` §PDF 引擎）：

1. **渲染 DOCX**：版本已上传 `template_path` 时打开模板并**追加数据行**（按表头标签
   匹配最相似表格，尽量保留原版式）；无模板时**合成标准版式**（标题 + 学年/学期/组织
   基本信息 + 字段表格 + 填表人落款）。填充用 python-docx。
2. **转 PDF**：复用 Phase 10 转换引擎（LibreOffice headless）+ `validate_pdf` 校验。
3. **落盘登记**：经 `StorageDriver` 写入 `form-pdf/…` 对象键；`archive_form_pdf` 登记
   `PDF-{学年}-{表号}-{序号}` 唯一编号 + sha256 + 大小。

铁律：

- **PDF 不可变**：同 `(instance_id, version_id)` 幂等返回已有成果（不重复落盘）；
  模板版本变化后的重生成产生新行，旧成果永不覆盖。
- **生成前置**：任务项必须已 `completed`（审核通过 = 业务完成）；仅 `task:review`
  持有者可生成，且**不得对本人负责的任务项生成**（与审核自审禁令一致）。
- 原表的历史示例数据（如表18-1 的 74（48/26））严禁当默认值渲染。
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import io
import re
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field as dataclass_field
from datetime import datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from sqlalchemy import Integer, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import (
    BusinessError,
    ErrorCode,
    bad_request,
    conflict,
    forbidden,
    is_unique_violation,
    not_found,
)
from app.core.logging import get_logger
from app.core.storage_drivers import get_storage_driver
from app.models.archive import Archive, ArchiveRevision
from app.models.enums import FileKind, FormFieldType, FormType, OperationType, ResultType, TaskItemStatus
from app.models.form import (
    ArchiveFormAttachment,
    ArchiveFormField,
    ArchiveFormInstance,
    ArchiveFormPdf,
    ArchiveFormVersion,
)
from app.models.maintenance import MaintenanceItem
from app.repositories import audit_repository, system_config_repository, task_repository, user_repository
from app.services import conversion_engine, docx_font, form_service, pdf_render_cache, task_service
from app.services import form_field_layout as field_layout
from app.services.conversion_engine import validate_pdf
from app.services.file_service import build_object_key
from app.services.form_template_layout import force_a4_page

logger = get_logger(__name__)

MODULE = "form_pdf"
TARGET_TYPE = "archive_form_pdf"
PDF_OBJECT_KIND = str(FileKind.PDF)
CONVERSION_TIMEOUT_KEY = "conversion.timeout_seconds"
# Phase 62：唯一键冲突时的重试上限（并发同号 / 历史空洞都会落到这里）
PDF_NO_MAX_ATTEMPTS = 5


async def _conversion_timeout(session: AsyncSession) -> int:
    raw = await system_config_repository.get_effective(session, CONVERSION_TIMEOUT_KEY)
    try:
        value = int(raw or 180)
    except (TypeError, ValueError):
        value = 180
    return max(10, min(value, 3600))
# MVP 渲染一律走合成版式；`template_path` 的原版填充在模板存在时尽力匹配（失败即回退合成）。
# Phase 208：原 `_TEMPLATE_MATCH_MIN = 2`（"至少命中 2 列就算匹配"）已废除 ——
# 表 21-2 的 6 个字段里只有「起止时间」对得上表头，却因为这条下限被当成"匹配成功"，
# 数据写进错位的列。判据改为「所有可见列必须命中」，见 `fill_template`。


# --------------------------------------------------------------------------- #
# 纯函数：命名与列装配
# --------------------------------------------------------------------------- #
_UNSAFE_FILENAME = re.compile(r'[\\/:*?"<>|\r\n]+')


def sanitize_filename_part(text_value: str) -> str:
    """档案化文件名分段的清洗（去除路径非法字符与首尾空白）。"""
    return _UNSAFE_FILENAME.sub("", text_value or "").strip()


def build_pdf_file_name(
    *,
    year: int,
    term: int,
    form_no: str,
    form_name: str,
    responsible_name: str | None,
) -> str:
    """`{学年}_{学期}_{表号}_{表名}[_负责人].pdf`，如
    `2026-2027_第一学期_18-1_教师授课情况_张三.pdf`。"""
    parts = [
        f"{year}-{year + 1}",
        task_service.term_name(term),
        form_no,
        form_name,
    ]
    if responsible_name:
        parts.append(responsible_name)
    return "_".join(sanitize_filename_part(p) for p in parts) + ".pdf"


def build_pdf_no(*, year: int, form_no: str, seq: int) -> str:
    """`PDF-{学年}-{表号}-{序号}`，如 `PDF-2026-18-1-000001`。"""
    return f"PDF-{year}-{sanitize_filename_part(form_no)}-{seq:06d}"


def _pdf_no_prefix(*, year: int, form_no: str) -> str:
    """`PDF-{学年}-{表号}-`：序号之前的那一段（与 `build_pdf_no` 同口径，供取最大序号用）。"""
    return f"PDF-{year}-{sanitize_filename_part(form_no)}-"


def _pdf_column(
    key: str, label: str, options: dict[str, Any] | None
) -> dict[str, Any] | None:
    """单个字段 → 可见列；`pdf_hide` 的字段返回 `None`（可见列的唯一口径）。"""
    data = field_layout.options_mapping(options)
    if data.get("pdf_hide"):
        return None
    return {
        "key": key,
        "label": str(data.get("pdf_label") or label),
        "merge_with": data.get("pdf_merge_with"),
        "format": data.get("pdf_format"),
    }


def pdf_columns(fields: list[ArchiveFormField]) -> list[dict[str, Any]]:
    """PDF 表格的可见列：应用 `pdf_hide` / `pdf_label` / `pdf_merge_with` / `pdf_format`。

    网页负责好用（如表18-1 学时拆理论/实验两列），PDF 负责规范（合并回原版式
    `74（48/26）`）：合并配置写在**保留列**的 options 上。
    """
    columns: list[dict[str, Any]] = []
    for field in fields:
        column = _pdf_column(field.key, field.label, field.options)
        if column is not None:
            columns.append(column)
    return columns


def pdf_columns_of_specs(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """种子配置（`SEED_FORM_FIELDS` 的 dict 列表）→ 可见列。

    Phase 208：审计脚本离线核对「可见列 vs 源表表头」时必须与渲染器**同一口径**
    （`pdf_hide` / `pdf_label` 都算进去），否则会出现「审计说没事、PDF 却填不进去」。
    """
    columns: list[dict[str, Any]] = []
    for spec in specs:
        column = _pdf_column(
            str(spec.get("key") or ""), str(spec.get("label") or ""), spec.get("options")
        )
        if column is not None:
            columns.append(column)
    return columns


def _cell_text(column: dict[str, Any], row: dict[str, Any]) -> str:
    if column["merge_with"] and column["format"]:
        values = {**{k: "" for k in row}, **{k: _plain(v) for k, v in row.items()}}
        try:
            return column["format"].format(**values)
        except (KeyError, IndexError):
            return _plain(row.get(column["key"]))
    return _plain(row.get(column["key"]))


def _plain(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    # Phase 241：附件列（`field_type='attachment'`）的单元格存的是
    # `{"attachment_id": 91, "file_name": "…pdf", "file_size": 123}` ——
    # 归档 PDF 上只出**文件名**（用户口径）；直接 str(dict) 会打出一坨 Python 字面量。
    # 没有 file_name 的 dict（异常/半成品数据）一律出空串，绝不让 `{}` 进 PDF。
    if isinstance(value, dict):
        name = value.get("file_name")
        return str(name) if name else ""
    return str(value)


# --------------------------------------------------------------------------- #
# 纯函数：DOCX 渲染（合成版式 + 模板追加）
# --------------------------------------------------------------------------- #
def _add_title(doc: Any, form_no: str, form_name: str) -> None:
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run(f"表{form_no}　{form_name}")
    run.bold = True
    run.font.size = Pt(16)


def _add_meta(doc: Any, meta: dict[str, Any]) -> None:
    doc.add_paragraph(
        f"学年：{meta['year_label']}　　学期：{meta['term_label']}"
    )
    doc.add_paragraph(
        f"学院：{meta.get('college') or '—'}　　教研室：{meta.get('department') or '—'}"
        f"　　填表人：{meta.get('responsible') or '—'}"
    )


def _prepare_table_layout(doc: Any, table: Any, column_count: int) -> None:
    """宽表自动改横向、压缩边距和字号，避免 PDF 裁切。"""
    if column_count >= 6 and doc.sections:
        section = doc.sections[0]
        if section.orientation != WD_ORIENT.LANDSCAPE:
            section.orientation = WD_ORIENT.LANDSCAPE
            section.page_width, section.page_height = section.page_height, section.page_width
        section.left_margin = Inches(0.35)
        section.right_margin = Inches(0.35)
        section.top_margin = Inches(0.4)
        section.bottom_margin = Inches(0.4)
    section = doc.sections[0] if doc.sections else None
    available_width = None
    if section is not None:
        available_width = section.page_width - section.left_margin - section.right_margin
    table.autofit = False
    table.allow_autofit = False
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    font_size = Pt(7 if column_count >= 9 else 8 if column_count >= 7 else 9)
    column_width = int(available_width / column_count) if available_width and column_count else None
    if column_width:
        for column in table.columns:
            column.width = column_width
    for row in table.rows:
        for index, cell in enumerate(row.cells):
            if column_width and index < column_count:
                cell.width = column_width
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_before = Pt(0)
                paragraph.paragraph_format.space_after = Pt(0)
                for run in paragraph.runs:
                    run.font.size = font_size


def _add_row_table(doc: Any, columns: list[dict[str, Any]], rows: list[dict[str, Any]]) -> None:
    table = doc.add_table(rows=1, cols=len(columns))
    table.style = "Table Grid"
    _prepare_table_layout(doc, table, len(columns))
    for index, column in enumerate(columns):
        cell = table.rows[0].cells[index]
        cell.text = column["label"]
        cell.paragraphs[0].runs[0].bold = bool(cell.paragraphs[0].runs)
    for row in rows:
        cells = table.add_row().cells
        for index, column in enumerate(columns):
            cells[index].text = _cell_text(column, row)


def _add_matrix_table(doc: Any, field: ArchiveFormField, content: dict[str, Any]) -> None:
    options = field_layout.options_mapping(field.options)
    columns = [str(c) for c in options.get("columns") or []]
    rows = [str(r) for r in options.get("rows") or []]
    cells_map = content.get("cells") or {}
    # 区块标题（多矩阵/多区块时区分人数版/学时版等；单矩阵表标题=字段名）
    doc.add_paragraph().add_run(str(field.label)).bold = True
    table = doc.add_table(rows=len(rows) + 1, cols=len(columns) + 1)
    table.style = "Table Grid"
    table.rows[0].cells[0].text = "项目"
    for index, column in enumerate(columns, start=1):
        table.rows[0].cells[index].text = column
    for row_index, row_label in enumerate(rows, start=1):
        table.rows[row_index].cells[0].text = row_label
        for col_index, column in enumerate(columns, start=1):
            table.rows[row_index].cells[col_index].text = _plain(
                cells_map.get(f"{row_label}__{column}")
            )


# --------------------------------------------------------------------------- #
# Phase 63：结构化富文本（Markdown → DOCX）
# --------------------------------------------------------------------------- #
# 富文本字段约定：字段配置 `options.editor == "markdown"`，内容仍是**字符串**
# （Markdown 源文本），不改数据库字段类型约束、不新增字段类型。
# 渲染策略：**自研极简 Markdown 解析**（只认白名单块/行内语法），避免引入 HTML 中间层。
# **行内 HTML 只认白名单里的两个标签**（2026-10-14 用户裁决 1/2）：`<u>` 与
# `<span style="color:…;font-size:…">`，分别渲染成 DOCX run 的下划线 / 颜色 / 字号；
# 白名单外的原始 HTML（`<script>`、`style="position:…"` 等）仍按**纯文本**输出，
# 不执行、不成标签 —— 故仍无需引入 HTML 清洗依赖。
# 行内标记：`code`、**粗体**、*斜体*、~~删除线~~、[文本](链接)、<u>下划线</u>、
# <span style="color:…;font-size:…">颜色/字号</span>
_INLINE_CODE = re.compile(r"`([^`]+)`")
_INLINE_LINK = re.compile(r"\[([^\]]*)\]\(([^)]+)\)")
_INLINE_BOLD = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_INLINE_ITALIC = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)|(?<!_)_([^_\n]+)_(?!_)")
_INLINE_STRIKE = re.compile(r"~~(.+?)~~")
_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_ULIST = re.compile(r"^\s*[-*+]\s+(.*)$")
_MD_OLIST = re.compile(r"^\s*(\d+)[.)]\s+(.*)$")
_MD_QUOTE = re.compile(r"^\s*>\s?(.*)$")
_MD_HR = re.compile(r"^\s*([-*_])\s*\1\s*\1[\s\1]*$")
_MD_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")

# --------------------------------------------------------------------------- #
# 行内 HTML 白名单（2026-10-14 用户裁决 1 / 2）
#
# 存储格式见 `docs/当前口径.md` §5.1：下划线 = `<u>`；颜色 / 字号 = `<span style="…">`。
# 只认这两个标签，且 `<span>` 只认 `style` 里的 `color` / `font-size` 两个属性 ——
# **白名单外**的属性（如 `position:absolute`）被丢弃，但 span 外壳照去（文字保留），
# 与前端 Tiptap 钩子（`tiptapRichText.ts` 的 `renderMarkdown` 判空）行为一致。
# --------------------------------------------------------------------------- #
_INLINE_U = re.compile(r"<u>(.*?)</u>")
_INLINE_SPAN = re.compile(r'<span\s+style="([^"]*)">(.*?)</span>')
# `style` 内的白名单属性；值形态：`#rrggbb` / `rgb(r,g,b)` / 命名色 / 字号+单位（pt、px）
_SPAN_COLOR = re.compile(
    r"color\s*:\s*(#[0-9a-fA-F]{3,8}|rgb\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}\s*\)|[A-Za-z]+)",
    re.IGNORECASE,
)
_SPAN_FONT_SIZE = re.compile(r"font-size\s*:\s*(\d+(?:\.\d+)?)(pt|px)", re.IGNORECASE)
_SIZE_TOKEN = re.compile(r"^(\d+(?:\.\d+)?)(pt|px)$", re.IGNORECASE)

# --------------------------------------------------------------------------- #
# 块级内联 HTML 白名单（Phase 114-C，2026-10-14 裁决；口径 `docs/当前口径.md` §5.5）
#
# 段落级属性在 Markdown 里**没有语法** → 走 `<p style="…">`（块级 shell 也是内联 HTML）。
# 与行内白名单的**关键差别**：`<p style>` 与 `</p>` **可能跨行** → 必须**块级扫描**，
# 不能沿用逐行判断（`_add_markdown` 原本是逐行的，这是本批唯一的架构性改动）。
# Phase 125：同一套块扫描也吃 `<h1…h6 style="…">` —— 带段落属性的**标题**同理没法用 Markdown
# 语法表达（`## ` 没有属性位），故与 `<p style>` **完全同构**（见 `_consume_block_heading`）。
#
# **值域定死**（不给自由值 —— 自由值会让归档件版式失控）：白名单外的 style 一律**忽略**
# （不报错、不留字面、文本照常保留）。
# --------------------------------------------------------------------------- #
# `<p … style="…">`：允许 style 之前/之后还有别的属性（宽容），但**必须**带 style。
_MD_P_OPEN = re.compile(r"^<p\b[^>]*?style\s*=\s*([\"'])(.*?)\1[^>]*>", re.IGNORECASE)
_MD_P_CLOSE = re.compile(r"</p\s*>", re.IGNORECASE)
# `<h1 …>`–`<h6 …>` 的**块级**开口 / 收尾（与 `<p style>` 同构）—— 见 `_consume_block_heading`。
# ⚠️ 只认**带 style** 的形态：无 style 的 `<h2>` 属白名单外原始 HTML，仍按**纯文本**输出。
_MD_H_OPEN = re.compile(r"^<h([1-6])\b[^>]*?style\s*=\s*([\"'])(.*?)\2[^>]*>", re.IGNORECASE)
_MD_H_CLOSE = re.compile(r"</h([1-6])\s*>", re.IGNORECASE)

_BLOCK_ALIGN: dict[str, Any] = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
}
# 缩进三档：0.5 / 1 / 1.5 英寸（同 Word「增加缩进」）—— 用 **pt** 而非 em/inch，
# 与前端存储写法逐字对应（`margin-left:36pt` → `Pt(36)` → twips 720）。
_BLOCK_INDENT_PT: dict[str, float] = {"36pt": 36.0, "72pt": 72.0, "108pt": 108.0}
# 行距三档：python-docx 的浮点赋值 → `w:line = 240 × 倍数`（单倍 = 240）。
_BLOCK_LINE_SPACING: dict[str, float] = {"1": 1.0, "1.5": 1.5, "2": 2.0}
# **首行缩进**（2026-10-16 新增；Phase 183 取消两档上限）→ `w:ind w:firstLine`（twips，1pt = 20）。
# ⚠️ 与 `_BLOCK_INDENT_PT`（`margin-left` → `w:ind w:left`）是**两种能力**：
# 整段缩进把每一行（含折行）都推右；**首行缩进只推第一行**。
#
# Phase 183 起不再枚举 `{"12pt", "24pt"}`，而是**按单步规则解析**（同一份规则在前端
# `tiptapRichText.firstLineIndentLevelFromCss` 里逐字对应）：
#   `1 字符 = 12pt` → 合法值 = 12pt 的**整数倍**，范围 `(0, 396pt]`（最多 33 个字符）。
# 这样 3 档以后（36 / 48 / … / 396pt）才不会在归档 PDF 里被**静默丢掉**。
# 上限 396pt 与字号上限 400pt 同量级，防误操作 / 恶意数据把版式撑爆。
_BLOCK_FIRST_LINE_STEP_PT = 12.0
_BLOCK_FIRST_LINE_MAX_PT = 396.0
# 只认 `<数字>pt`：`2em` / `40pt`（非整档）/ `420pt`（超上限）/ `0pt`（零档）一律忽略。
_MD_PT_VALUE = re.compile(r"^(\d+(?:\.\d+)?)pt$")


def _first_line_indent_pt(token: str) -> float | None:
    """`text-indent` 的值 → 首行缩进 pt（**不合法返回 `None`**，调用方跳过）。

    三条判据缺一不可：`> 0`（零档不产出声明）、`<= 396`（上限）、**是 12 的整数倍**。
    与前端 `firstLineIndentLevelFromCss()` 同规则 —— 前端认了后端不认，就会出现
    「工具栏显示已缩进、归档 PDF 却没缩」的静默漂移。
    """
    match = _MD_PT_VALUE.match(token)
    if match is None:
        return None
    value = float(match.group(1))
    if value <= 0 or value > _BLOCK_FIRST_LINE_MAX_PT:
        return None
    # 浮点除法的余数判断：`36.0 / 12.0 = 3.0` 精确，但 `10.5pt` 这类会留小数，故用取整比对
    if abs(value / _BLOCK_FIRST_LINE_STEP_PT - round(value / _BLOCK_FIRST_LINE_STEP_PT)) > 1e-9:
        return None
    return value

# 命名色白名单：CSS 基础色 + 常用扩展。**不在表里的名字不设颜色**（文字照常输出）。
_CSS_COLORS = {
    "black": "000000",
    "silver": "C0C0C0",
    "gray": "808080",
    "grey": "808080",
    "white": "FFFFFF",
    "maroon": "800000",
    "red": "FF0000",
    "purple": "800080",
    "fuchsia": "FF00FF",
    "magenta": "FF00FF",
    "green": "008000",
    "lime": "00FF00",
    "olive": "808000",
    "yellow": "FFFF00",
    "navy": "000080",
    "blue": "0000FF",
    "teal": "008080",
    "aqua": "00FFFF",
    "cyan": "00FFFF",
    "orange": "FFA500",
    "pink": "FFC0CB",
    "brown": "A52A2A",
    "gold": "FFD700",
}

# 样式标签前缀：用前缀把「属性型样式」塞进既有的 `set[str]` 样式集（不改 token 形状）
_STYLE_COLOR_PREFIX = "color:"
_STYLE_SIZE_PREFIX = "size:"


def _css_color_to_hex(value: str) -> str | None:
    """颜色值 → 6 位十六进制（大写）。**认不出返回 `None`**（调用方跳过，不设颜色）。"""
    raw = (value or "").strip()
    if raw.startswith("#"):
        digits = raw[1:]
        if len(digits) == 3:
            digits = "".join(char * 2 for char in digits)
        if len(digits) in (6, 8) and all(char in "0123456789abcdefABCDEF" for char in digits):
            return digits[:6].upper()
        return None
    rgb = re.fullmatch(
        r"rgb\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)", raw, re.IGNORECASE
    )
    if rgb:
        channels = [int(group) for group in rgb.groups()]
        if any(channel > 255 for channel in channels):
            return None
        return "".join(f"{channel:02X}" for channel in channels)
    return _CSS_COLORS.get(raw.lower())


def _size_to_pt(value: str) -> float | None:
    """字号 token（`20pt` / `18px`）→ pt。`px` 按 CSS 96dpi 换算（1px = 0.75pt）。"""
    match = _SIZE_TOKEN.match((value or "").strip())
    if match is None:
        return None
    amount = float(match.group(1))
    if amount <= 0:
        return None
    return min(amount * 0.75, 400.0) if match.group(2).lower() == "px" else min(amount, 400.0)


def _span_style_tags(style_attr: str) -> set[str]:
    """`<span style="…">` 的 style 属性 → 白名单内的样式标签集（空 = 没有可用属性）。"""
    tags: set[str] = set()
    if not style_attr:
        return tags
    color = _SPAN_COLOR.search(style_attr)
    if color is not None and _css_color_to_hex(color.group(1)) is not None:
        tags.add(_STYLE_COLOR_PREFIX + color.group(1).strip())
    size = _SPAN_FONT_SIZE.search(style_attr)
    if size is not None:
        tags.add(_STYLE_SIZE_PREFIX + size.group(1) + size.group(2).lower())
    return tags


def _resolve_tag(tag: str, *group_indexes: int) -> Callable[[re.Match[str]], tuple[str, set[str]]]:
    """取「第一个非空捕获组」当内层文本，并**附加**一个样式标签。

    用于全部字面量标记：`code` / `bold` / `strike` / `italic` / `underline`
    （其中 `_INLINE_ITALIC` 与 `_INLINE_BOLD` 各有**两个**捕获组，取第一个非空的）。
    """

    def resolve(match: re.Match[str]) -> tuple[str, set[str]]:
        inner = next((match.group(index) for index in group_indexes if match.group(index)), "")
        return inner, {tag}

    return resolve


def _resolve_span(match: re.Match[str]) -> tuple[str, set[str]]:
    """`<span style="…">text</span>` → (text, 白名单内的样式标签)。"""
    return (match.group(2) or ""), _span_style_tags(match.group(1) or "")




def is_markdown_field(field: Any) -> bool:
    """字段是否启用结构化富文本（`options.editor == "markdown"`）。"""
    return field_layout.is_markdown_options(getattr(field, "options", None))


def _set_paragraph_font(paragraph: Any, size: int | None = None) -> None:
    if size is None:
        return
    for run in paragraph.runs:
        run.font.size = Pt(size)


def _add_inline_runs(paragraph: Any, text_value: str) -> None:
    """把一行行内标记解析成带样式的 runs。

    覆盖 Markdown 行内标记（粗体 / 斜体 / 删除线 / 等宽）与**白名单内的内联 HTML**：
    `<u>` → 下划线；`<span style="color:…;font-size:…">` → 颜色 / 字号
    （见 `docs/当前口径.md` §5.1 / §5.2）。
    """
    tokens = _split_inline(text_value)
    for content, style in tokens:
        if not content:
            continue
        run = paragraph.add_run(content)
        if "code" in style:
            # Phase 174：原本是 Consolas（等宽），学校要求整份档案统一宋体 —— 行内 code 也不例外
            docx_font.apply_run_font(run)
            run.font.size = Pt(9.5)
        if "bold" in style:
            run.bold = True
        if "italic" in style:
            run.italic = True
        if "strike" in style:
            run.font.strike = True
        if "underline" in style:
            run.font.underline = True
        color_tag = next((tag for tag in style if tag.startswith(_STYLE_COLOR_PREFIX)), None)
        if color_tag is not None:
            hex_color = _css_color_to_hex(color_tag[len(_STYLE_COLOR_PREFIX) :])
            if hex_color is not None:
                run.font.color.rgb = RGBColor.from_string(hex_color)
        size_tag = next((tag for tag in style if tag.startswith(_STYLE_SIZE_PREFIX)), None)
        if size_tag is not None:
            size_pt = _size_to_pt(size_tag[len(_STYLE_SIZE_PREFIX) :])
            if size_pt is not None:
                run.font.size = Pt(size_pt)


def _split_inline(text_value: str) -> list[tuple[str, set[str]]]:
    """行内标记 → [(文本, 样式集)]。

    单遍扫描、**不递归**：按出现位置从前往后吃掉最外层的标记（`code` / `<u>` /
    `<span style>` / **粗** / ~~删~~ / *斜* / [文字](链接)），命中后把**内层文本**再迭代一遍，
    把样式并集传下去。这样 `**a *b* c**` 这种嵌套也能得到 `b = bold+italic`，
    而不会互相吞标记。

    样式集里除字面量（`bold` / `italic` / `strike` / `code` / `underline`）外，
    还有**带前缀的属性型样式**：`color:#ff0000`、`size:20pt`（见 `_STYLE_*_PREFIX`）。
    """
    # link → 只保留文字、丢弃 URL（DOCX 超链接要建关系表，本期不做，避免外链注入）
    text_value = _INLINE_LINK.sub(r"\1", text_value)
    pending: list[tuple[str, set[str]]] = [(text_value, set())]
    out: list[tuple[str, set[str]]] = []
    patterns: tuple[
        tuple[re.Pattern[str], Callable[[re.Match[str]], tuple[str, set[str]]]], ...
    ] = (
        (_INLINE_CODE, _resolve_tag("code", 1)),
        (_INLINE_BOLD, _resolve_tag("bold", 1, 2)),
        (_INLINE_STRIKE, _resolve_tag("strike", 1)),
        (_INLINE_ITALIC, _resolve_tag("italic", 1, 2)),
        (_INLINE_U, _resolve_tag("underline", 1)),
        (_INLINE_SPAN, _resolve_span),
    )
    while pending:
        content, styles = pending.pop(0)
        # 找**最靠前**的一个标记（同位置时按 patterns 顺序取）
        earliest: tuple[int, int, set[str], str] | None = None
        for pattern, resolve in patterns:
            match = pattern.search(content)
            if match is None:
                continue
            start = match.start()
            if earliest is None or start < earliest[0]:
                inner, extra = resolve(match)
                earliest = (start, match.end(), extra, inner)
        if earliest is None:
            out.append((content, styles))
            continue
        start, end, extra, inner = earliest
        if start > 0:
            out.append((content[:start], set(styles)))
        pending.insert(0, (inner, styles | extra))
        if end < len(content):
            pending.insert(1, (content[end:], set(styles)))
    return out


def _split_table_row(line: str) -> list[str]:
    cells = line.strip().strip("|").split("|")
    return [cell.strip() for cell in cells]


def _add_markdown_table(doc: Any, header: list[str], body: list[list[str]]) -> None:
    table = doc.add_table(rows=1, cols=max(1, len(header)))
    table.style = "Table Grid"
    for index, label in enumerate(header):
        cell = table.rows[0].cells[index]
        cell.text = ""
        _add_inline_runs(cell.paragraphs[0], label or "")
        for run in cell.paragraphs[0].runs:
            run.bold = True
    for body_row in body:
        cells = table.add_row().cells
        for index in range(len(header)):
            cell = cells[index]
            cell.text = ""
            _add_inline_runs(cell.paragraphs[0], body_row[index] if index < len(body_row) else "")


def _add_code_block(doc: Any, lines: list[str]) -> None:
    for line in lines:
        paragraph = doc.add_paragraph()
        run = paragraph.add_run(line if line else " ")
        # Phase 174：代码块也从 Consolas 改宋体（学校要整份档案统一宋体；
        # 原来 Consolas 缺中文，混排时中文又会掉回主题字体）
        docx_font.apply_run_font(run)
        run.font.size = Pt(9)
        paragraph.paragraph_format.left_indent = Inches(0.25)


def _heading_size_pt(level: int) -> int:
    """标题档位 → 字号（pt）。**三档 16 / 14 / 12**。

    ⚠️ **已知塌陷**（登记项，不是能力）：前端 `h1`–`h6` **6 档**，后端只有 **3 档** ——
    `h4` / `h5` / `h6` 与 `h3` **同渲染**。2026-10-16 按用户决定**保留**（改档位会动归档件版式）。
    契约钉在 `tests/test_phase125_heading_layout.py::test_heading_levels_collapse_to_three_sizes`。

    纯语法标题（`## `）与块级标题（`<h2 style="…">`）**共用本函数** —— 同一档位不许两处各写一份。
    """
    if level <= 1:
        return 16
    if level == 2:
        return 14
    return 12


def _apply_block_style(paragraph: Any, style_attr: str) -> None:
    """`<p style="…">` / `<hN style="…">` 的 style → DOCX **段落**属性（白名单外**静默忽略**）。

    口径见 `docs/当前口径.md` §5.5。白名单外的声明（`position` / `background` / `text-align:justify`
    / `margin-left:40pt` / `text-indent:2em` …）一律丢掉，**不报错、不留字面** —— 段落文字照常保留。

    ⚠️ 四个维度里有**两种值域语义**，别混：
    - `text-align` / `margin-left` / `line-height` = **枚举定值**（键查表）；
    - `text-indent` = **单步规则**（Phase 183 起 `12pt` 的任意整数倍，`(0, 396pt]`）——
      故它不走 `in` 判断，而是 `_first_line_indent_pt()` 解析。
    """
    for declaration in (style_attr or "").split(";"):
        name, separator, raw_value = declaration.partition(":")
        if not separator:
            continue
        key = name.strip().lower()
        token = raw_value.strip().lower()
        if key == "text-align" and token in _BLOCK_ALIGN:
            paragraph.alignment = _BLOCK_ALIGN[token]
        elif key == "margin-left" and token in _BLOCK_INDENT_PT:
            # `Pt(36)` → `w:ind w:left="720"`（1pt = 20 twips）
            paragraph.paragraph_format.left_indent = Pt(_BLOCK_INDENT_PT[token])
        elif key == "line-height" and token in _BLOCK_LINE_SPACING:
            # 浮点赋值 → `w:spacing w:line="240 × 倍数"`（单倍 = 240）
            paragraph.paragraph_format.line_spacing = _BLOCK_LINE_SPACING[token]
        elif key == "text-indent":
            # **首行缩进**（2026-10-16 新增；Phase 183 连续档位）→ `w:ind w:firstLine`（1pt = 20 twips）；
            # 与 `margin-left`（`w:ind w:left`）**共用同一个 `<w:ind>` 元素**，互不干扰。
            first_line_pt = _first_line_indent_pt(token)
            if first_line_pt is not None:
                paragraph.paragraph_format.first_line_indent = Pt(first_line_pt)


def _consume_block_paragraph(lines: list[str], index: int) -> tuple[str, str, int, str] | None:
    """从 `lines[index]` 起吃掉一个 `<p style="…">…</p>` 块（**可跨行**）。

    返回 `(style 属性, 段内文本, 下一行下标, 收尾标签之后的残余)`；开口标签不成立时返回 `None`
    （交回逐行分支，标签按**纯文本**输出）。

    - **只处理最外层一层**：段内若还有 `<p style>`，当**字面文本**交给 `_add_inline_runs`；
    - 收尾标签之后同一行还有文本时，由调用方把那截**塞回行流**当新行 —— 不丢内容；
    - **找不到收尾标签 → 整体退化**（返回 `None`），与「未闭合 `<u>` 按纯文本输出」同口径。
    """
    opener = _MD_P_OPEN.match(lines[index].strip())
    if opener is None:
        return None
    style_attr = opener.group(2)
    rest = lines[index].strip()[opener.end() :]
    closer = _MD_P_CLOSE.search(rest)
    if closer is not None:
        # 单行形态（前端 `renderMarkdown` 的规范产出）
        return style_attr, rest[: closer.start()].strip(), index + 1, rest[closer.end() :]
    parts = [rest]
    cursor = index + 1
    while cursor < len(lines):
        closer = _MD_P_CLOSE.search(lines[cursor])
        if closer is not None:
            parts.append(lines[cursor][: closer.start()])
            # 段内文本**掐掉首尾空白与换行** —— 跨行写法里的缩进 / 收尾换行不是内容
            return style_attr, "\n".join(parts).strip(), cursor + 1, lines[cursor][closer.end() :]
        parts.append(lines[cursor])
        cursor += 1
    return None


def _consume_block_heading(lines: list[str], index: int) -> tuple[int, str, str, int, str] | None:
    """从 `lines[index]` 起吃掉一个 `<h1…h6 style="…">…</h1…h6>` 块（**可跨行**）。

    **逐行照抄 `_consume_block_paragraph`**（同一套跨行规则，只是多了标题档位）：

    返回 `(档位, style 属性, 段内文本, 下一行下标, 收尾标签之后的残余)`；开口标签不成立时返回
    `None`（交回逐行分支，标签按**纯文本**输出）。

    ## 为什么必须有这条分支

    Markdown 标题语法 `## 标题` **没有属性位** ⇒ 带段落属性的标题**只能存 HTML 块级形态**：

    | 形态 | 何时产出 |
    |---|---|
    | `## 标题` | 三维全零（无属性）—— 既有形态，**逐字不变** |
    | `<h2 style="text-align:center">标题</h2>` | 有属性 —— Phase 125 A1 起的**新增形态** |

    这套逻辑与 `<p style="…">`（Phase 114-C）**完全同构** —— 值域、顺序、跨行、退化四条规矩一致。

    - **只处理最外层一层**：标题内若还有 `<h2 style>`，当**字面文本**交给 `_add_inline_runs`；
    - 收尾标签之后同一行还有文本时，由调用方把那截**塞回行流**当新行 —— 不丢内容；
    - **找不到收尾标签 → 整体退化**（返回 `None`），与「未闭合 `<p style>`」同口径。
    """
    opener = _MD_H_OPEN.match(lines[index].strip())
    if opener is None:
        return None
    level = int(opener.group(1))
    style_attr = opener.group(3)
    rest = lines[index].strip()[opener.end() :]
    closer = _MD_H_CLOSE.search(rest)
    if closer is not None:
        # 单行形态（前端 `renderMarkdown` 的规范产出）
        return level, style_attr, rest[: closer.start()].strip(), index + 1, rest[closer.end() :]
    parts = [rest]
    cursor = index + 1
    while cursor < len(lines):
        closer = _MD_H_CLOSE.search(lines[cursor])
        if closer is not None:
            parts.append(lines[cursor][: closer.start()])
            # 段内文本**掐掉首尾空白与换行** —— 跨行写法里的缩进 / 收尾换行不是内容
            return (
                level,
                style_attr,
                "\n".join(parts).strip(),
                cursor + 1,
                lines[cursor][closer.end() :],
            )
        parts.append(lines[cursor])
        cursor += 1
    return None


def _add_markdown(doc: Any, text_value: str) -> None:
    """Markdown 源文本 → DOCX 块级元素（标题/段落/列表/引用/表格/代码/分隔线/块级 `<p style>`）。

    仅处理**结构化语法**；行内 HTML 只认白名单里的 `<u>` 与
    `<span style="color:…;font-size:…">`（2026-10-14 用户裁决 1/2，见 `docs/当前口径.md` §5）；
    **块级**另有 `<p style="text-align|margin-left|line-height|text-indent:…">`
    （2026-10-14 裁决 + 2026-10-16 首行缩进，见 §5.5）
    与 `<h1…h6 style="…">`（2026-10-16 裁决，Phase 125 —— 带属性的标题**只能**存 HTML 块级形态，
    因为 Markdown 的 `## ` 语法没有属性位；三维全零时仍是 `## 标题`，逐字不变）。
    白名单外的原始 HTML 仍按**纯文本**输出（不会执行、不会形成标签），因此无需再引入
    HTML 清洗依赖（不新增 `markdown` / `beautifulsoup4`）。
    """
    lines = (text_value or "").split("\n")
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        # 块级内联 HTML `<p style="…">…</p>`（**可跨行**）—— 必须在逐行分支之前判定
        block = _consume_block_paragraph(lines, index)
        if block is not None:
            style_attr, inner, next_index, tail = block
            paragraph = doc.add_paragraph()
            _apply_block_style(paragraph, style_attr)
            _add_inline_runs(paragraph, inner)
            if tail.strip():
                lines.insert(next_index, tail)
            index = next_index
            continue
        # 块级内联 HTML `<h1…h6 style="…">…</h1…h6>`（**可跨行**）—— 与 `<p style>` 同构
        heading_block = _consume_block_heading(lines, index)
        if heading_block is not None:
            level, style_attr, inner, next_index, tail = heading_block
            paragraph = doc.add_paragraph()
            # **先套标题样式**（加粗 + 三档字号），**再套**块级属性 —— 顺序反了字号会被 pPr 顶掉
            _add_inline_runs(paragraph, inner)
            for run in paragraph.runs:
                run.bold = True
            _set_paragraph_font(paragraph, _heading_size_pt(level))
            _apply_block_style(paragraph, style_attr)
            if tail.strip():
                lines.insert(next_index, tail)
            index = next_index
            continue
        # 代码块 ```lang ... ```
        if stripped.startswith("```"):
            index += 1
            code_lines: list[str] = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code_lines.append(lines[index])
                index += 1
            index += 1  # 跳过收尾 ```
            _add_code_block(doc, code_lines)
            continue
        # 表格：表头 + 分隔行
        if (
            "|" in line
            and index + 1 < len(lines)
            and _MD_TABLE_SEP.match(lines[index + 1])
        ):
            header = _split_table_row(line)
            body: list[list[str]] = []
            index += 2
            while index < len(lines) and "|" in lines[index]:
                body.append(_split_table_row(lines[index]))
                index += 1
            _add_markdown_table(doc, header, body)
            continue
        heading = _MD_HEADING.match(line)
        if heading:
            level = len(heading.group(1))
            paragraph = doc.add_paragraph()
            paragraph.add_run(heading.group(2).strip()).bold = True
            _set_paragraph_font(paragraph, _heading_size_pt(level))
            index += 1
            continue
        if _MD_HR.match(line):
            doc.add_paragraph("─" * 20)
            index += 1
            continue
        quote = _MD_QUOTE.match(line)
        if quote:
            paragraph = doc.add_paragraph()
            paragraph.paragraph_format.left_indent = Inches(0.35)
            run = paragraph.add_run("│ ")
            run.bold = True
            _add_inline_runs(paragraph, quote.group(1))
            for run in paragraph.runs[1:]:
                run.italic = True
            index += 1
            continue
        ordered = _MD_OLIST.match(line)
        unordered = _MD_ULIST.match(line)
        if ordered is not None:
            paragraph = doc.add_paragraph(style="List Number")
            _add_inline_runs(paragraph, ordered.group(2))
            index += 1
            continue
        if unordered is not None:
            paragraph = doc.add_paragraph(style="List Bullet")
            _add_inline_runs(paragraph, unordered.group(1))
            index += 1
            continue
        if not stripped:
            index += 1
            continue
        paragraph = doc.add_paragraph()
        _add_inline_runs(paragraph, line.rstrip())
        index += 1


def _add_flat_fields(doc: Any, fields: list[ArchiveFormField], content: dict[str, Any]) -> None:
    """平铺字段渲染：textarea 按换行拆分段落（长文本自动分页，标题行加粗）。

    Phase 63：字段配置 `options.editor == "markdown"` 时走**结构化 Markdown 渲染**
    （标题/列表/粗斜体/引用/表格/代码），不再是「把 `#` `**` 原样塞进段落」；
    未启用富文本的字段保持原逻辑，历史纯文本照旧。

    Phase 173：`options.pdf_label_mode == "hidden"` 的字段**只写正文、不写标题** ——
    这类字段的 `label` 是提示语的替代名（如「发展史内容」），原表框里本来就没有这一行，
    印上去会变成第二份标题。
    """
    for field in fields:
        if str(field.field_type) == "attachment":
            # Phase 154：表单附件字段已退役；历史字段一律跳过，避免 PDF 写「见附件清单」
            continue
        if not field_layout.pdf_label_hidden(getattr(field, "options", None)):
            doc.add_paragraph().add_run(field.label).bold = True
        raw = _plain(content.get(field.key))
        if is_markdown_field(field):
            _add_markdown(doc, raw or "—")
            continue
        for line in (raw or "—").split("\n"):
            line = line.rstrip()
            doc.add_paragraph(line if line else "")


def _size_text(size: int) -> str:
    """附件大小的人类可读文本（与前端 `formatAttachmentSize` 同口径）。"""
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{int(size or 0)} B"


def _save_docx_with_policy(doc: Any, *, form_no: str = "") -> bytes:
    """**DOCX 唯一出口**：保存前按区域统一字体，再做字节级自检。

    Phase 174 时这里叫 `_save_docx_with_simsun`，名字本身就写着「全文宋体」。
    Phase 185 起策略是**分区域**的（`docx_font.normalize_document_fonts`）：

    ```text
    正文 / 填写内容  → 宋体 SimSun
    源表标题段       → 楷体_GB2312（原样保留，模板里已按 run 写死）
    表号段 / 表头行  → 宋体 + 拉丁 Times New Roman
    ```

    为什么收成一个出口，而不是在每个 `add_run` 旁边写字体：
    动态内容有十来处入口（标题 / meta / 表头 / 矩阵 / 富文本 / 列表 / 页脚），
    漏一处 PDF 里就冒出一行错字体；而模板路径还有**模板自带的 run**（字段名、
    说明、落款）根本不在我们的代码里。统一在保存前扫全文，才能保证「一份不落」。

    自检（`foreign_fonts_in_docx`）只记日志不抛：渲染是用户请求链路，宁可交付
    一份有瑕疵的 PDF，也不能 500。
    """
    docx_font.normalize_document_fonts(doc)
    buffer = io.BytesIO()
    doc.save(buffer)
    data = buffer.getvalue()
    stray = docx_font.foreign_fonts_in_docx(data)
    if stray:
        logger.warning("docx_foreign_fonts form_no=%s fonts=%s", form_no, stray)
    return data


def _save_docx_with_simsun(doc: Any, *, form_no: str = "") -> bytes:
    """`_save_docx_with_policy` 的旧名字（Phase 174 遗留，调用方可继续用）。"""
    return _save_docx_with_policy(doc, form_no=form_no)


def render_attachment_list_docx(
    *,
    title: str,
    meta: dict[str, Any],
    attachments: list[dict[str, Any]],
    generated_at: datetime,
) -> bytes:
    """「附件清单」DOCX（Phase 88 §2.1）：**仅附件材料**提交时的归档产物。

    与表字段渲染（`render_docx_bytes`）并列的另一条渲染入口 —— 只要「材料 +
    附件快照」，不依赖任何在线表格 / 字段定义。
    """
    doc = Document()
    force_a4_page(doc.sections[0])
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = paragraph.add_run(title)
    run.bold = True
    run.font.size = Pt(16)
    doc.add_paragraph(f"生成时间：{generated_at.strftime('%Y-%m-%d %H:%M')}")
    _add_meta(doc, meta)
    columns: list[dict[str, Any]] = [
        {"key": "seq", "label": "序号", "merge_with": None, "format": None},
        {"key": "file_name", "label": "文件名", "merge_with": None, "format": None},
        {"key": "size_text", "label": "大小", "merge_with": None, "format": None},
        {"key": "uploaded_by_name", "label": "上传人", "merge_with": None, "format": None},
        {"key": "uploaded_at_text", "label": "上传时间", "merge_with": None, "format": None},
    ]
    _add_row_table(doc, columns, attachments)
    return _save_docx_with_policy(doc, form_no="attachment-list")


def render_docx_bytes(
    *,
    form_no: str,
    form_name: str,
    form_type: str,
    fields: list[ArchiveFormField],
    content: dict[str, Any],
    meta: dict[str, Any],
    generated_at: datetime,
) -> bytes:
    """合成标准版式 DOCX（无模板时的回退，也是模板匹配失败时的兜底）。"""
    doc = Document()
    force_a4_page(doc.sections[0])
    _add_title(doc, form_no, form_name)
    _add_meta(doc, meta)

    if form_type in form_service._ROW_TABLE_TYPES:  # noqa: SLF001 - 同包内协作
        columns = pdf_columns(fields)
        raw_rows = content.get("rows")
        rows = [r for r in raw_rows if isinstance(r, dict)] if isinstance(raw_rows, list) else []
        _add_row_table(doc, columns, rows)
    elif form_type == str(FormType.MATRIX):
        matrix_fields = [f for f in fields if str(f.field_type) == "matrix"] or fields[:1]
        # Phase 22.7：全部矩阵字段逐一渲染（表19 双矩阵 = 人数版 + 学时版）
        for field in matrix_fields:
            _add_matrix_table(doc, field, content)
    else:
        # composite 多区块（如表77）：先矩阵区块，再平铺字段
        for field in (f for f in fields if str(f.field_type) == "matrix"):
            _add_matrix_table(doc, field, content)
        visible = [
            f
            for f in fields
            if str(f.field_type)
            not in (str(FormFieldType.MATRIX), str(FormFieldType.ATTACHMENT))
        ]
        _add_flat_fields(doc, visible, content)

    _footer_paragraph(doc, meta, generated_at)
    return _save_docx_with_policy(doc, form_no=form_no)


def _normalize_label(text_value: str) -> str:
    """表头比对口径：**只去空白**。全角/半角括号、数字写法都不许猜 ——
    猜一次就会把「起止时间」配到「时间」、把「学时（理论/实验）」配到「学时」。"""
    return re.sub(r"\s+", "", text_value or "")


def locate_template_header(
    doc: Any, labels: list[str]
) -> tuple[Any | None, int, dict[str, int], int]:
    """在模板里找「最像表头的那一行」：返回 `(表格, 行号, 标签→列号, 命中数)`。

    Phase 208 抽出成纯函数：行式表填值、审计脚本的「行式表表头全覆盖」检查、
    round-trip 测试都要用同一个判定 —— 抄三份必然漂移（表 21-2 就是这么漏的）。
    """
    best: Any = None
    best_index = 0
    best_positions: dict[str, int] = {}
    best_score = 0
    for table in doc.tables:
        for row_index, row in enumerate(table.rows):
            positions: dict[str, int] = {}
            for cell_index, cell in enumerate(row.cells):
                label = _normalize_label(cell.text)
                if label and label not in positions:
                    positions[label] = cell_index
            score = sum(1 for label in labels if label in positions)
            if score > best_score:
                best, best_index, best_positions, best_score = table, row_index, positions, score
    return best, best_index, best_positions, best_score


def fill_template(doc: Any, columns: list[dict[str, Any]], rows: list[dict[str, Any]]) -> bool:
    """按表头标签定位列，清空模板示例行后填入真实数据。

    Phase 208：判据从「至少命中 2 列」收紧为 **所有可见列都必须命中真实表头**。
    放宽到 2 列时，表 21-2（4 个可见列里只有「起止时间」对得上）也会被当成"匹配成功"，
    于是数据写进错位的列 —— 比回退合成版更难发现。
    """
    labels = [_normalize_label(column["label"]) for column in columns]
    if not labels:
        return False
    best, best_index, best_positions, best_score = locate_template_header(doc, labels)
    if best is None or best_score < len(labels):
        return False

    _prepare_table_layout(doc, best, len(best.columns))
    serial_index = best_positions.get("序号")
    target_columns = [
        (index, best_positions[label])
        for index, label in enumerate(labels)
        if label in best_positions
    ]
    if not target_columns:
        return False

    data_rows = list(best.rows[best_index + 1 :])
    missing = len(rows) - len(data_rows)
    if missing > 0:
        for _ in range(missing):
            best.add_row()
        data_rows = list(best.rows[best_index + 1 :])

    # 清空模板自带的示例数据，保留行高与表格结构。
    for row in data_rows:
        for cell in row.cells:
            cell.text = ""

    for row_index, row_data in enumerate(rows):
        target_row = data_rows[row_index]
        if serial_index is not None and serial_index < len(target_row.cells):
            target_row.cells[serial_index].text = str(row_index + 1)
        for column_index, cell_index in target_columns:
            if cell_index < len(target_row.cells):
                target_row.cells[cell_index].text = _cell_text(columns[column_index], row_data)
    return True


# --------------------------------------------------------------------------- #
# Phase 173：按 `pdf_binding` 填原模板格子
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TemplateFillResult:
    """模板填充结果。

    `ok=True` 才允许交付「填充后的模板」；`ok=False` 时**丢弃模板**，
    改由调用方从空白 Document 重新合成 —— 绝不把合成内容追加到模板后面。
    """

    ok: bool
    applied: int = 0
    missing: list[str] = dataclass_field(default_factory=list)
    filled_keys: list[str] = dataclass_field(default_factory=list)


# v2 模板里的字段占位符：`{{field:history}}`
_PLACEHOLDER = re.compile(r"\{\{field:([A-Za-z0-9_\-]+)\}\}")


def _set_paragraph_text(paragraph: Any, text_value: str) -> None:
    """把段落文本换成 `text_value`（只清 run，保留段属性与书签）。"""
    for child in list(paragraph._p):
        if child.tag in (qn("w:r"), qn("w:hyperlink")):
            paragraph._p.remove(child)
    if text_value:
        paragraph.add_run(text_value)


def _insert_paragraph_after(paragraph: Any) -> Any:
    """在段落后面插一个空段（长文本/富文本占位要展开成多段）。"""
    from docx.text.paragraph import Paragraph

    new_element = copy.deepcopy(paragraph._p)
    for child in list(new_element):
        if child.tag in (qn("w:r"), qn("w:hyperlink")):
            new_element.remove(child)
    paragraph._p.addnext(new_element)
    return Paragraph(new_element, paragraph._parent)


def _placeholder_paragraphs(doc: Any) -> dict[str, Any]:
    """扫出 `key -> 段落`（含表格单元格里的段落；合并格按 tc 去重）。"""
    found: dict[str, Any] = {}

    def scan(paragraphs: Any) -> None:
        for paragraph in paragraphs:
            for match in _PLACEHOLDER.finditer(paragraph.text):
                found.setdefault(match.group(1), paragraph)

    scan(getattr(doc, "paragraphs", None) or [])

    def scan_table(table: Any) -> None:
        # `table._cells` 已按合并格去重（`row.cells` 会把同一个合并格重复返回，
        # 而 lxml 的元素代理 `id()` 会随垃圾回收被复用，拿它去重会漏掉整行）
        for cell in table._cells:  # noqa: SLF001 - python-docx 未暴露去重后的单元格列表
            scan(cell.paragraphs)
            for nested in cell.tables:
                scan_table(nested)

    for table in getattr(doc, "tables", None) or []:
        scan_table(table)
    return found


class _BlockSinkAfter:
    """**只在锚点段落之后追加**块元素的容器 —— 供 `_add_markdown()` 复用（Phase 176）。

    ## 为什么需要它

    `_add_markdown(doc, …)` 要求传入的对象有 `add_paragraph()` / `add_table()`，
    且**新块落在末尾**。这在 `Document` 与 `_Cell` 上都成立，但占位符路径的正文要落在
    **格子的中间**（表 26：「记 录：」段落下方是正文，再下面还有「记录人：」）——
    既不能清格（`_write_cell_text` 的做法会连记录人一起清掉），也不能追加到容器末尾。

    故这里包一层：先在容器默认位置建块，再 `addnext` 挪到游标之后，游标随之前移。
    这样 `_add_markdown()` **一行都不用改**，块顺序天然正确（无需事后重排）。

    ## 两条边界

    - `add_table()` 走容器的原生 `add_table` 再挪位（`Document` / `_Cell` 都有这个方法）；
    - `last_paragraph` 只在内层末块**是段落**时返回 —— 末块是表格时调用方不能往上 `add_run`。
    """

    def __init__(self, container: Any, anchor_paragraph: Any) -> None:
        self._container = container
        self._cursor: Any = anchor_paragraph._p
        self.inserted = 0

    def add_paragraph(self, text: str = "", style: Any = None) -> Any:
        paragraph = self._container.add_paragraph(text, style)
        self._cursor.addnext(paragraph._p)
        self._cursor = paragraph._p
        self.inserted += 1
        return paragraph

    def add_table(self, rows: int = 1, cols: int = 1) -> Any:
        table = self._container.add_table(rows=rows, cols=cols)
        self._cursor.addnext(table._tbl)
        self._cursor = table._tbl
        self.inserted += 1
        return table

    @property
    def last_paragraph(self) -> Any | None:
        """最后一个新块**是段落**时返回它（否则 `None`）。"""
        from docx.text.paragraph import Paragraph

        if self._cursor.tag != qn("w:p"):
            return None
        return Paragraph(self._cursor, self._container)


def _drop_paragraph(paragraph: Any) -> None:
    """删掉一个段落元素；单元格因此以表格收尾时补一个空段（Word 的结构要求）。"""
    element = paragraph._p
    parent = element.getparent()
    if parent is None:
        return
    parent.remove(element)
    if parent.tag != qn("w:tc"):
        return
    for child in reversed(list(parent)):
        if child.tag == qn("w:p"):
            return
        # 末尾是表格（或其它非段落块）→ 补空段，否则 Word 打不开这个格子
        parent.append(OxmlElement("w:p"))
        return


def _fill_placeholder_rich(
    paragraph: Any, *, before: str, after: str, text_value: str
) -> None:
    """`rich=True` 时的占位符填充（Phase 176）：正文按**块**渲染，前后固定文字照样保留。

    三条硬约束（见 `docs/phase176-rich-text-and-pdf.md` §2.1）：

    1. 前缀留在**原段落**（「记录人：」这类半句话不能被拆成两行）；
    2. 后缀接到**最后一个新块**的末尾（末块是表格时另起一段，不往 `w:tbl` 里塞 run）；
    3. 前缀为空时**整段删除** —— 否则正文前会多一个空行。
    """
    sink = _BlockSinkAfter(paragraph._parent, paragraph)
    _add_markdown(sink, text_value)
    if not sink.inserted:
        # 内容只有空白 → 一个块都没产出，退回纯文本（没有「末块」可接后缀）
        _set_paragraph_text(paragraph, f"{before}{text_value}{after}")
        return
    if before:
        _set_paragraph_text(paragraph, before)
    if after:
        last = sink.last_paragraph
        if last is not None:
            last.add_run(after)
        else:
            sink.add_paragraph(after)
    if not before:
        _drop_paragraph(paragraph)


def _fill_placeholder_paragraph(paragraph: Any, text_value: str, *, rich: bool) -> bool:
    """把段落里的 `{{field:key}}` 换成值，前缀（如「记录人：」）与后缀都保留。

    ⚠️ Phase 176 之前 `rich` **在函数体里一次都没被读** —— 富文本的 Markdown / 内联 HTML
    被当普通文本逐行 `add_run`，归档 PDF 于是直接印出 `<h1>` / `<p style=…>`。
    现在 `rich=True` 走 `_fill_placeholder_rich()`（块级渲染），`rich=False` **逐字保留旧行为**
    （历史纯文本零变化）。
    """
    full = paragraph.text
    match = _PLACEHOLDER.search(full)
    if match is None:
        return False
    before = full[: match.start()]
    after = full[match.end() :]
    if not text_value:
        _set_paragraph_text(paragraph, before + after)
        return True
    if rich:
        _fill_placeholder_rich(paragraph, before=before, after=after, text_value=text_value)
        return True
    lines = text_value.split("\n")
    _set_paragraph_text(paragraph, f"{before}{lines[0]}")
    anchor = paragraph
    for line in lines[1:]:
        anchor = _insert_paragraph_after(anchor)
        anchor.add_run(line)
    if after:
        anchor.add_run(after)
    return True



def _cell_at(table: Any, row: int, column: int) -> Any | None:
    """按网格坐标取格子；越界返回 `None`（配错坐标是配置问题，不是渲染崩溃）。"""
    try:
        return table.cell(row, column)
    except (IndexError, ValueError):
        return None


def _write_cell_text(cell: Any, text_value: str, *, rich: bool) -> None:
    """清空格子后写正文（`replace_cell_content` 的核心：提示语就此消失）。"""
    cell.text = ""
    first = cell.paragraphs[0]
    if rich:
        _add_markdown(cell, text_value or "")
        paragraphs = cell.paragraphs
        # `cell.text = ""` 留下一个空段，Markdown 又从新段开始 → 正文前会多一行
        if len(paragraphs) > 1 and not paragraphs[0].text.strip():
            element = paragraphs[0]._element
            element.getparent().remove(element)
        return
    for offset, line in enumerate((text_value or "").split("\n")):
        paragraph = first if offset == 0 else cell.add_paragraph()
        paragraph.add_run(line)


def _append_cell_text(cell: Any, text_value: str, *, rich: bool) -> None:
    """保留格子已有文字（如「等共　人」「讲评：」），把正文接在后面。

    非富文本**同段续写** —— 源表是「＿＿等共＿＿人」这种一句话里留白的格子，
    另起一段会读成两行；富文本是块级内容（标题/列表），只能新起段落。
    """
    if not text_value:
        return
    existing = cell.text.rstrip()
    if not existing:
        _write_cell_text(cell, text_value, rich=rich)
        return
    if rich:
        _add_markdown(cell, text_value)
        return
    # 已有文字的那一段保持不动，新内容接在同一段的末尾
    paragraph = cell.paragraphs[-1]
    for offset, line in enumerate(text_value.split("\n")):
        if offset:
            paragraph = cell.add_paragraph()
        paragraph.add_run(line)


def _fill_matrix_cells(
    table: Any,
    *,
    field: Any,
    binding: Any,
    content: dict[str, Any],
) -> bool:
    """`matrix_cell`：`row`/`column` 是表体左上角，按 options.rows/columns 顺序铺。

    `binding.columns` 非空时**按它逐个指定物理列**（与 options.columns 一一对应）——
    源表列数可能多于数据模型列数（表 11 的每个年龄档都是「人数 / %」两列，
    而数据模型只有人数一列），此时密排会把「人数」写进「%」列。
    """
    options = field_layout.options_mapping(getattr(field, "options", None))
    rows = [str(item) for item in (options.get("rows") or [])]
    columns = [str(item) for item in (options.get("columns") or [])]
    cells = content.get("cells")
    cells = cells if isinstance(cells, dict) else {}
    if not rows or not columns:
        return False
    target_columns = list(binding.columns) or list(
        range(binding.column, binding.column + len(columns))
    )
    if len(target_columns) < len(columns):
        return False
    if _cell_at(table, binding.row + len(rows) - 1, max(target_columns)) is None:
        return False
    for row_offset, row_name in enumerate(rows):
        for column_offset, column_name in enumerate(columns):
            cell = _cell_at(
                table, binding.row + row_offset, target_columns[column_offset]
            )
            if cell is None:
                return False
            text_value = _plain(cells.get(f"{row_name}__{column_name}"))
            # 空值**不覆写**：模板是每次渲染重新打开的，矩阵空格里可能还留着
            # 原始表的占位标记（表 19 表体首行就有 A/B/C/D/E），清掉反而不像原表。
            if not text_value:
                continue
            _write_cell_text(cell, text_value, rich=False)
    return True


def _fill_row_table(
    table: Any,
    *,
    field: Any,
    binding: Any,
    content: dict[str, Any],
) -> bool:
    """`row_table`：`row` 是表体首行，按 options.columns 顺序逐行写 `content.rows`。"""
    options = field_layout.options_mapping(getattr(field, "options", None))
    keys = [str(item) for item in (options.get("columns") or [])]
    raw_rows = content.get("rows")
    rows = [row for row in raw_rows if isinstance(row, dict)] if isinstance(raw_rows, list) else []
    if not keys or not rows:
        return False
    target_columns = list(binding.columns) or list(range(binding.column, binding.column + len(keys)))
    for row_offset, row_data in enumerate(rows):
        for key_offset, key in enumerate(keys):
            if key_offset >= len(target_columns):
                break
            cell = _cell_at(table, binding.row + row_offset, target_columns[key_offset])
            if cell is None:
                return False
            _write_cell_text(cell, _plain(row_data.get(key)), rich=False)
    return True


def fill_template_by_bindings(
    doc: Any,
    *,
    fields: list[Any],
    content: dict[str, Any],
) -> TemplateFillResult:
    """把字段内容写进模板：**先认占位符，再认坐标**。

    - v2 模板里插了 `{{field:key}}` 的，就地替换（能精确落在「记 录：」下面、
      也能接在「记录人：」后面，不受合并格坐标限制）；
    - 没占位符的退到 `pdf_binding` 坐标填格（v1 模板走这条，历史档案照样能填）。

    返回 `ok=False`（坐标越界 / 一个字段都没写成）时，调用方必须**丢弃模板**。
    没配绑定的字段不计入 `missing`：它们只是不出现在 PDF 里，
    属于「还没配绑定」，由审计脚本单独报，不该让整张表退化成合成版。
    """
    placeholders = _placeholder_paragraphs(doc)
    applied = 0
    missing: list[str] = []
    filled: list[str] = []
    bound = 0
    for field in fields:
        key = str(getattr(field, "key", ""))
        options = getattr(field, "options", None)
        binding = field_layout.pdf_binding_of(options)
        paragraph = placeholders.get(key)
        if binding is None and paragraph is None:
            continue
        bound += 1
        rich = field_layout.is_markdown_options(options)
        prefix = binding.prefix if binding is not None else ""
        suffix = binding.suffix if binding is not None else ""
        raw = _plain(content.get(key))
        text_value = f"{prefix}{raw}{suffix}" if raw else ""
        if paragraph is not None:
            done = _fill_placeholder_paragraph(paragraph, text_value, rich=rich)
        elif binding is not None:
            table = _table_at(doc, binding.table_index)
            done = table is not None
            if done and binding.mode == field_layout.MODE_MATRIX:
                done = _fill_matrix_cells(table, field=field, binding=binding, content=content)
            elif done and binding.mode == field_layout.MODE_ROW_TABLE:
                done = _fill_row_table(table, field=field, binding=binding, content=content)
            elif done and binding.mode == field_layout.MODE_APPEND:
                cell = _cell_at(table, binding.row, binding.column)
                done = cell is not None
                if done:
                    _append_cell_text(cell, text_value, rich=rich)
            elif done:
                cell = _cell_at(table, binding.row, binding.column)
                done = cell is not None
                if done:
                    _write_cell_text(cell, text_value, rich=rich)
        else:
            done = False
        if done:
            applied += 1
            filled.append(key)
        else:
            missing.append(key)
    ok = bound > 0 and not missing and applied > 0
    return TemplateFillResult(ok=ok, applied=applied, missing=missing, filled_keys=filled)


def _table_at(doc: Any, index: int) -> Any | None:
    tables = getattr(doc, "tables", None) or []
    if 0 <= index < len(tables):
        return tables[index]
    return None


def apply_layout_meta(doc: Any, layout: Any, meta: dict[str, Any]) -> int:
    """把 meta（学年/学期/学院/教研室/填表人）写进指定段落。

    约定：`layout.meta = {"year_label": {"paragraph": 1, "prefix": "学年："}}`。
    段落不存在就跳过（模板改版不该让渲染失败）。返回写了几处。
    """
    paragraphs = getattr(doc, "paragraphs", None) or []
    written = 0
    for key, spec in (layout.meta or {}).items():
        if not isinstance(spec, dict):
            continue
        index = spec.get("paragraph")
        if not isinstance(index, int) or isinstance(index, bool):
            continue
        if not 0 <= index < len(paragraphs):
            continue
        value = _plain(meta.get(key))
        prefix = spec.get("prefix")
        text_value = f"{prefix or ''}{value}"
        paragraph = paragraphs[index]
        paragraph.text = ""
        paragraph.add_run(text_value)
        written += 1
    return written


def apply_layout_footer(
    doc: Any,
    layout: Any,
    *,
    fields: list[Any],
    content: dict[str, Any],
    skip: list[str] | None = None,
) -> int:
    """文末补一行「记录人：X　　记录日期：Y」。

    表 26/28 的源表没有独立的记录人/日期格，这两个字段只能写在文末；
    不带这个配置的版本什么也不做。`skip` 是已经由占位符填过的 key ——
    v2 模板把记录人补进原表内嵌行之后，文末就不再重复一遍。
    """
    keys = (layout.footer or {}).get("fields")
    if not isinstance(keys, list) or not keys:
        return 0
    already = set(skip or [])
    separator = str((layout.footer or {}).get("separator") or "　　")
    by_key = {str(getattr(field, "key", "")): field for field in fields}
    parts: list[str] = []
    for key in keys:
        if str(key) in already:
            continue
        field = by_key.get(str(key))
        if field is None:
            continue
        value = _plain(content.get(str(key)))
        if not value:
            continue
        parts.append(f"{getattr(field, 'label', key)}：{value}")
    if not parts:
        return 0
    doc.add_paragraph(separator.join(parts))
    return len(parts)


# --------------------------------------------------------------------------- #
# 服务：生成 / 列表 / 下载
# --------------------------------------------------------------------------- #
async def _next_seq(session: AsyncSession, *, year: int, form_no: str) -> int:
    """下一个可用序号 = **同前缀已用最大序号 + 1**。

    2026-10-05 修复（Phase 62）：原实现是「同 (学年, 表) 已有 PDF **数量** + 1」，
    一旦历史序号出现空洞就会算出**已被占用**的号（例：现存 …-000001…000010、000012…000016
    → count=15 → 算出 16，与现存 16 撞 `uq_form_pdf_no`）。空洞来自档案 purge：`archive`
    硬删时 `archive_form_instance` / `archive_form_pdf` 都是 `ondelete=CASCADE`，PDF 行被级联删掉。
    现在按编号前缀取 `max(后缀)` —— 与唯一键同口径，有空洞也不会再撞号。
    """
    prefix = _pdf_no_prefix(year=year, form_no=form_no)
    stmt = select(
        func.max(func.cast(func.substr(ArchiveFormPdf.pdf_no, len(prefix) + 1), Integer))
    ).where(func.left(ArchiveFormPdf.pdf_no, len(prefix)) == prefix)
    current = (await session.execute(stmt)).scalar_one()
    return int(current or 0) + 1


async def _insert_form_pdf(
    session: AsyncSession,
    *,
    instance: ArchiveFormInstance,
    version: ArchiveFormVersion,
    form: Any,
    object_key: str,
    digest: str,
    size: int,
    principal: Principal,
    moment: datetime,
    responsible: str | None,
) -> ArchiveFormPdf:
    """插入 PDF 登记行；**编号冲突时在保存点内重算序号重试**（历史空洞 + 并发都能自愈）。

    保存点是关键：唯一键冲突会让事务进入 aborted 状态，直接 `continue` 之后全是
    `PendingRollbackError`；回滚到保存点后连接恢复可用，重算序号即可继续。最多试
    `PDF_NO_MAX_ATTEMPTS` 次，仍失败则抛业务冲突（文案安全，不含驱动原文）。
    """
    last_exc: IntegrityError | None = None
    for _ in range(PDF_NO_MAX_ATTEMPTS):
        pdf = ArchiveFormPdf(
            instance_id=instance.id,
            version_id=version.id,
            pdf_no=build_pdf_no(
                year=instance.year,
                form_no=form.form_no,
                seq=await _next_seq(session, year=instance.year, form_no=form.form_no),
            ),
            file_name=build_pdf_file_name(
                year=instance.year,
                term=instance.term,
                form_no=form.form_no,
                form_name=form.name,
                responsible_name=responsible or None,
            ),
            storage_path=object_key,
            file_hash=digest,
            file_size=size,
            generated_by=principal.user_id,
            generated_at=moment,
        )
        try:
            async with session.begin_nested():
                session.add(pdf)
                await session.flush()
        except IntegrityError as exc:
            if not is_unique_violation(exc):
                raise
            last_exc = exc
            continue
        return pdf
    raise conflict("PDF 编号生成冲突，请稍后重试", ErrorCode.DUPLICATE_KEY) from last_exc


async def instances_for_item(
    session: AsyncSession, *, task_item_id: int, only_filled: bool = True
) -> list[ArchiveFormInstance]:
    """任务项下的表单实例（审核通过自动归档用），顺序稳定：表 → 份次。

    **2026-10-01 修复「归档空表」**：不绑表任务可以自己选多张表，一个任务项下会有多个
    实例；原实现只取 id 最小的一个（可能正好是没填的空表），既会归档空表，又会漏掉
    其他已填写表格。现在：
    - `only_filled=True`（默认）：只返回**内容非空**的实例（复用 `form_service.has_content`
      口径，与提交校验一致），空表一律不参与归档；
    - `only_filled=False`：返回全部实例（只读展示等场景）。
    """
    from app.models.form import ArchiveForm, ArchiveFormData
    from app.services import form_service

    rows = list(
        (
            await session.execute(
                select(ArchiveFormInstance)
                .where(ArchiveFormInstance.task_item_id == task_item_id)
                .order_by(
                    ArchiveFormInstance.form_id.asc(),
                    ArchiveFormInstance.seq.asc(),
                    ArchiveFormInstance.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows or not only_filled:
        return rows

    filled: list[ArchiveFormInstance] = []
    for instance in rows:
        form = await session.get(ArchiveForm, instance.form_id)
        if form is None:
            continue
        record = (
            await session.execute(
                select(ArchiveFormData).where(ArchiveFormData.instance_id == instance.id)
            )
        ).scalar_one_or_none()
        content = record.content if record else None
        if form_service.has_content(str(form.form_type), content):
            filled.append(instance)
    return filled


async def instances_for_archive(
    session: AsyncSession, *, archive_id: int, only_filled: bool = True
) -> list[ArchiveFormInstance]:
    """档案下挂的表单实例（手工通道「在线填表建档」，迁移 0027）。

    与 `instances_for_item` 同口径（`only_filled=True` 只取内容非空的实例），
    供「提交时先落 PDF 版本」使用——手工档案没有任务项，只能按 `archive_id` 找实例。
    """
    from app.models.form import ArchiveForm, ArchiveFormData
    from app.services import form_service

    rows = list(
        (
            await session.execute(
                select(ArchiveFormInstance)
                .where(ArchiveFormInstance.archive_id == archive_id)
                .order_by(
                    ArchiveFormInstance.form_id.asc(),
                    ArchiveFormInstance.seq.asc(),
                    ArchiveFormInstance.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows or not only_filled:
        return rows

    filled: list[ArchiveFormInstance] = []
    for instance in rows:
        form = await session.get(ArchiveForm, instance.form_id)
        if form is None:
            continue
        record = (
            await session.execute(
                select(ArchiveFormData).where(ArchiveFormData.instance_id == instance.id)
            )
        ).scalar_one_or_none()
        content = record.content if record else None
        if form_service.has_content(str(form.form_type), content):
            filled.append(instance)
    return filled


async def instance_for_item(
    session: AsyncSession, *, task_item_id: int
) -> ArchiveFormInstance | None:
    """任务项下**第一张已填写**的表单实例；全部为空则回退到任意实例（兼容旧调用）。

    注意：归档场景请直接用 `instances_for_item`（多个非空实例都要归档）。
    """
    filled = await instances_for_item(session, task_item_id=task_item_id, only_filled=True)
    if filled:
        return filled[0]
    all_rows = await instances_for_item(session, task_item_id=task_item_id, only_filled=False)
    return all_rows[0] if all_rows else None


async def generate_pdf(
    session: AsyncSession,
    *,
    principal: Principal,
    instance_id: int,
    now: datetime | None = None,
    force: bool = False,
) -> ArchiveFormPdf:
    """审核通过后生成归档 PDF（幂等：同实例同版本直接返回已有成果）。"""
    moment = now or datetime.now()
    instance, form, version, item, data = await form_service._load_instance(session, instance_id)  # noqa: SLF001
    if item is not None:
        task = await task_repository.get_task_by_id(session, item.task_id)
        if task is None:
            raise not_found("任务不存在", ErrorCode.NOT_FOUND)
        if not principal.has_permission("task:review"):
            raise forbidden("需要审核权限（task:review）才能生成归档 PDF")
        await task_service.ensure_task_scope(session, principal, task)
        if item.responsible_user_id == principal.user_id:
            raise forbidden("不得对本人负责的任务项生成归档 PDF")
        if str(item.status) != str(TaskItemStatus.COMPLETED):
            raise bad_request("任务项审核通过后才能生成归档 PDF", ErrorCode.INVALID_PARAMETER)
    else:
        if instance.archive_id is None:
            raise not_found("表单实例未关联档案", ErrorCode.NOT_FOUND)
        from app.services import archive_service

        # 只借它做权限闸；档案对象本身由 `resolve_filler` 按 `instance.archive_id` 取
        await archive_service.ensure_can_edit_archive(
            session, principal=principal, archive_id=instance.archive_id
        )

    existing = await session.execute(
        select(ArchiveFormPdf)
        .where(
            ArchiveFormPdf.instance_id == instance.id,
            ArchiveFormPdf.version_id == version.id,
        )
        .order_by(ArchiveFormPdf.generated_at.desc())
        .limit(1)
    )
    found = existing.scalar_one_or_none()
    if found is not None and not force:
        return found

    fields = await form_service._fields_of(session, version.id)  # noqa: SLF001
    content = (data.content if data is not None else None) or {}
    # 2026-10-05 起「填表人/文件名」按**该实例所属成员**取（协作人那份不能写负责人）；
    # Phase 229（2026-11-20）：改成与预览共用 `resolve_filler`，避免两条路径各写一套回落链
    # —— 之前预览那条没有档案级回落，项目档案的填表人就打成了「—」。
    responsible_id, responsible = await resolve_filler(
        session, instance=instance, item=item, data=data
    )
    org_ids = [i for i in (instance.college_id, instance.department_id) if i is not None]
    org_names = await user_repository.names_for_departments(session, org_ids)
    meta = {
        "year_label": f"{instance.year}-{instance.year + 1}",
        "term_label": task_service.term_name(instance.term),
        "college": org_names.get(instance.college_id) if instance.college_id else None,
        "department": org_names.get(instance.department_id) if instance.department_id else None,
        "responsible": responsible,
    }

    driver = get_storage_driver()
    timeout = await _conversion_timeout(session)
    form_type = str(form.form_type)
    # Phase 173：与预览共用**同一个** DOCX 构造函数 —— 此前这里是第二份「模板 + 合成页」
    # 的拼接实现（第一份在 build_form_docx_bytes），两处一起把重复页写进了归档件。
    template_bytes: bytes | None = None
    if version.template_path:
        template_bytes = b"".join(driver.open_stream(version.template_path))
    docx_bytes = build_form_docx_bytes(
        form_no=form.form_no,
        form_name=form.name,
        form_type=form_type,
        fields=fields,
        content=content,
        meta=meta,
        generated_at=moment,
        template_bytes=template_bytes,
        layout_options=getattr(version, "layout_options", None),
        version_id=int(version.id),
    )
    with tempfile.TemporaryDirectory(prefix="tams-form-pdf-") as tmp:
        workdir = Path(tmp)
        docx_path = workdir / "filled.docx"
        docx_path.write_bytes(docx_bytes)

        output_path = workdir / "output.pdf"
        conversion_engine.convert_office(docx_path, output_path, timeout=timeout)
        validate_pdf(output_path)
        digest = hashlib.sha256(output_path.read_bytes()).hexdigest()
        size = output_path.stat().st_size
        object_key = build_object_key(".pdf", kind=PDF_OBJECT_KIND, now=moment)
        driver.put_stream(output_path, object_key)

    pdf = await _insert_form_pdf(
        session,
        instance=instance,
        version=version,
        form=form,
        object_key=object_key,
        digest=digest,
        size=size,
        principal=principal,
        moment=moment,
        responsible=responsible,
    )
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.CREATE,
        target_type=TARGET_TYPE,
        target_id=pdf.id,
        target_name=pdf.pdf_no,
        result=ResultType.SUCCESS,
        detail={
            "instance_id": instance.id,
            "form_no": form.form_no,
            "version_no": version.version_no,
            "sha256": digest,
        },
    )
    return pdf


async def generate_pdf_for_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    item: Any,
    content: dict[str, Any] | None,
    revision_no: int,
    now: datetime | None = None,
    name_hint: str | None = None,
) -> Any:
    """Phase 64：**从 revision 的内容快照**渲染归档 PDF，登记为 `archive_version`。

    维护档案的 PDF **不能**直接读最新 `archive_form_data`（可能与历史版本不一致），
    因此由调用方传入该 revision 的 `content_json`。

    Phase 72：`name_hint` 非空时 PDF 文件名 = `{材料名}.pdf`（材料名已含工号-时间，
    天然不重名）；为空保持旧命名 `{学年}_{学期}_{表号}_{表名}[_负责人].pdf`。

    流程：`content → DOCX → PDF → 落盘 → archive_file + archive_version`
    （`version_no = max + 1`，旧版本永不覆盖；`source_ref` 带 revision 号）。
    仅附件档案（无表）返回 `None`。

    同时补登一条 `archive_form_pdf`（若该年度记录有在线实例），
    让填报页的「归档 PDF」卡片与历史版本保持一致。
    """
    from app.repositories import archive_file_repository

    if getattr(item, "form_id", None) is None or getattr(item, "archive_id", None) is None:
        return None
    moment = now or datetime.now()
    archive_id = int(item.archive_id)
    form = await form_service._get_form_or_404(session, item.form_id)  # noqa: SLF001
    version = (
        await session.get(ArchiveFormVersion, int(item.form_version_id))
        if getattr(item, "form_version_id", None)
        else await form_service._active_version(session, form.id)  # noqa: SLF001
    )
    if version is None:
        raise not_found("表单版本不存在", ErrorCode.NOT_FOUND)
    fields = await form_service._fields_of(session, version.id)  # noqa: SLF001
    payload: dict[str, Any] = content if isinstance(content, dict) else {}

    owner_id = int(item.user_id)
    labels = await user_repository.user_labels(session, [owner_id])
    responsible = labels.get(owner_id, ("", ""))[1]
    org_ids = [i for i in (item.college_id, item.department_id) if i is not None]
    org_names = await user_repository.names_for_departments(session, org_ids)
    meta = {
        "year_label": f"{item.year}-{int(item.year) + 1}",
        "term_label": task_service.term_name(int(item.term)),
        "college": org_names.get(item.college_id) if item.college_id else None,
        "department": org_names.get(item.department_id) if item.department_id else None,
        "responsible": responsible,
    }

    driver = get_storage_driver()
    timeout = await _conversion_timeout(session)
    form_type = str(form.form_type)
    with tempfile.TemporaryDirectory(prefix="tams-rev-pdf-") as tmp:
        workdir = Path(tmp)
        docx_path = workdir / "filled.docx"
        docx_path.write_bytes(
            render_docx_bytes(
                form_no=form.form_no,
                form_name=form.name,
                form_type=form_type,
                fields=fields,
                content=payload,
                meta=meta,
                generated_at=moment,
            )
        )
        output_path = workdir / "output.pdf"
        conversion_engine.convert_office(docx_path, output_path, timeout=timeout)
        validate_pdf(output_path)
        digest = hashlib.sha256(output_path.read_bytes()).hexdigest()
        size = output_path.stat().st_size
        object_key = build_object_key(".pdf", kind=PDF_OBJECT_KIND, now=moment)
        driver.put_stream(output_path, object_key)

    # Phase 72：提交时以材料名命名（含工号-时间，天然不重名）；无 hint 保持旧命名
    hint = sanitize_filename_part(name_hint or "")
    if hint:
        file_name = f"{hint}.pdf"
    else:
        file_name = build_pdf_file_name(
            year=int(item.year),
            term=int(item.term),
            form_no=form.form_no,
            form_name=form.name,
            responsible_name=responsible or None,
        )
    file_record = await archive_file_repository.create_file(
        session,
        original_name=file_name,
        storage_name=file_name,
        storage_path=object_key,
        storage_backend=driver.backend,
        file_kind="pdf",
        file_type="pdf",
        mime_type="application/pdf",
        file_size=size,
        md5="",
        sha256=digest,
        conversion_status="not_required",
        uploader_id=principal.user_id,
    )
    archive_version = await archive_file_repository.create_version(
        session,
        archive_id=archive_id,
        version_no=await archive_file_repository.max_version_no(session, archive_id) + 1,
        file_id=file_record.id,
        file_name=file_name,
        file_size=size,
        file_type="pdf",
        md5="",
        uploader_id=principal.user_id,
        remark=f"内容版本 v{revision_no} 归档 PDF",
        source_ref={
            # 优先表主键；表对象缺失主键（如离线测试的构造对象）时回退年度记录上的 form_id
            "form_id": int(getattr(form, "id", None) or getattr(item, "form_id", 0) or 0),
            "form_instance_id": int(getattr(item, "form_instance_id", 0) or 0),
            "revision_no": int(revision_no),
        },
    )
    await session.flush()

    # 补登 archive_form_pdf（填报页「归档 PDF」卡片依赖它）
    instance_id = getattr(item, "form_instance_id", None)
    if instance_id:
        instance = await session.get(ArchiveFormInstance, int(instance_id))
        if instance is not None:
            try:
                await _insert_form_pdf(
                    session,
                    instance=instance,
                    version=version,
                    form=form,
                    object_key=object_key,
                    digest=digest,
                    size=size,
                    principal=principal,
                    moment=moment,
                    responsible=responsible,
                )
            except Exception:  # noqa: BLE001,S110 - 补登失败不影响 revision 与归档版本
                # `_insert_form_pdf` 内部已用保存点，失败即自身回滚，外层事务仍可用；
                # **不要**在这里调 session.rollback()，否则会把 revision 一起回滚掉。
                pass

    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.CREATE,
        target_type="archive_version",
        target_id=archive_version.id,
        target_name=file_name,
        result=ResultType.SUCCESS,
        detail={
            "archive_id": archive_id,
            "maintenance_item_id": int(item.id),
            "revision_no": int(revision_no),
            "sha256": digest,
        },
    )
    return archive_version


async def generate_attachment_pdf_for_revision(
    session: AsyncSession,
    *,
    principal: Principal,
    item: Any,
    revision_no: int | None = None,
    now: datetime | None = None,
    name_hint: str | None = None,
) -> Any:
    """Phase 88 §2.1：**仅附件材料**（`form_id IS NULL`）提交 → 生成「附件清单 PDF」。

    与 `generate_pdf_for_revision` **并列**、共用同一条落盘链
    （DOCX → LibreOffice → `validate_pdf` → `archive_file` + `archive_version`），
    区别只在渲染内容：本函数渲染**该材料的附件清单**，不需要任何表 / 字段定义。

    无附件时也生成（清单为空但 PDF 有效）—— 口径与有表材料一致：**提交必有归档 PDF**，
    这样前端「下载 / 预览」仍只认 `pdf_version_id`，不必区分档案形态。
    """
    from app.repositories import archive_file_repository

    if getattr(item, "archive_id", None) is None:
        return None
    archive_id = int(item.archive_id)
    moment = now or datetime.now()
    rows = list(
        (
            await session.scalars(
                select(ArchiveFormAttachment)
                .where(
                    ArchiveFormAttachment.maintenance_item_id == int(item.id),
                    ArchiveFormAttachment.deleted_at.is_(None),
                )
                .order_by(ArchiveFormAttachment.id.asc())
            )
        ).all()
    )
    uploader_ids = sorted({int(r.uploaded_by) for r in rows if r.uploaded_by})
    labels = await user_repository.user_labels(session, uploader_ids)
    table_rows = [
        {
            "seq": index,
            "file_name": row.file_name,
            "size_text": _size_text(int(row.file_size or 0)),
            "uploaded_by_name": labels.get(int(row.uploaded_by), (None, None))[1]
            if row.uploaded_by
            else None,
            "uploaded_at_text": (
                row.uploaded_at.strftime("%Y-%m-%d %H:%M") if row.uploaded_at else ""
            ),
        }
        for index, row in enumerate(rows, start=1)
    ]
    org_ids = [i for i in (item.college_id, item.department_id) if i is not None]
    org_names = await user_repository.names_for_departments(session, org_ids)
    owner_labels = await user_repository.user_labels(session, [int(item.user_id)])
    meta = {
        "year_label": f"{int(item.year)}-{int(item.year) + 1}",
        "term_label": task_service.term_name(int(item.term)),
        "college": org_names.get(item.college_id) if item.college_id else None,
        "department": org_names.get(item.department_id) if item.department_id else None,
        "responsible": owner_labels.get(int(item.user_id), (None, None))[1],
    }
    material_title = str(item.title or "").strip() or "附件清单"

    driver = get_storage_driver()
    timeout = await _conversion_timeout(session)
    with tempfile.TemporaryDirectory(prefix="tams-att-pdf-") as tmp:
        workdir = Path(tmp)
        docx_path = workdir / "attachments.docx"
        docx_path.write_bytes(
            render_attachment_list_docx(
                title=material_title,
                meta=meta,
                attachments=table_rows,
                generated_at=moment,
            )
        )
        output_path = workdir / "output.pdf"
        conversion_engine.convert_office(docx_path, output_path, timeout=timeout)
        validate_pdf(output_path)
        digest = hashlib.sha256(output_path.read_bytes()).hexdigest()
        size = output_path.stat().st_size
        object_key = build_object_key(".pdf", kind=PDF_OBJECT_KIND, now=moment)
        driver.put_stream(output_path, object_key)

    hint = sanitize_filename_part(name_hint or "")
    file_name = (
        f"{hint}.pdf" if hint else f"{sanitize_filename_part(material_title)}-附件清单.pdf"
    )
    file_record = await archive_file_repository.create_file(
        session,
        original_name=file_name,
        storage_name=file_name,
        storage_path=object_key,
        storage_backend=driver.backend,
        file_kind="pdf",
        file_type="pdf",
        mime_type="application/pdf",
        file_size=size,
        md5="",
        sha256=digest,
        conversion_status="not_required",
        uploader_id=principal.user_id,
    )
    archive_version = await archive_file_repository.create_version(
        session,
        archive_id=archive_id,
        version_no=await archive_file_repository.max_version_no(session, archive_id) + 1,
        file_id=file_record.id,
        file_name=file_name,
        file_size=size,
        file_type="pdf",
        md5="",
        uploader_id=principal.user_id,
        remark=f"附件清单（内容版本 v{int(revision_no or 0)}）",
        source_ref={
            "form_id": 0,
            "form_instance_id": int(getattr(item, "form_instance_id", 0) or 0),
            "revision_no": int(revision_no or 0),
        },
    )
    await session.flush()
    await audit_repository.create_operation_log(
        session,
        user_id=principal.user_id,
        username=principal.username,
        module=MODULE,
        operation_type=OperationType.CREATE,
        target_type="archive_version",
        target_id=archive_version.id,
        target_name=file_name,
        result=ResultType.SUCCESS,
        detail={
            "archive_id": archive_id,
            "maintenance_item_id": int(item.id),
            "revision_no": int(revision_no or 0),
            "attachments": len(table_rows),
            "sha256": digest,
        },
    )
    return archive_version


async def render_empty_pdf(session: AsyncSession, *, form_id: int) -> tuple[bytes, str]:
    """生成“空表 PDF”预览。

    不从原表 docx 直接复制：原表含历史示例数据（如表18-1 的 74/48/26），
    空表预览必须保证单元格为空；因此按字段定义重新合成仅含表头/矩阵行列的空白表。
    """
    form = await form_service._get_form_or_404(session, form_id)  # noqa: SLF001
    version = await form_service._active_version(session, form_id)  # noqa: SLF001
    if version is None:
        raise not_found("表格暂无启用版本，无法生成空表预览", ErrorCode.NOT_FOUND)
    fields = await form_service._fields_of(session, version.id)  # noqa: SLF001
    moment = datetime.now()
    meta = {
        "year_label": "",
        "term_label": "",
        "college": None,
        "department": None,
        "responsible": None,
    }
    timeout = await _conversion_timeout(session)
    with tempfile.TemporaryDirectory(prefix="tams-form-empty-") as tmp:
        workdir = Path(tmp)
        driver = get_storage_driver()
        template_bytes: bytes | None = None
        if version.template_path:
            template_bytes = b"".join(driver.open_stream(version.template_path))
        # 空表预览优先用**当前生效模板**，只把字段内容清空；模板绑定失败时
        # build_form_docx_bytes 会自动回退到 A4 合成版。这样预览与真实归档 PDF
        # 的纸张、边框、标题位置一致，不会出现「同为 A4 但看起来完全不是一张表」。
        docx_bytes = build_form_docx_bytes(
            form_no=form.form_no,
            form_name=form.name,
            form_type=str(form.form_type),
            fields=fields,
            content={},
            meta=meta,
            generated_at=moment,
            template_bytes=template_bytes,
            layout_options=getattr(version, "layout_options", None),
            version_id=int(version.id),
        )
        docx_path = workdir / "empty.docx"
        docx_path.write_bytes(docx_bytes)
        output_path = workdir / "empty.pdf"
        conversion_engine.convert_office(docx_path, output_path, timeout=timeout)
        validate_pdf(output_path)
        content = output_path.read_bytes()
    file_name = f"{sanitize_filename_part(form.form_no)}_{sanitize_filename_part(form.name)}_空表.pdf"
    return content, file_name


def pdf_read(pdf: ArchiveFormPdf) -> dict[str, Any]:
    """成果行的对外视图。"""
    return {
        "id": pdf.id,
        "instance_id": pdf.instance_id,
        "version_id": pdf.version_id,
        "pdf_no": pdf.pdf_no,
        "file_name": pdf.file_name,
        "file_hash": pdf.file_hash,
        "file_size": pdf.file_size,
        "generated_by": pdf.generated_by,
        "generated_at": pdf.generated_at,
    }


async def list_pdfs(
    session: AsyncSession,
    *,
    principal: Principal,
    instance_id: int,
    include_history: bool = False,
) -> list[dict[str, Any]]:
    """实例的「归档件」列表 —— **按当前内容渲染的视图**（Phase 129）。

    默认只返回 1 条虚拟视图项（`virtual=True`，无存储对象、不占编号）；
    `include_history=True` 时**追加**存量的 `archive_form_pdf` 成果
    （149 条那批：默认不显示、但可查 —— 见 DR-008「存量只读保留」）。

    ⚠️ 与 Phase 20 的区别：这里读的**不再是"已生成的成果"**，而是"当前内容的视图"。
    """
    return await instance_render_view(
        session, principal=principal, instance_id=instance_id, include_history=include_history
    )


async def pdf_for_download(
    session: AsyncSession, *, principal: Principal, pdf_id: int
) -> tuple[ArchiveFormPdf, ArchiveFormInstance]:
    """下载前校验：任务数据范围；返回成果行与实例（供端点取存储流）。"""
    pdf = await session.get(ArchiveFormPdf, pdf_id)
    if pdf is None:
        raise not_found("PDF 成果不存在", ErrorCode.NOT_FOUND)
    instance = await session.get(ArchiveFormInstance, pdf.instance_id)
    if instance is None:
        raise not_found("表单实例不存在", ErrorCode.NOT_FOUND)
    version = await session.get(ArchiveFormVersion, pdf.version_id)
    if version is None:
        raise not_found("表单版本不存在", ErrorCode.NOT_FOUND)
    await form_service._assert_instance_visible(  # noqa: SLF001
        session,
        principal=principal,
        instance=instance,
    )
    return pdf, instance


# --------------------------------------------------------------------------- #
# Phase 129：按需渲染（**读路径**）—— 归档件改为「按当前内容渲染的视图」
# --------------------------------------------------------------------------- #
# 与上面的 `generate_pdf` / `*_for_revision`（**写路径**，落 archive_file /
# archive_version / archive_form_pdf）**并列**，语义不同：
#   · 写路径 = 固定快照（Phase 20 起）→ **本批起新数据不再走**，函数保留仅供存量回溯；
#   · 读路径 = 预览 / 下载**立即按当前内容渲染**，产物只进 Redis 缓存（`pdf_render_cache`）。
# ⚠️ 渲染段与 `generate_pdf` 同源（模板优先、合成兜底）但**故意不复用同一函数**：
#   写路径一旦被改坏会污染存量回溯；本批以"复制一份只读版本"换取写路径零回归风险。
RENDER_KIND_INSTANCE = "form-instance"
# Phase 134：历史版本预览 —— 内容来源是 `archive_revision.content_json`（**该版本的快照**），
# 与 `form-instance`（**当前内容**）是两种渲染输入 ⇒ 独立 kind、独立缓存 key（别串味）。
RENDER_KIND_REVISION = "form-revision"
_RENDER_TMP_PREFIX = "tams-form-render-"


def _text_width_inches(doc: Any) -> float:
    """正文可用宽度（英寸）= 纸宽 − 左右页边距。

    只用于「落款右对齐制表位」定位；读不出就退 A4 纵向 8.27in − 2×1in。
    """
    try:
        section = doc.sections[-1]
    except (AttributeError, IndexError):
        return 6.27
    page_width = getattr(section, "page_width", None)
    width_in = page_width.inches if page_width is not None else 8.27
    left = getattr(section, "left_margin", None)
    right = getattr(section, "right_margin", None)
    left_in = left.inches if left is not None else 1.0
    right_in = right.inches if right is not None else 1.0
    return max(width_in - left_in - right_in, 1.0)


def _footer_paragraph(doc: Any, meta: dict[str, Any], generated_at: datetime) -> None:
    """统一的落款行（模板填充版与合成版共用，保证"只有一个 footer"）。

    Phase 185：`填表人` 靠左、`日期` **右对齐**，用制表位（tab stop）对齐。

    与源表的差异（已核对 85 表原件，不是猜测）：源表落款是「若干全角空格 + 段落
    缩进/右缩进」把 `填表人： 年 月 日` 推到页面右侧，两个人名与日期**同处一行、
    紧挨着**，且各表缩进值互不相同（3200400 / 5400675 EMU …），有的还右溢出折行。
    这里刻意不照抄空格：空格凑出来的「右对齐」在不同页宽 / 不同字宽下必然歪，
    改用右制表位后无论页宽如何，日期都稳落在右边距上。
    """
    paragraph = doc.add_paragraph()
    paragraph.add_run(f"填表人：{meta.get('responsible') or '—'}")
    paragraph.add_run("\t")
    paragraph.add_run(f"日期：{generated_at:%Y-%m-%d}")
    try:
        paragraph.paragraph_format.tab_stops.add_tab_stop(
            Inches(_text_width_inches(doc)), WD_TAB_ALIGNMENT.RIGHT
        )
    except (AttributeError, ValueError):  # pragma: no cover - 极少数手搓 Document
        logger.debug("footer_tab_stop_skipped")


# --------------------------------------------------------------------------- #
# Phase 208：历史内容形状归一（表 55 由 repeating 更正为 doc）
# --------------------------------------------------------------------------- #
LEGACY_ROWS_KEY = "_legacy_rows"
LEGACY_ROW_SEPARATOR = "\n\n---\n\n"


def normalize_legacy_doc_content(content: Any, *, keys: list[str]) -> Any:
    """把「行式表时代」的 `{"rows": [{"c1": ...}]}` 归一成文档型 `{"c1": ...}`。

    - 已经归一化（任一 key 有非空值）→ **原样返回**，不覆盖后来手工编辑过的正文；
    - 完全相同的多行只留一份；不同内容用 `LEGACY_ROW_SEPARATOR` 连接，**不静默丢弃**；
    - 原始 rows 存进 `_legacy_rows`（`rows` 本身也留着），供回滚与审计；
    - 幂等：对已归一化的 content 再调用一次，结果不变。

    入参只要求「有 `.get()`」—— 渲染入口的 content 可能是只读 Mapping 或别的鸭子类型，
    认不出来就**原样返回**；判成空字典会把内容静默清空、整张表退回合成版（Phase 208 踩过）。
    """
    if not hasattr(content, "get"):
        return content
    rows = content.get("rows")
    if not isinstance(rows, list) or not rows:
        return content
    if any(_plain(content.get(key)).strip() for key in keys):
        return content
    data: dict[str, Any] = dict(content) if isinstance(content, Mapping) else {}
    merged: dict[str, str] = {}
    for key in keys:
        values: list[str] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            value = _plain(row.get(key)).strip()
            if value and value not in values:
                values.append(value)
        if values:
            merged[key] = LEGACY_ROW_SEPARATOR.join(values)
    if not merged:
        return content
    normalized = {**data, **merged}
    normalized.setdefault(LEGACY_ROWS_KEY, rows)
    return normalized


def build_form_docx_bytes(
    *,
    form_no: str,
    form_name: str,
    form_type: str,
    fields: list[ArchiveFormField],
    content: dict[str, Any],
    meta: dict[str, Any],
    generated_at: datetime,
    template_bytes: bytes | None = None,
    layout_options: dict[str, Any] | None = None,
    version_id: int | None = None,
) -> bytes:
    """纯函数：`content -> DOCX 字节`。

    **Phase 173 铁律：填充成功只交模板，填充失败丢弃模板重画合成版。**
    此前失败路径是在**已加载的模板 doc** 上继续 `_add_title` / `_add_meta` /
    `_add_flat_fields`，于是交付件 = 原模板 + 合成页（标题两次、内容两次、第二页空白）。

    - 模板 + 绑定全部命中 → 只输出填充后的模板（+ 一份 meta/footer）；
    - 否则 → 全新 `Document()` 合成，`render_docx_bytes` 是唯一合成实现。
    """
    layout = field_layout.resolve_layout_options(layout_options)
    if form_type not in form_service._ROW_TABLE_TYPES:  # noqa: SLF001
        # Phase 208：表 55 从 repeating 改成 doc 后，历史实例的 content 还是 `{"rows": …}`。
        # 当前内容和历史 revision 都从这个出口渲染，所以只归一化一次即可 ——
        # 历史快照（`archive_revision.content_json`）不用另写一份兼容逻辑。
        content = normalize_legacy_doc_content(content, keys=[field.key for field in fields])
    if template_bytes:
        with tempfile.TemporaryDirectory(prefix=_RENDER_TMP_PREFIX) as tmp:
            template_path = Path(tmp) / "template.docx"
            template_path.write_bytes(template_bytes)
            doc = Document(str(template_path))
            if form_type in form_service._ROW_TABLE_TYPES:  # noqa: SLF001
                filled = fill_template(doc, pdf_columns(fields), content.get("rows") or [])
                result = TemplateFillResult(ok=filled, applied=1 if filled else 0)
            else:
                result = fill_template_by_bindings(doc, fields=fields, content=content)
            if result.ok:
                apply_layout_meta(doc, layout, meta)
                apply_layout_footer(
                    doc, layout, fields=fields, content=content, skip=result.filled_keys
                )
                _footer_paragraph(doc, meta, generated_at)
                return _save_docx_with_policy(doc, form_no=form_no)
            logger.warning(
                "template_fill_failed form_no=%s version_id=%s missing=%s",
                form_no,
                version_id,
                result.missing,
            )
    return render_docx_bytes(
        form_no=form_no,
        form_name=form_name,
        form_type=form_type,
        fields=fields,
        content=content,
        meta=meta,
        generated_at=generated_at,
    )


def render_docx_to_pdf_bytes(docx_bytes: bytes, *, timeout: int) -> bytes:
    """纯函数（**同步阻塞**）：`DOCX -> soffice -> validate -> PDF 字节`。

    调用方必须用 `asyncio.to_thread` 包起来，否则会阻塞单 worker 的事件循环。
    """
    with tempfile.TemporaryDirectory(prefix=_RENDER_TMP_PREFIX) as tmp:
        workdir = Path(tmp)
        docx_path = workdir / "filled.docx"
        docx_path.write_bytes(docx_bytes)
        output_path = workdir / "output.pdf"
        conversion_engine.convert_office(docx_path, output_path, timeout=timeout)
        validate_pdf(output_path)
        return output_path.read_bytes()


async def _instance_attachment_manifest(
    session: AsyncSession, instance_id: int
) -> list[dict[str, Any]]:
    """实例的**未删除**附件清单（进渲染 key —— 附件变了预览也应失效）。"""
    rows = (
        await session.execute(
            select(ArchiveFormAttachment)
            .where(
                ArchiveFormAttachment.instance_id == int(instance_id),
                ArchiveFormAttachment.deleted_at.is_(None),
            )
            .order_by(ArchiveFormAttachment.id)
        )
    ).scalars().all()
    return [
        {
            "id": int(row.id),
            "field_key": str(row.field_key),
            "file_name": str(row.file_name),
            "size": int(row.file_size or 0),
        }
        for row in rows
    ]


async def resolve_filler(
    session: AsyncSession,
    *,
    instance: Any,
    item: Any = None,
    data: Any = None,
) -> tuple[int, str]:
    """解析**填表人**（Phase 229，2026-11-20 用户反馈「教师填表之后的档案填表人为空」）。

    真因不是"没取到人"，而是**同一份 meta 组装被写了两遍**：归档 PDF 那条
    （`generate_pdf`）带档案级回落，而预览 / 下载 / 历史版本都走的
    `assemble_render_inputs` 只认 `member_user_id` 与维护项负责人 ——
    项目档案这两者都是空（`member_user_id` 常为 NULL、`item` 为 None）→
    `responsible_id = 0` → 姓名空 → 落款打成「填表人：—」。

    统一成一条回落链，**越靠前越接近"真正把表填出来的人"**：

    1. `archive_form_data.updated_by` —— 最后一次保存内容的人（教师填完就是他）；
    2. `instance.member_user_id` —— 实例归属的协作人；
    3. `item.responsible_user_id` —— 维护项负责人；
    4. `archive.responsible_user_id` —— 项目档案负责人（分配后就是这位老师）；
    5. `archive.uploader_id` —— 建档人；
    6. `instance.created_by` —— 实例创建人（兜底，至少不会打出「—」）。

    返回 `(user_id, 姓名)`；全都取不到才返回 `(0, "")`，由调用方渲染「—」。
    姓名优先 `real_name`，为空退回 `username`（避免账号没填真名时又变成空）。
    """
    candidates: list[int] = []
    if data is not None:
        candidates.append(int(getattr(data, "updated_by", 0) or 0))
    candidates.append(int(getattr(instance, "member_user_id", 0) or 0))
    if item is not None:
        candidates.append(int(getattr(item, "responsible_user_id", 0) or 0))
    if getattr(instance, "archive_id", None):
        archive = await session.get(Archive, int(instance.archive_id))
        if archive is not None:
            candidates.append(int(archive.responsible_user_id or 0))
            candidates.append(int(archive.uploader_id or 0))
    candidates.append(int(getattr(instance, "created_by", 0) or 0))

    ordered = [uid for uid in candidates if uid]
    if not ordered:
        return 0, ""
    labels = await user_repository.user_labels(session, ordered)
    for uid in ordered:
        username, real_name = labels.get(uid, ("", ""))
        name = (real_name or "").strip() or (username or "").strip()
        if name:
            return uid, name
    return 0, ""


async def assemble_render_inputs(
    session: AsyncSession,
    *,
    instance: Any,
    form: Any,
    version: Any,
    item: Any,
    content: dict[str, Any],
    data: Any = None,
) -> dict[str, Any]:
    """按 (实例, 表版本, **content**) 组装渲染所需的**全部输入**（**不做**权限校验）。

    Phase 134 抽出的**单一真源**：`load_instance_render_inputs`（当前内容）与
    `render_revision_pdf`（历史版本快照）共用 —— 两者只差"内容从哪来"，
    meta / 建议文件名 / 附件清单的算法**不许抄第二份**（抄了就会悄悄漂移）。

    Phase 229：`data` 传入时用它取 `updated_by` 当填表人（历史版本快照不传，
    因为 `updated_by` 是"最后一次编辑者"，对旧版本是错的人）。
    """
    fields = await form_service._fields_of(session, version.id)  # noqa: SLF001
    moment = datetime.now()
    _responsible_id, responsible = await resolve_filler(
        session, instance=instance, item=item, data=data
    )
    org_ids = [i for i in (instance.college_id, instance.department_id) if i is not None]
    org_names = await user_repository.names_for_departments(session, org_ids)
    meta = {
        "year_label": f"{instance.year}-{instance.year + 1}",
        "term_label": task_service.term_name(instance.term),
        "college": org_names.get(instance.college_id) if instance.college_id else None,
        "department": org_names.get(instance.department_id) if instance.department_id else None,
        "responsible": responsible,
    }
    driver = get_storage_driver()
    template_bytes: bytes | None = None
    if version.template_path:
        template_bytes = b"".join(driver.open_stream(version.template_path))
    return {
        "instance": instance,
        "form": form,
        "version": version,
        "item": item,
        "fields": fields,
        "content": content,
        "meta": meta,
        "manifest": await _instance_attachment_manifest(session, int(instance.id)),
        "template_bytes": template_bytes,
        "file_name": build_pdf_file_name(
            year=int(instance.year),
            term=int(instance.term),
            form_no=form.form_no,
            form_name=form.name,
            responsible_name=responsible or None,
        ),
        "moment": moment,
    }


async def load_instance_render_inputs(
    session: AsyncSession, *, principal: Principal, instance_id: int
) -> dict[str, Any]:
    """加载渲染所需**全部输入** + 可见性校验（预览 / 下载 / 列表共用一条路）。

    Phase 134 起"组装"下沉到 `assemble_render_inputs`（与历史版本渲染共用），
    本函数只保留「加载 + 权限」，对外语义与 Phase 129 完全一致。
    """
    instance, form, version, item, data = await form_service._load_instance(session, instance_id)  # noqa: SLF001
    await form_service._assert_instance_visible(  # noqa: SLF001
        session, principal=principal, instance=instance, item=item
    )
    content = (data.content if data is not None else None) or {}
    return await assemble_render_inputs(
        session,
        instance=instance,
        form=form,
        version=version,
        item=item,
        content=content,
        data=data,
    )


def instance_render_key(inputs: dict[str, Any], *, instance_id: int) -> str:
    """实例渲染的缓存 key（覆盖 content / meta / 附件清单 / 版本 —— 见 DR-008 不变式）。"""
    return pdf_render_cache.build_render_key(
        kind=RENDER_KIND_INSTANCE,
        scope_id=int(instance_id),
        version_id=int(inputs["version"].id),
        content=inputs["content"],
        meta=inputs["meta"],
        manifest=inputs["manifest"],
    )


async def render_instance_pdf(
    session: AsyncSession, *, principal: Principal, instance_id: int
) -> tuple[bytes, str, bool]:
    """**按当前内容**渲染实例归档 PDF（走缓存 + 并发闸）。

    返回 `(pdf_bytes, 建议文件名, cache_hit)`。**不写** `archive_file` /
    `archive_version` / `archive_form_pdf`，也不写存储对象 —— 只读。
    """
    inputs = await load_instance_render_inputs(session, principal=principal, instance_id=instance_id)
    key = instance_render_key(inputs, instance_id=instance_id)
    timeout = await _conversion_timeout(session)
    form = inputs["form"]
    docx_bytes = await asyncio.to_thread(
        build_form_docx_bytes,
        form_no=form.form_no,
        form_name=form.name,
        form_type=str(form.form_type),
        fields=inputs["fields"],
        content=inputs["content"],
        meta=inputs["meta"],
        generated_at=inputs["moment"],
        template_bytes=inputs["template_bytes"],
        layout_options=getattr(inputs["version"], "layout_options", None),
        version_id=int(inputs["version"].id),
    )
    data, hit = await pdf_render_cache.get_or_render(
        key=key,
        render=lambda: asyncio.to_thread(render_docx_to_pdf_bytes, docx_bytes, timeout=timeout),
        log_extra={"instance_id": int(instance_id), "kind": RENDER_KIND_INSTANCE},
    )
    return data, inputs["file_name"], hit


def _page_break_paragraph() -> Any:
    """分页符段落（合并 DOCX 时用于段间分隔）—— 纯构造，无副作用。"""
    paragraph = OxmlElement("w:p")
    run = OxmlElement("w:r")
    page_break = OxmlElement("w:br")
    page_break.set(qn("w:type"), "page")
    run.append(page_break)
    paragraph.append(run)
    return paragraph


def merge_docx_bytes(parts: list[bytes]) -> bytes:
    """纯函数：把 N 份 DOCX（同一渲染管线产出）**合成一份**（Phase 134 §8.1）。

    为什么合并发生在 **DOCX 层**而不是 PDF 层：`PyMuPDF(fitz)` 是**可选**依赖
    （本机未装、不在 `requirements.txt`），PDF 层合并要给生产镜像加依赖、还要跑
    **N 次** soffice（实测每次 5.14s / 峰值 221MB）；DOCX 层**零新依赖**、只跑 **1 次**。

    规则：逐份深拷贝源文档 `body` 的子元素（**跳过** `sectPr` —— 节属性只保留合并
    文档自己那份），相邻两份之间插一个分页符。单份时原样返回（不做无谓往返）。
    """
    if not parts:
        raise bad_request("没有可渲染的内容分段", ErrorCode.BAD_REQUEST)
    if len(parts) == 1:
        return parts[0]

    merged = Document()
    body = merged.element.body
    # 清掉默认模板自带内容，只留 `sectPr`（它必须是 `body` 的**最后一个**元素）
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)
    sect = body.find(qn("w:sectPr"))
    for index, part in enumerate(parts):
        block: list[Any] = [_page_break_paragraph()] if index else []
        source_body = Document(io.BytesIO(part)).element.body
        block.extend(child for child in list(source_body) if child.tag != qn("w:sectPr"))
        for child in block:
            copied = copy.deepcopy(child)
            if sect is not None:
                sect.addprevious(copied)
            else:
                body.append(copied)
    # 合并件是新建的 Document()：样式层来自默认模板，这里再压一遍宋体
    return _save_docx_with_policy(merged, form_no="merged")


def revision_render_key(*, revision_id: int, segments: list[dict[str, Any]]) -> str:
    """历史版本渲染的缓存 key —— **覆盖全部渲染输入**（DR-008 不变式）。

    聚合版本有 N 段（各一套 content / 表版本 / meta / 附件清单）→ **每段都进 key**：
    漏任一段 = "改了某张表，预览不变"，那是本批最严重的错。
    """
    return pdf_render_cache.build_render_key(
        kind=RENDER_KIND_REVISION,
        scope_id=int(revision_id),
        version_id=int(segments[0]["version"].id) if len(segments) == 1 else None,
        content=[[int(s["instance"].id), s["content"]] for s in segments],
        meta=[
            {
                "instance_id": int(s["instance"].id),
                "version_id": int(s["version"].id),
                "meta": s["meta"],
            }
            for s in segments
        ],
        manifest=[s["manifest"] for s in segments],
    )


async def _load_revision(session: AsyncSession, revision_id: int) -> ArchiveRevision:
    """按 id 取一条 revision（**两类都认** —— 材料级 / 档案级由内容字段分流）。"""
    revision = await session.get(ArchiveRevision, int(revision_id))
    if revision is None:
        raise not_found("版本不存在", ErrorCode.VERSION_NOT_FOUND)
    return revision


def _revision_content(revision: ArchiveRevision) -> dict[str, Any]:
    """该版本的内容快照（非 dict 一律当空 —— 渲染不能因为脏数据炸）。"""
    raw = revision.content_json
    return raw if isinstance(raw, dict) else {}


def _revision_file_name(*, base: str, revision_no: int) -> str:
    """历史版本预览文件名 = 基础名 + 版本号（同一份材料连看好几版时标签页可区分）。"""
    stem = base[:-4] if base.lower().endswith(".pdf") else base
    return f"{sanitize_filename_part(stem)}_历史版本{int(revision_no)}.pdf"


async def _entry_revision_segments(
    session: AsyncSession, *, revision: ArchiveRevision, item: Any
) -> list[dict[str, Any]]:
    """**材料级** revision 的渲染分段（恒为 1 段）：内容取 `revision.content_json`。

    字段规格用**实例自己的** `version`（`instance.version_id`）—— 内容快照与字段规格
    同源于该实例，最不易错配；`item.form_version_id` 只作**观测**，不一致就记 warn
    （不静默 —— 不一致往往意味着数据被人工改过，留痕便于排查）。
    """
    instance_id = getattr(item, "form_instance_id", None)
    if instance_id is None:
        raise bad_request("该材料没有在线表格，无法渲染 PDF", ErrorCode.BAD_REQUEST)
    instance, form, version, task_item, _data = await form_service._load_instance(  # noqa: SLF001
        session, int(instance_id)
    )
    item_version_id = getattr(item, "form_version_id", None)
    if item_version_id is not None and int(item_version_id) != int(version.id):
        logger.warning(
            "revision_render_version_mismatch",
            extra={
                "revision_id": int(revision.id),
                "instance_id": int(instance_id),
                "instance_version_id": int(version.id),
                "item_form_version_id": int(item_version_id),
            },
        )
    return [
        await assemble_render_inputs(
            session,
            instance=instance,
            form=form,
            version=version,
            item=task_item,
            content=_revision_content(revision),
        )
    ]


async def _archive_revision_segments(
    session: AsyncSession, *, revision: ArchiveRevision, archive: Any
) -> list[dict[str, Any]]:
    """**档案级** revision 的渲染分段：聚合内容 `{ "<instance_id>": {…} }` 逐实例一段。

    分段顺序取自 `MaintenanceItem` 的 `id.asc()` —— 与
    `archive_entry_service.archive_aggregate_content` 的聚合顺序**同序**
    （JSONB 不保序，只能按材料重建）；键已失效（实例被删）的段**跳过**，不留空段。
    """
    aggregate = _revision_content(revision)
    keys = [int(key) for key in aggregate if str(key).isdigit()]
    if not keys:
        raise bad_request("该版本没有可渲染的内容分段", ErrorCode.BAD_REQUEST)
    rows = (
        (
            await session.execute(
                select(MaintenanceItem.form_instance_id)
                .where(
                    MaintenanceItem.archive_id == int(archive.id),
                    MaintenanceItem.form_instance_id.in_(keys),
                )
                .order_by(MaintenanceItem.id.asc())
            )
        )
        .scalars()
        .all()
    )
    ordered: list[int] = []
    for value in rows:
        if value is None:
            continue
        instance_id = int(value)
        if instance_id not in ordered:
            ordered.append(instance_id)
    segments: list[dict[str, Any]] = []
    for instance_id in ordered:
        try:
            instance, form, version, task_item, _data = await form_service._load_instance(  # noqa: SLF001
                session, instance_id
            )
        except BusinessError:
            logger.warning(
                "revision_render_segment_skipped",
                extra={"revision_id": int(revision.id), "instance_id": instance_id},
            )
            continue
        segments.append(
            await assemble_render_inputs(
                session,
                instance=instance,
                form=form,
                version=version,
                item=task_item,
                content=aggregate.get(str(instance_id)) or {},
            )
        )
    if not segments:
        raise bad_request("该版本没有可渲染的内容分段", ErrorCode.BAD_REQUEST)
    return segments


async def render_revision_pdf(
    session: AsyncSession, *, principal: Principal, revision_id: int
) -> tuple[bytes, str, bool]:
    """**按该历史版本的内容快照**渲染归档 PDF（走缓存 + 并发闸）。

    返回 `(pdf_bytes, 建议文件名, cache_hit)`。与 Phase 129 同为**只读视图**：
    **不写** `archive_file` / `archive_version` / `archive_form_pdf`，也不写存储对象；
    区别只在**内容来源** —— 这里是 `archive_revision.content_json`（该版本快照），
    Phase 129 是 `archive_form_data.content`（当前内容）。

    权限（**复用既有一族判据，不新造权限码**，终判在服务层）：
    - 材料级 revision（`maintenance_item_id` 非空）→ `can_read_entry`（与
      `get_entry_revision` 同一判据）；
    - 档案级 revision（`maintenance_item_id IS NULL`）→ `_archive_revision_read_ok`
      （与 `get_archive_revision` 同一判据）。
    """
    # 局部 import：`archive_entry_service` 体量大且与本模块无模块级依赖，
    # 局部引可彻底避免将来出现循环 import。
    from app.services import archive_entry_service

    revision = await _load_revision(session, revision_id)
    if revision.maintenance_item_id is not None:
        item, archive = await archive_entry_service._load_entry(  # noqa: SLF001
            session, int(revision.maintenance_item_id)
        )
        if not archive_entry_service.can_read_entry(principal, item, archive):
            raise forbidden("超出数据范围，无法查看该版本", ErrorCode.DATA_SCOPE_DENIED)
        segments = await _entry_revision_segments(session, revision=revision, item=item)
        base_name = str(segments[0]["file_name"])
    else:
        archive = await archive_entry_service._load_archive(  # noqa: SLF001
            session, int(revision.archive_id)
        )
        if not await archive_entry_service._archive_revision_read_ok(  # noqa: SLF001
            session, principal, archive
        ):
            raise forbidden("超出数据范围，无法查看该档案", ErrorCode.DATA_SCOPE_DENIED)
        segments = await _archive_revision_segments(session, revision=revision, archive=archive)
        archive_name = sanitize_filename_part(str(getattr(archive, "name", "") or "")) or "档案"
        base_name = f"{archive_name}.pdf"

    key = revision_render_key(revision_id=revision_id, segments=segments)
    timeout = await _conversion_timeout(session)
    docx_parts = [
        await asyncio.to_thread(
            build_form_docx_bytes,
            form_no=segment["form"].form_no,
            form_name=segment["form"].name,
            form_type=str(segment["form"].form_type),
            fields=segment["fields"],
            content=segment["content"],
            meta=segment["meta"],
            generated_at=segment["moment"],
            template_bytes=segment["template_bytes"],
            layout_options=getattr(segment["version"], "layout_options", None),
            version_id=int(segment["version"].id),
        )
        for segment in segments
    ]
    docx_bytes = merge_docx_bytes(docx_parts)
    data, hit = await pdf_render_cache.get_or_render(
        key=key,
        render=lambda: asyncio.to_thread(render_docx_to_pdf_bytes, docx_bytes, timeout=timeout),
        log_extra={"revision_id": int(revision_id), "kind": RENDER_KIND_REVISION},
    )
    return data, _revision_file_name(base=base_name, revision_no=int(revision.revision_no)), hit


def _virtual_render_item(
    *, instance_id: int, inputs: dict[str, Any], key: str, cached: bool
) -> dict[str, Any]:
    """虚拟渲染视图项（不是 `archive_form_pdf` 行 —— 无存储、无编号占用）。"""
    return {
        "id": int(instance_id),
        "instance_id": int(instance_id),
        "version_id": int(inputs["version"].id),
        "pdf_no": None,
        "file_name": inputs["file_name"],
        "file_hash": None,
        "file_size": None,
        "generated_by": None,
        "generated_at": inputs["moment"],
        "render_key": key,
        "cached": bool(cached),
        "virtual": True,
    }


async def instance_render_view(
    session: AsyncSession, *, principal: Principal, instance_id: int, include_history: bool = False
) -> list[dict[str, Any]]:
    """实例的「归档件」列表 —— **按当前内容渲染的视图**（Phase 129）。

    默认只返回 1 条虚拟项；`include_history=True` 时**追加**存量的
    `archive_form_pdf` 成果（149 条那批，可查但默认不显示 —— 见 DR-008）。
    """
    inputs = await load_instance_render_inputs(session, principal=principal, instance_id=instance_id)
    key = instance_render_key(inputs, instance_id=instance_id)
    cached = (await pdf_render_cache.cache_get(key)) is not None
    items = [_virtual_render_item(instance_id=instance_id, inputs=inputs, key=key, cached=cached)]
    if include_history:
        rows = await session.execute(
            select(ArchiveFormPdf)
            .where(ArchiveFormPdf.instance_id == int(instance_id))
            .order_by(ArchiveFormPdf.generated_at.desc(), ArchiveFormPdf.id.desc())
        )
        for pdf in rows.scalars().all():
            legacy = pdf_read(pdf)
            legacy["virtual"] = False
            items.append(legacy)
    return items


__all__ = [
    "TemplateFillResult",
    "apply_layout_footer",
    "apply_layout_meta",
    "assemble_render_inputs",
    "build_form_docx_bytes",
    "build_pdf_file_name",
    "build_pdf_no",
    "fill_template",
    "fill_template_by_bindings",
    "generate_pdf",
    "generate_pdf_for_revision",
    "instance_for_item",
    "instance_render_key",
    "instance_render_view",
    "instances_for_item",
    "is_markdown_field",
    "list_pdfs",
    "load_instance_render_inputs",
    "merge_docx_bytes",
    "pdf_columns",
    "pdf_for_download",
    "pdf_read",
    "render_docx_bytes",
    "render_docx_to_pdf_bytes",
    "render_empty_pdf",
    "render_instance_pdf",
    "render_revision_pdf",
    "resolve_filler",
    "revision_render_key",
    "sanitize_filename_part",
]