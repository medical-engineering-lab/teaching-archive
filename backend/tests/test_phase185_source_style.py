"""Phase 185：原表样式还原（表号行 + 标题段 + 表头 `tblHeader` + 分区字体 + 落款右对齐）。

用户报的现象是「生成的 PDF 与学校 85 表原件对不上」：标题被压成宋体、表头字体不对、
表号和标题挤成一段、落款靠空格凑位。根因是 Phase 174 的「全文压成宋体」——
它解决了 Noto/Calibri 混入，也顺手把原表的楷体标题抹平了。

这里钉住五件事（全部可在无 DB / 无 LibreOffice 的本机断言）：

1. **标题是两段**：`TamsSourceLabel`（表号）+ `TamsSourceTitle`（标题），文本与
   `source_template_styles_generated` 完全一致（含 `发 展 史` 这种排版空格）；
2. **标题字体按 run 保留**：楷体 18pt 为主体（77 个 run），例外是表 1（22pt）、
   表 8 的「博 」（黑体 16pt）、表 60 第二个 run（16pt）、表 19 中间那个 run（不写字号，
   继承段落样式）—— `normalize_document_fonts` 不得覆盖；
3. **表头行打 `w:tblHeader`**：数量与清单一致（表 77 是两层、表 23 靠人工钉死）；
4. **分区审计**：正文=宋体、表号/表头=宋体+Times New Roman、标题=楷体，三者都不许串；
5. **落款右对齐**：`填表人` 与 `日期` 之间是制表符 + 右制表位，不是全角空格。

字体**文件**是否存在不在本测试范围内（本机没有 simkai.ttf 也应当全绿）——
容器字体由 `backend/Dockerfile` 的 `fc-match` 硬断言把关。
"""

from __future__ import annotations

import io
from datetime import datetime

import pytest
from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml.ns import qn
from docx.shared import Pt

from app.services import docx_font
from app.services.form_field_layout import (
    simsun_template_object_key,
    source_style_template_object_key,
)
from app.services.form_pdf_service import _footer_paragraph, _text_width_inches
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX
from scripts.source_template_style import (
    apply_source_header_rows,
    apply_source_title,
    extract,
    style_of,
)
from scripts.source_template_styles_generated import SOURCE_STYLES

#: 覆盖全部特殊形态的样板表：
#: 1=22pt / 8=黑体混排 / 12=标题挤在一段 / 19=两层表头+标题里有宋体 run /
#: 23=人工钉表头 / 45=两层表头 / 77=三张物理表、只有前两张有表头
SAMPLE_FORMS = ("1", "8", "12", "19", "23", "45", "77")


# --------------------------------------------------------------------------- #
# 夹具
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def source_path():
    if not DEFAULT_SOURCE_DOCX.exists():
        pytest.skip(f"权威 docx 不存在：{DEFAULT_SOURCE_DOCX}")
    return DEFAULT_SOURCE_DOCX


@pytest.fixture(scope="module")
def jobs(source_path):
    from scripts.build_form_templates import plan

    return {form_no: (name, positions) for form_no, name, positions in plan(source_path)}


@pytest.fixture(scope="module")
def all_templates(source_path, jobs):
    """全量 80 张表的构建产物（约 15s；这是「80 张快照」的唯一真实来源）。"""
    from scripts.normalize_form_templates import build_simsun_template

    return {
        form_no: build_simsun_template(source_path, form_no, *jobs[form_no])
        for form_no in jobs
    }


def _paragraphs_by_style(doc: object, style_name: str) -> list:
    return [para for para in doc.paragraphs if para.style.name == style_name]


def _header_row_count(doc: object) -> int:
    return sum(
        1
        for tr in doc.element.body.iter(qn("w:tr"))
        if (tr_pr := tr.find(qn("w:trPr"))) is not None
        and tr_pr.find(qn("w:tblHeader")) is not None
    )


# --------------------------------------------------------------------------- #
# 一、生成清单必须与权威 docx 同步
# --------------------------------------------------------------------------- #
def test_generated_styles_match_source(source_path):
    """`source_template_styles_generated.py` 不能过期（改了提取规则要重新生成）。"""
    fresh = extract(source_path)
    assert set(fresh) == set(SOURCE_STYLES), "表号集合不一致：生成文件过期"
    mismatched = [form_no for form_no in fresh if fresh[form_no] != SOURCE_STYLES[form_no]]
    assert not mismatched, f"这些表的样式与源 docx 不一致（重跑 --write）：{mismatched}"


