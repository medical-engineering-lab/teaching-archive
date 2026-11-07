"""Phase 174：宋体统一整改 —— 后端契约。

学校要求档案 PDF 全部宋体。DOCX 这一侧必须能证明三件事：

1. **四件套齐全**：`w:ascii` / `w:hAnsi` = SimSun、`w:eastAsia` = 宋体、`w:cs` = SimSun，
   且没有任何 `*Theme` 残留（主题字体会盖过显式字体）；
2. **两条路径都覆盖**：模板填充（`template_bytes`）与合成版式（`render_docx_bytes`）；
3. **模板自带的 run 也覆盖**：字段名 / 说明 / 落款不在我们代码里，只能靠保存前统一扫。

本机没有 LibreOffice，`pdffonts` 级别的验证留给容器（见 `docs/phase174-simsun-unification.md`
的验收清单）；这里把「进 soffice 之前」的 DOCX 钉死。
"""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any

import pytest
from docx import Document
from docx.oxml.ns import qn

from app.models.enums import FormType
from app.models.form import ArchiveFormField
from app.services import docx_font, form_pdf_service, pdf_render_cache
from app.services.form_field_layout import (
    V2_FIELD_SETS,
    simsun_template_object_key,
    v2_template_object_key,
)
from scripts.build_form_template_v2 import build_template_v2_docx
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX
from scripts.seed_forms import SEED_FORM_FIELDS

NOW = datetime(2026, 10, 21, 10, 0, 0)
META = {"year_label": "2026-2027", "term_label": "全学年", "responsible": "张三"}


# --------------------------------------------------------------------------- #
# 工具
# --------------------------------------------------------------------------- #
def _fields_from_seed(form_no: str) -> list[ArchiveFormField]:
    return [
        ArchiveFormField(
            key=spec["key"],
            label=spec["label"],
            field_type=spec["field_type"],
            required=bool(spec.get("required")),
            options=spec.get("options"),
            sort_order=index,
        )
        for index, spec in enumerate(SEED_FORM_FIELDS[form_no], start=1)
    ]


def _render(form_no: str, form_type: str, content: dict[str, Any]) -> Any:
    data = form_pdf_service.render_docx_bytes(
        form_no=form_no,
        form_name="测试",
        form_type=form_type,
        fields=_fields_from_seed(form_no),
        content=content,
        meta=META,
        generated_at=NOW,
    )
    return data, Document(io.BytesIO(data))


def _rfonts_of(run: Any) -> Any:
    rpr = run._element.find(qn("w:rPr"))  # noqa: SLF001 - 用例就是要看原始 XML
    assert rpr is not None, "run 缺少 w:rPr"
    rfonts = rpr.find(qn("w:rFonts"))
    assert rfonts is not None, "run 缺少 w:rFonts"
    return rfonts


# --------------------------------------------------------------------------- #
# 1. docx_font 本身
# --------------------------------------------------------------------------- #
def test_normalize_writes_all_four_channels_and_strips_theme() -> None:
    doc = Document()
    paragraph = doc.add_paragraph()
    run = paragraph.add_run("中文 English 123")
    # 故意先写「只设 name」的老做法 + 主题引用 —— 这正是历史 bug 的形态
    run.font.name = "Calibri"
    rfonts = _rfonts_of(run)
    rfonts.set(qn("w:asciiTheme"), "minorHAnsi")
    rfonts.set(qn("w:eastAsiaTheme"), "minorEastAsia")

    problems_before = docx_font.audit_document_fonts(doc)
    assert problems_before, "审计必须能发现未统一的字体"

    docx_font.normalize_document_fonts(doc)

    assert docx_font.audit_document_fonts(doc) == []
    rfonts = _rfonts_of(run)
    assert rfonts.get(qn("w:ascii")) == "SimSun"
    assert rfonts.get(qn("w:hAnsi")) == "SimSun"
    assert rfonts.get(qn("w:eastAsia")) == "宋体"
    assert rfonts.get(qn("w:cs")) == "SimSun"
    assert rfonts.get(qn("w:asciiTheme")) is None
    assert rfonts.get(qn("w:eastAsiaTheme")) is None


def test_normalize_covers_paragraph_mark_rpr() -> None:
    """段落标记的 `w:pPr/w:rPr` 不在任何 `w:r` 里 —— 表 42/43/75 的「楷体」就藏在这。

    只遍历 `w:r` 的写法会让这处漏网：Word 用它决定空行高与段落缺省字体。
    """
    doc = Document()
    paragraph = doc.add_paragraph("正文")
    ppr = paragraph._p.get_or_add_pPr()  # noqa: SLF001
    from docx.oxml import OxmlElement

    mark_rpr = OxmlElement("w:rPr")
    mark_rfonts = OxmlElement("w:rFonts")
    mark_rfonts.set(qn("w:eastAsia"), "楷体")
    mark_rpr.append(mark_rfonts)
    ppr.append(mark_rpr)

    docx_font.normalize_document_fonts(doc)

    assert mark_rfonts.get(qn("w:eastAsia")) == "宋体"
    assert docx_font.audit_document_fonts(doc) == []


def test_normalize_covers_header_and_footer() -> None:
    doc = Document()
    doc.sections[0].header.paragraphs[0].text = "页眉"
    doc.sections[0].footer.paragraphs[0].text = "页脚"
    docx_font.normalize_document_fonts(doc)

    for part in (doc.sections[0].header, doc.sections[0].footer):
        for paragraph in part.paragraphs:
            for run in paragraph.runs:
                assert _rfonts_of(run).get(qn("w:eastAsia")) == "宋体"
    assert docx_font.audit_document_fonts(doc) == []


def test_foreign_font_scan_ignores_body_text_but_catches_real_fonts() -> None:
    """正文里写着「楷体」两个字不等于用了楷体 —— 按字符串扫会误判（实测 3 张表中招）。"""
    doc = Document()
    doc.add_paragraph("请用楷体书写")
    docx_font.normalize_document_fonts(doc)
    buffer = io.BytesIO()
    doc.save(buffer)
    assert docx_font.foreign_fonts_in_docx(buffer.getvalue()) == []

    dirty = Document()
    dirty.add_paragraph().add_run("x").font.name = "Noto Sans CJK SC"
    dirty_buffer = io.BytesIO()
    dirty.save(dirty_buffer)
    hits = docx_font.foreign_fonts_in_docx(dirty_buffer.getvalue())
    assert "Noto Sans" in hits


# --------------------------------------------------------------------------- #
# 2. 合成版式：重点表逐张过
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("form_no", "form_type", "content"),
    [
        ("1", str(FormType.DOC), {"history": "1958 年建系。"}),
        ("10", str(FormType.REPEATING), {"rows": [{"name": "张三"}]}),
        ("18-1", str(FormType.SEMESTER_TABLE), {"rows": [{"name": "张三"}]}),
        ("23", str(FormType.RICH), {"name": "李四", "record": "试讲内容：**重点**"}),
        ("19", str(FormType.MATRIX), {"cells": {"理论课__正高职-人数": "3"}}),
        ("77", str(FormType.COMPOSITE), {"cells": {"册数__公共图书": "12"}, "plan": "扩图书。"}),
    ],
)
def test_synthetic_rendering_is_all_simsun(form_no: str, form_type: str, content: dict) -> None:
    data, doc = _render(form_no, form_type, content)
    assert docx_font.audit_document_fonts(doc) == []
    assert docx_font.foreign_fonts_in_docx(data) == []


def test_code_block_and_inline_code_use_simsun() -> None:
    """富文本里的代码块原来写死 Consolas —— 学校要求整份档案宋体，必须一起改。"""
    data = form_pdf_service.render_docx_bytes(
        form_no="23",
        form_name="测试",
        form_type=str(FormType.RICH),
        fields=_fields_from_seed("23"),
        content={"record": "行内 `code` 与\n\n```\nblock\n```\n"},
        meta=META,
        generated_at=NOW,
    )
    doc = Document(io.BytesIO(data))
    assert docx_font.audit_document_fonts(doc) == []
    assert b"Consolas" not in data
    assert "Consolas" not in docx_font.foreign_fonts_in_docx(data)