def test_every_form_has_two_part_title():
    """80 张表都必须有表号段 + 标题段，且标题非空。"""
    missing = [
        form_no
        for form_no, style in SOURCE_STYLES.items()
        if not style.get("label_text") or not style.get("title_text", "").strip()
    ]
    assert not missing, f"缺表号或标题：{missing}"
    assert len(SOURCE_STYLES) == 80, (
        "清单应为 80 张表（82 张物理表按归属聚合；只有 39 是无独立物理表的逻辑表）"
    )


def test_title_sizes_are_per_run_not_uniform():
    """字号必须按 run 保留源表值，不能一刀切成 18pt。

    真实分布（从源 docx 统计，Phase 188 后 80 张）：楷体 18pt × 76、楷体 22pt × 1（表 1）、
    黑体 16pt × 1（表 8「博 」）、楷体 16pt × 1（表 60）、无字号 × 1（表 19）。
    表 21-2 的源段没有标题字体（12pt 宋体），按异常口径收敛成楷体 18pt 粗 —— 见 `TITLE_ANOMALIES`。
    """
    assert SOURCE_STYLES["1"]["title_runs"][0]["size_pt"] == 22.0
    assert SOURCE_STYLES["60"]["title_runs"][1]["size_pt"] == 16.0
    assert SOURCE_STYLES["19"]["title_runs"][1]["size_pt"] is None
    bo = SOURCE_STYLES["8"]["title_runs"]
    assert bo[0]["east_asia"] == "黑体" and bo[0]["size_pt"] == 16.0
    assert bo[1]["east_asia"] == "楷体_GB2312" and bo[1]["size_pt"] == 18.0


def test_label_size_is_12pt_everywhere():
    """12pt 是**表号段**的字号（不是标题），源表 80 张一致。"""
    odd = {form_no: style["label_size_pt"] for form_no, style in SOURCE_STYLES.items()
           if style["label_size_pt"] != 12.0}
    assert not odd, f"表号段字号异常：{odd}"


def test_title_keeps_source_spacing():
    """标题里的排版空格（`发 展 史`）是版式的一部分，不能被归一掉。"""
    assert SOURCE_STYLES["1"]["title_text"] == "发 展 史"
    assert SOURCE_STYLES["77"]["title_text"] == "图 书 资 料"


# --------------------------------------------------------------------------- #
# 二、模板结构：两段标题 + 表头标记
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("form_no", SAMPLE_FORMS)
def test_template_has_label_and_title_paragraphs(all_templates, form_no):
    doc = Document(io.BytesIO(all_templates[form_no]))
    style = style_of(form_no)
    labels = _paragraphs_by_style(doc, docx_font.LABEL_STYLE_NAME)
    titles = _paragraphs_by_style(doc, docx_font.TITLE_STYLE_NAME)

    assert len(labels) == 1, f"表{form_no} 表号段应为 1 段"
    assert len(titles) == 1, f"表{form_no} 标题段应为 1 段（不是把表号和标题挤在一起）"
    assert labels[0].text.strip() == style["label_text"]
    assert titles[0].text.strip() == style["title_text"].strip()
    # 顺序：表号在标题之前（源表就是这么排的）
    body_children = list(doc.element.body)
    assert body_children.index(labels[0]._p) < body_children.index(titles[0]._p)


@pytest.mark.parametrize("form_no", SAMPLE_FORMS)
def test_title_runs_keep_source_fonts(all_templates, form_no):
    doc = Document(io.BytesIO(all_templates[form_no]))
    title = _paragraphs_by_style(doc, docx_font.TITLE_STYLE_NAME)[0]
    style = style_of(form_no)

    assert len(title.runs) == len(style["title_runs"])
    for run, spec in zip(title.runs, style["title_runs"], strict=True):
        rfonts = run._element.find(qn("w:rPr")).find(qn("w:rFonts"))
        assert rfonts.get(qn("w:eastAsia")) == spec["east_asia"], (
            f"表{form_no} 标题 run {run.text!r} 字体被改掉了"
        )
        assert rfonts.get(qn("w:ascii")) == "Times New Roman"
        if spec["size_pt"]:
            assert run.font.size is not None
            assert run.font.size.pt == spec["size_pt"]
        # 主题字体属性会盖过上面的显式字体
        assert rfonts.get(qn("w:asciiTheme")) is None