# --------------------------------------------------------------------------- #
# 3. 模板填充路径（含模板自带 run）
# --------------------------------------------------------------------------- #
def test_template_path_output_is_all_simsun() -> None:
    template_bytes = build_template_v2_docx(DEFAULT_SOURCE_DOCX, "1")
    fields = [
        ArchiveFormField(
            key=spec["key"],
            label=spec["label"],
            field_type=spec["field_type"],
            required=bool(spec.get("required")),
            options=spec.get("options"),
            sort_order=index,
        )
        for index, spec in enumerate(V2_FIELD_SETS["1"], start=1)
    ]
    content = {spec["key"]: f"{spec['label']}内容" for spec in V2_FIELD_SETS["1"]}

    data = form_pdf_service.build_form_docx_bytes(
        form_no="1",
        form_name="学校基本情况",
        form_type=str(FormType.DOC),
        fields=fields,
        content=content,
        meta=META,
        generated_at=NOW,
        template_bytes=template_bytes,
    )
    doc = Document(io.BytesIO(data))
    assert docx_font.audit_document_fonts(doc) == []
    assert docx_font.foreign_fonts_in_docx(data) == []
    # 模板自带的标题段落也被统一（不是只有我们填进去的内容）
    assert doc.paragraphs[0].runs, "模板首段应有 run"
    assert _rfonts_of(doc.paragraphs[0].runs[0]).get(qn("w:eastAsia")) == "宋体"


def test_v1_template_from_source_is_normalized() -> None:
    """v1 模板（`build_template_docx`）在生成期就压成宋体 —— 77 张表批量验证的单表版。"""
    from scripts.build_form_templates import build_template_docx, plan

    positions = next(pos for form_no, _name, pos in plan(DEFAULT_SOURCE_DOCX) if form_no == "23")
    data = build_template_docx(DEFAULT_SOURCE_DOCX, positions, "23", "新教师试讲记录")
    doc = Document(io.BytesIO(data))
    assert docx_font.audit_document_fonts(doc) == []
    assert docx_font.foreign_fonts_in_docx(data) == []


# --------------------------------------------------------------------------- #
# 4. 其它输出面与配置
# --------------------------------------------------------------------------- #
def test_attachment_list_is_all_simsun() -> None:
    data = form_pdf_service.render_attachment_list_docx(
        title="附件清单",
        meta=META,
        attachments=[
            {
                "seq": 1,
                "file_name": "照片.jpg",
                "size_text": "1.0 MB",
                "uploaded_by_name": "张三",
                "uploaded_at_text": "2026-10-21",
            }
        ],
        generated_at=NOW,
    )
    doc = Document(io.BytesIO(data))
    assert docx_font.audit_document_fonts(doc) == []
    assert docx_font.foreign_fonts_in_docx(data) == []


def test_merged_docx_is_all_simsun() -> None:
    first = form_pdf_service.render_docx_bytes(
        form_no="1",
        form_name="甲",
        form_type=str(FormType.DOC),
        fields=_fields_from_seed("1"),
        content={},
        meta=META,
        generated_at=NOW,
    )
    second = form_pdf_service.render_docx_bytes(
        form_no="1",
        form_name="乙",
        form_type=str(FormType.DOC),
        fields=_fields_from_seed("1"),
        content={},
        meta=META,
        generated_at=NOW,
    )
    merged = form_pdf_service.merge_docx_bytes([first, second])
    doc = Document(io.BytesIO(merged))
    assert docx_font.audit_document_fonts(doc) == []
    assert docx_font.foreign_fonts_in_docx(merged) == []


def test_simsun_template_object_key_and_cache_prefix() -> None:
    assert simsun_template_object_key("23") == "form-templates/23/simsun/template.docx"
    # v2 与宋体模板共用同一对象：避免「v2 路径里还是旧字体模板」
    assert v2_template_object_key("23") == simsun_template_object_key("23")
    # 渲染口径变了，旧缓存必须整体作废
    # （Phase 176 再从 v2 升到 v3：富文本块级渲染 + 模板 A4 版面，产出版式变了）
    assert pdf_render_cache.CACHE_PREFIX == "tams:pdfrender:v4:"