@pytest.mark.parametrize("form_no", SAMPLE_FORMS)
def test_header_rows_marked(all_templates, form_no):
    doc = Document(io.BytesIO(all_templates[form_no]))
    style = style_of(form_no)
    expected = sum(len(rows) for rows in style["header_rows"])
    assert _header_row_count(doc) == expected, f"表{form_no} 表头行标记数不对"


def test_multi_layer_header_survives():
    """表 77 的两张物理表各 2 层表头（Phase 188：第三张大书写框已归表 78）。"""
    assert SOURCE_STYLES["77"]["header_rows"] == [[0, 1], [0, 1]]
    assert SOURCE_STYLES["45"]["header_rows"] == [[0, 1]]
    # 表 23 是人工钉死的（第 0 行有空单元格，自动规则判不出）
    assert SOURCE_STYLES["23"]["header_rows"] == [[0]]
    # 表 21-2 同理（「学生名单」后有一个空格），Phase 188 钉死为表头
    assert SOURCE_STYLES["21-2"]["header_rows"] == [[0]]


def test_one_by_one_box_is_not_header():
    """表 42/43/38/40/78 的 1×1 是书写框，不能当表头（否则跨页会重复一个空大框）。"""
    for form_no in ("42", "43", "38", "40", "78"):
        assert SOURCE_STYLES[form_no]["template_tables"] == 1
        assert SOURCE_STYLES[form_no]["header_rows"] == [[]]


# --------------------------------------------------------------------------- #
# 三、分区字体：审计通过 + 标题不被压平
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("form_no", SAMPLE_FORMS)
def test_template_passes_all_three_audits(all_templates, form_no):
    data = all_templates[form_no]
    doc = Document(io.BytesIO(data))
    assert docx_font.audit_document_fonts(doc) == []
    assert docx_font.audit_title_fonts(doc) == []
    assert docx_font.foreign_fonts_in_docx(data) == []


def test_normalize_keeps_title_and_stamps_body():
    """`normalize_document_fonts` 只压正文，标题的楷体与字号原样保留。"""
    doc = Document()
    docx_font.ensure_source_styles(doc)
    title = doc.add_paragraph(style=docx_font.TITLE_STYLE_NAME)
    run = title.add_run("发 展 史")
    run.font.size = Pt(22)
    docx_font.apply_title_font(run)

    body = doc.add_paragraph()
    body_run = body.add_run("正文")
    body_run.font.name = "Calibri"

    docx_font.normalize_document_fonts(doc)

    title_rfonts = run._element.find(qn("w:rPr")).find(qn("w:rFonts"))
    assert title_rfonts.get(qn("w:eastAsia")) == docx_font.TITLE_FONT_EAST_ASIA
    assert run.font.size.pt == 22

    body_rfonts = body_run._element.find(qn("w:rPr")).find(qn("w:rFonts"))
    assert body_rfonts.get(qn("w:eastAsia")) == docx_font.FONT_EAST_ASIA
    assert body_rfonts.get(qn("w:ascii")) == docx_font.FONT_ASCII


def test_region_priority_title_over_header():
    """标题/表号在表头行内也优先（优先级 标题 > 表号 > 表头 > 正文）。"""
    doc = Document()
    docx_font.ensure_source_styles(doc)
    table = doc.add_table(rows=1, cols=1)
    docx_font.mark_header_row(table.rows[0])
    cell_para = table.rows[0].cells[0].paragraphs[0]

    plain_run = cell_para.add_run("表头文字")
    assert docx_font.region_of(plain_run._element) == docx_font.REGION_HEADER

    cell_para.style = doc.styles[docx_font.LABEL_STYLE_NAME]
    assert docx_font.region_of(plain_run._element) == docx_font.REGION_LABEL

    cell_para.style = doc.styles[docx_font.TITLE_STYLE_NAME]
    assert docx_font.region_of(plain_run._element) == docx_font.REGION_TITLE


def test_label_and_header_use_times_new_roman():
    """表号段与表头行要用「宋体 + Times New Roman」，与源表 docDefaults 一致。"""
    doc = Document()
    docx_font.ensure_source_styles(doc)
    table = doc.add_table(rows=1, cols=1)
    docx_font.mark_header_row(table.rows[0])
    run = table.rows[0].cells[0].paragraphs[0].add_run("序号")
    docx_font.normalize_document_fonts(doc)

    rfonts = run._element.find(qn("w:rPr")).find(qn("w:rFonts"))
    assert rfonts.get(qn("w:eastAsia")) == docx_font.SOURCE_FONT_EAST_ASIA
    assert rfonts.get(qn("w:ascii")) == docx_font.SOURCE_FONT_ASCII


# --------------------------------------------------------------------------- #
# 四、落款：制表位右对齐
# --------------------------------------------------------------------------- #
def test_footer_uses_right_tab_stop_not_spaces():
    doc = Document()
    meta = {"responsible": "张三"}
    _footer_paragraph(doc, meta, datetime(2026, 10, 22))

    paragraph = doc.paragraphs[-1]
    texts = [run.text for run in paragraph.runs]
    assert texts[0] == "填表人：张三"
    assert texts[1] == "\t", "填表人与日期之间必须是制表符（空格凑位在不同页宽下会歪）"
    assert texts[2] == "日期：2026-10-22"
    assert "　　" not in "".join(texts), "不应再用全角空格凑位"

    stops = list(paragraph.paragraph_format.tab_stops)
    assert len(stops) == 1
    assert stops[0].alignment == WD_TAB_ALIGNMENT.RIGHT
    assert abs(stops[0].position.inches - _text_width_inches(doc)) < 0.01


def test_footer_falls_back_when_no_responsible():
    doc = Document()
    _footer_paragraph(doc, {}, datetime(2026, 1, 2))
    assert doc.paragraphs[-1].runs[0].text == "填表人：—"


# --------------------------------------------------------------------------- #
# 五、对象键：新对象、不覆盖
# --------------------------------------------------------------------------- #
def test_source_style_object_key_is_separate():
    key = source_style_template_object_key("23")
    assert key == "form-templates/23/source-style/template.docx"
    assert key != simsun_template_object_key("23")
    assert simsun_template_object_key("23") == "form-templates/23/simsun/template.docx"


# --------------------------------------------------------------------------- #
# 六、全量 80 张：结构 + 三项审计
# --------------------------------------------------------------------------- #
def test_all_templates_are_source_styled(all_templates):
    """一次跑完 80 张：每张都有两段标题、表头数对、三项审计全绿。"""
    problems: list[str] = []
    for form_no, data in all_templates.items():
        doc = Document(io.BytesIO(data))
        style = style_of(form_no)
        labels = _paragraphs_by_style(doc, docx_font.LABEL_STYLE_NAME)
        titles = _paragraphs_by_style(doc, docx_font.TITLE_STYLE_NAME)
        if len(labels) != 1 or len(titles) != 1:
            problems.append(f"表{form_no}: 表号段 {len(labels)} / 标题段 {len(titles)}")
        expected_headers = sum(len(rows) for rows in style["header_rows"])
        if _header_row_count(doc) != expected_headers:
            problems.append(
                f"表{form_no}: 表头行 {_header_row_count(doc)} ≠ 期望 {expected_headers}"
            )
        if docx_font.audit_document_fonts(doc):
            problems.append(f"表{form_no}: 正文字体审计未过")
        if docx_font.audit_title_fonts(doc):
            problems.append(f"表{form_no}: 标题字体审计未过")
        if docx_font.foreign_fonts_in_docx(data):
            problems.append(f"表{form_no}: 残留外来字体 {docx_font.foreign_fonts_in_docx(data)}")
    assert not problems, "\n".join(problems)


def test_builders_do_not_touch_source_docx(source_path):
    """模板构建是只读的：源 85 表 docx 的 mtime 不能被改动。"""
    before = source_path.stat().st_mtime_ns
    apply_source_title(Document(), "1")
    apply_source_header_rows(Document(), "1")
    assert source_path.stat().st_mtime_ns == before
