"""DOCX 字体策略（Phase 174 全宋体 → Phase 185 按区域分区）。

Phase 174 的规则是「全文压成宋体」。它在业务上解决了两件事（PDF 里不再冒 Noto / Calibri），
但也把**原表的标题与表头一起压平了**：源 docx 的标题是楷体（`楷体_GB2312`），
表头是「中文宋体 + 拉丁 Times New Roman」。全部变成宋体后与原件对不上，
学校一眼就能看出来。

Phase 185 改为**按区域**：

```text
区域            判定依据                       字体策略
-------------  -----------------------------  ------------------------------------
标题段          pStyle = TamsSourceTitle       原表字体（楷体；表8 的「博 」是黑体）
表号段          pStyle = TamsSourceLabel       宋体 + 拉丁 Times New Roman
表头行          w:trPr/w:tblHeader             宋体 + 拉丁 Times New Roman
正文 / 填写内容   其余                           宋体 SimSun（Phase 174 口径不变）
```

四条实现要点：

1. **标题「跳过」不是「不管」**：标题的字体**按 run** 由模板构建期写死（表 8 一个 run 是黑体），
   `normalize` 不覆盖它 —— 否则整段统一成宋体，等于把原表标题抹掉。
2. **表号 / 表头是「换一套四件套」，不是跳过**：它们的策略是统一的（宋体 + TNR），
   由 `normalize` 主动写入。这样空单元格的**段落标记**也一并搞定 ——
   只扫 run 会漏（空行高度与缺省字体由 `w:pPr/w:rPr` 决定）。
3. **样式层跳过两个标记样式**：`TamsSourceTitle` / `TamsSourceLabel` 存在的意义就是声明字体，
   压成宋体等于自废。其余样式（含 `docDefaults`）照旧统一宋体。
4. **字节级审计也分区**：标题里的楷体、表头里的 Times New Roman 都是**要保留**的，
   一刀切会把合格件判成违规（Phase 174 的 `foreign_fonts_in_docx` 就是这样）。

对外能力：

- `normalize_document_fonts(doc)` —— 分区统一，返回处理的 `w:rPr` 个数；
- `audit_document_fonts(doc)` —— 逐 run / 段落标记按区域校验（标题段走 `audit_title_fonts`）；
- `audit_title_fonts(doc)` —— 标题 run 必须是原表字体，不能被压成宋体；
- `foreign_fonts_in_docx(data)` —— 字节级扫描，分区判定；
- `mark_header_row(row)` / `ensure_source_styles(doc)` —— 构建模板时打标。

⚠️ 本模块**不碰 PDF**：PDF 由 LibreOffice 从 DOCX 转出，字体在 DOCX 阶段定死。
⚠️ 字体必须在容器里真实存在（`backend/Dockerfile` 用 `fc-match` 硬断言），
   否则 DOCX 写得再对，LibreOffice 也会换成 DejaVu / Noto。
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from typing import Any

from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import qn

# --------------------------------------------------------------------------- #
# 字体常量
# --------------------------------------------------------------------------- #
#: 正文 / 填写内容（Phase 174 口径不变）
FONT_ASCII = "SimSun"
FONT_EAST_ASIA = "宋体"
FONT_CS = "SimSun"

#: 源表「默认字体」（= 源 docx 的 `docDefaults`）：表号段与表头都用它。
#: 源文件里这两处的 run 只声明 `w:rFonts w:hint="eastAsia"`，字体靠继承 ——
#: 我们显式写出来，避免被 `normalize` 改过的样式层污染。
SOURCE_FONT_ASCII = "Times New Roman"
SOURCE_FONT_EAST_ASIA = "宋体"
SOURCE_FONT_CS = "Times New Roman"

#: 标题：源表绝大多数是楷体 18pt（表1 是 22pt、表8 的「博 」是黑体 16pt —— 按 run 原样保留）
TITLE_FONT_EAST_ASIA = "楷体_GB2312"
TITLE_FONT_ASCII = "Times New Roman"

#: 两个标记样式（顺序即优先级：标题 > 表号 > 表头 > 正文）
TITLE_STYLE_NAME = "TamsSourceTitle"
LABEL_STYLE_NAME = "TamsSourceLabel"

#: 标题允许出现的东亚字体（原表值）
TITLE_ALLOWED_EAST_ASIA: tuple[str, ...] = (
    "楷体_GB2312",
    "KaiTi_GB2312",
    "KaiTi",
    "楷体",
    "黑体",
    "SimHei",
)

#: 区域标记
REGION_BODY = "body"
REGION_TITLE = "title"
REGION_LABEL = "label"
REGION_HEADER = "header"

#: 区域 → 四件套。标题不在此表：它按 run 保留原表字体，`normalize` 一律跳过。
_POLICIES: dict[str, tuple[str, str, str]] = {
    REGION_BODY: (FONT_ASCII, FONT_EAST_ASIA, FONT_CS),
    REGION_LABEL: (SOURCE_FONT_ASCII, SOURCE_FONT_EAST_ASIA, SOURCE_FONT_CS),
    REGION_HEADER: (SOURCE_FONT_ASCII, SOURCE_FONT_EAST_ASIA, SOURCE_FONT_CS),
}

# rFonts 上会盖过显式字体的主题属性 —— 必须删掉
_THEME_ATTRS = ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme")

# 档案**正文**里不该出现的字体名（审计用；命中即视为未统一）
FOREIGN_FONT_TOKENS: tuple[str, ...] = (
    "Noto Sans",
    "Noto Serif",
    "DejaVu",
    "Microsoft YaHei",
    "微软雅黑",
    "PingFang",
    "Arial",
    "Calibri",
    "Cambria",
    "Consolas",
    "Courier New",
    "Times New Roman",
    "等线",
    "DengXian",
    "黑体",
    "SimHei",
    "楷体",
    "KaiTi",
    "仿宋",
    "FangSong",
)


# --------------------------------------------------------------------------- #
# 底层：确保 w:rPr / w:rFonts 存在并写入四件套
# --------------------------------------------------------------------------- #
def _ensure_rpr(run_el: Any) -> Any:
    """取 `w:rPr`，没有就插到 `w:r` 的第一个子节点（rPr 必须是首个子元素）。"""
    rpr = run_el.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        run_el.insert(0, rpr)
    return rpr


def _ensure_rfonts(rpr: Any) -> Any:
    """取 `w:rFonts`，没有就插到 `w:rPr` 首位（schema 顺序要求 rFonts 在最前）。"""
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.insert(0, rfonts)
    return rfonts


def _stamp(rfonts: Any, policy: tuple[str, str, str]) -> None:
    """写入四件套，并剥掉主题字体属性。"""
    ascii_font, east_asia, cs_font = policy
    rfonts.set(qn("w:ascii"), ascii_font)
    rfonts.set(qn("w:hAnsi"), ascii_font)
    rfonts.set(qn("w:eastAsia"), east_asia)
    rfonts.set(qn("w:cs"), cs_font)
    for attr in _THEME_ATTRS:
        key = qn(attr)
        if key in rfonts.attrib:
            del rfonts.attrib[key]


def _stamp_body(rfonts: Any) -> None:
    _stamp(rfonts, _POLICIES[REGION_BODY])


# --------------------------------------------------------------------------- #
# 区域判定（沿祖先链找 w:p / w:tr）
# --------------------------------------------------------------------------- #
def _ancestors(element: Any) -> Iterator[Any]:
    current = element.getparent()
    while current is not None:
        yield current
        current = current.getparent()


def _paragraph_style_id(paragraph_el: Any) -> str | None:
    ppr = paragraph_el.find(qn("w:pPr"))
    if ppr is None:
        return None
    style = ppr.find(qn("w:pStyle"))
    return None if style is None else style.get(qn("w:val"))


def is_title_paragraph(paragraph_el: Any) -> bool:
    """段落是否挂了 `TamsSourceTitle`（源表标题段的唯一标记）。"""
    return _paragraph_style_id(paragraph_el) == TITLE_STYLE_NAME


def is_label_paragraph(paragraph_el: Any) -> bool:
    """段落是否挂了 `TamsSourceLabel`（源表「表N」段）。"""
    return _paragraph_style_id(paragraph_el) == LABEL_STYLE_NAME


def _row_is_header(row_el: Any) -> bool:
    tr_pr = row_el.find(qn("w:trPr"))
    if tr_pr is None:
        return False
    node = tr_pr.find(qn("w:tblHeader"))
    if node is None:
        return False
    # `w:tblHeader` 无值即 true；显式 `w:val="0"/"false"` 才是关闭
    return node.get(qn("w:val")) not in ("0", "false", "off")


def region_of(element: Any) -> str:
    """从任意 rPr / rFonts / w:r 往上判区域：标题 > 表号 > 表头 > 正文。

    参数只要祖先链能走到 `w:p` / `w:tr` / `w:style` 即可。样式层也要判：
    `TamsSourceTitle` 那条样式的 rPr 里写的就是楷体，字节级审计不能把它当成正文违规。
    """
    for ancestor in _ancestors(element):
        if ancestor.tag == qn("w:p"):
            if is_title_paragraph(ancestor):
                return REGION_TITLE
            if is_label_paragraph(ancestor):
                return REGION_LABEL
        if ancestor.tag == qn("w:style"):
            style_id = ancestor.get(qn("w:styleId"))
            if style_id == TITLE_STYLE_NAME:
                return REGION_TITLE
            if style_id == LABEL_STYLE_NAME:
                return REGION_LABEL
        if ancestor.tag == qn("w:tr") and _row_is_header(ancestor):
            return REGION_HEADER
    return REGION_BODY


# --------------------------------------------------------------------------- #
# 遍历：正文 / 表格（含嵌套） / 页眉页脚
# --------------------------------------------------------------------------- #
def _header_footer_roots(doc: Any) -> Iterator[Any]:
    """页眉页脚根节点（跳过「链接到上一节」—— 那种情况没有独立 part）。"""
    seen: set[int] = set()
    for section in doc.sections:
        for name in (
            "header",
            "footer",
            "first_page_header",
            "first_page_footer",
            "even_page_header",
            "even_page_footer",
        ):
            try:
                part = getattr(section, name)
                if part.is_linked_to_previous:
                    continue
                element = part._element  # noqa: SLF001 - python-docx 没有公开访问器
            except Exception:  # noqa: BLE001 - 模板千奇百怪，取不到就当没有
                continue
            if id(element) in seen:
                continue
            seen.add(id(element))
            yield element


def iter_run_elements(doc: Any) -> Iterator[Any]:
    """文档里全部 `w:r`（正文 → 表格 → 页眉页脚，按 XML 顺序）。"""
    for run_el in doc.element.body.iter(qn("w:r")):
        yield run_el
    for root in _header_footer_roots(doc):
        for run_el in root.iter(qn("w:r")):
            yield run_el


def _iter_paragraph_mark_pairs(doc: Any) -> Iterator[tuple[Any, Any]]:
    """`(段落元素, w:pPr/w:rPr)` 对 —— 判区域要用到段落本身。"""
    for root in _document_roots(doc):
        for p_el in root.iter(qn("w:p")):
            ppr = p_el.find(qn("w:pPr"))
            if ppr is None:
                continue
            rpr = ppr.find(qn("w:rPr"))
            if rpr is not None:
                yield p_el, rpr


def iter_paragraph_mark_rpr(doc: Any) -> Iterator[Any]:
    """段落标记的 `w:pPr/w:rPr`（不属于任何 `w:r`）。

    为什么要单独扫：Word/LibreOffice 用它决定**空行高度与段落缺省字体**，
    而且它不在 `w:r` 里 —— 只遍历 run 会漏。实测表 42 / 43 / 75 的模板里就残留着
    `w:pPr/w:rPr/w:rFonts w:eastAsia="楷体"`（源文档里写「请用楷体书写」时留下的）。
    """
    for _p_el, rpr in _iter_paragraph_mark_pairs(doc):
        yield rpr


def _document_roots(doc: Any) -> Iterator[Any]:
    yield doc.element.body
    for root in _header_footer_roots(doc):
        yield root


# --------------------------------------------------------------------------- #
# 对外：统一（分区） / 审计 / 字节级扫描
# --------------------------------------------------------------------------- #
def normalize_document_fonts(doc: Any) -> int:
    """按区域统一字体；标题段**原样保留**。

    返回被写入四件套的 `w:rPr` 个数，便于测试与日志断言。

    - 正文 → SimSun；表号段 / 表头行 → 宋体 + Times New Roman；
    - 标题段（`TamsSourceTitle`）跳过 —— 它的字体在模板构建期已按 run 写死。
    """
    count = 0
    for run_el in iter_run_elements(doc):
        region = region_of(run_el)
        if region == REGION_TITLE:
            continue
        _stamp(_ensure_rfonts(_ensure_rpr(run_el)), _POLICIES[region])
        count += 1
    for p_el, mark_rpr in _iter_paragraph_mark_pairs(doc):
        region = region_of(mark_rpr)
        if region == REGION_TITLE:
            continue
        _stamp(_ensure_rfonts(mark_rpr), _POLICIES[region])
        count += 1
    count += _normalize_styles(doc)
    return count


def apply_run_font(run: Any) -> None:
    """给单个 python-docx `Run` 打宋体四件套（生成动态内容时随手用）。"""
    rpr = run._element.get_or_add_rPr()  # noqa: SLF001 - Run 没有公开的 rPr 访问器
    _stamp_body(_ensure_rfonts(rpr))


def apply_title_font(run: Any, *, east_asia: str = TITLE_FONT_EAST_ASIA) -> None:
    """给标题 run 写「原表字体 + Times New Roman」（保留表 8 那种黑体 run 要靠它）。"""
    rpr = run._element.get_or_add_rPr()  # noqa: SLF001
    _stamp(
        _ensure_rfonts(rpr),
        (TITLE_FONT_ASCII, east_asia, TITLE_FONT_ASCII),
    )


def mark_header_row(row: Any) -> None:
    """把一行标成 `w:tblHeader`（跨页重复 + 字体分区的稳定标记）。

    参数是 python-docx 的 `_Row`（`table.rows[i]`）或其 `w:tr` 元素。
    """
    tr = getattr(row, "_tr", row)
    tr_pr = tr.find(qn("w:trPr"))
    if tr_pr is None:
        tr_pr = OxmlElement("w:trPr")
        # trPr 必须是 `w:tr` 的第一个子元素（否则 Word 认不出）
        tr.insert(0, tr_pr)
    if tr_pr.find(qn("w:tblHeader")) is None:
        node = OxmlElement("w:tblHeader")
        node.set(qn("w:val"), "true")
        tr_pr.append(node)


def _ensure_marker_style(doc: Any, name: str, policy: tuple[str, str, str]) -> Any:
    styles = doc.styles
    try:
        return styles[name]
    except KeyError:
        pass
    style = styles.add_style(name, WD_STYLE_TYPE.PARAGRAPH)
    try:
        style.base_style = styles["Normal"]
    except KeyError:  # pragma: no cover - 默认模板必有 Normal
        pass
    # python-docx 的 font.name 只写 ascii/hAnsi，中文走 eastAsia → 直接写 XML
    _stamp(_ensure_rfonts(style.element.get_or_add_rPr()), policy)
    return style


def ensure_source_styles(doc: Any) -> None:
    """确保文档里有 `TamsSourceTitle` / `TamsSourceLabel` 两条标记样式。"""
    _ensure_marker_style(doc, TITLE_STYLE_NAME, (TITLE_FONT_ASCII, TITLE_FONT_EAST_ASIA, TITLE_FONT_ASCII))
    _ensure_marker_style(doc, LABEL_STYLE_NAME, _POLICIES[REGION_LABEL])


def _normalize_styles(doc: Any) -> int:
    """样式层：`docDefaults` 与每个 `w:style`（含表格样式的条件格式）的 `w:rPr`。

    跳过两条标记样式 —— 它们存在的意义就是声明源表的标题 / 表号字体。
    """
    try:
        styles_el = doc.styles.element
    except Exception:  # noqa: BLE001 - 极少数手搓 Document 没有 styles part
        return 0
    count = 0
    # docDefaults 可能压根没有 rPr → 先补齐三级结构，避免「新 run 无字体」
    defaults = styles_el.find(qn("w:docDefaults"))
    if defaults is None:
        defaults = OxmlElement("w:docDefaults")
        styles_el.insert(0, defaults)
    rpr_default = defaults.find(qn("w:rPrDefault"))
    if rpr_default is None:
        rpr_default = OxmlElement("w:rPrDefault")
        defaults.insert(0, rpr_default)
    rpr = rpr_default.find(qn("w:rPr"))
    if rpr is None:
        rpr = OxmlElement("w:rPr")
        rpr_default.append(rpr)
    _stamp_body(_ensure_rfonts(rpr))
    count += 1
    for style_el in styles_el.findall(qn("w:style")):
        if style_el.get(qn("w:styleId")) in (TITLE_STYLE_NAME, LABEL_STYLE_NAME):
            continue
        for style_rpr in style_el.iter(qn("w:rPr")):
            if style_rpr is rpr:
                continue
            _stamp_body(_ensure_rfonts(style_rpr))
            count += 1
    return count


def audit_document_fonts(doc: Any) -> list[str]:
    """逐 run（含段落标记）**按区域**校验四件套；返回问题清单（空 = 合格）。

    缺 `w:rFonts` 也算问题 —— 那会回落到样式/主题字体，正是 Phase 174 要根除的不确定性。
    标题段不在此列：它的合格标准是「原表字体」，见 `audit_title_fonts`。
    """
    problems: list[str] = []
    for index, run_el in enumerate(iter_run_elements(doc)):
        region = region_of(run_el)
        if region == REGION_TITLE:
            continue
        rpr = run_el.find(qn("w:rPr"))
        rfonts = rpr.find(qn("w:rFonts")) if rpr is not None else None
        text_value = "".join(node.text or "" for node in run_el.iter(qn("w:t")))
        label = f"{region}#run{index}({text_value[:12]!r})"
        problems.extend(_problems_of(label, rfonts, _POLICIES[region]))
    for index, (_p_el, mark_rpr) in enumerate(_iter_paragraph_mark_pairs(doc)):
        region = region_of(mark_rpr)
        if region == REGION_TITLE:
            continue
        label = f"{region}#pMark{index}"
        problems.extend(_problems_of(label, mark_rpr.find(qn("w:rFonts")), _POLICIES[region]))
    return problems


def audit_title_fonts(doc: Any) -> list[str]:
    """标题段校验：每个 run 必须显式写了**原表字体**，不能被压成宋体。"""
    problems: list[str] = []
    for index, run_el in enumerate(iter_run_elements(doc)):
        if region_of(run_el) != REGION_TITLE:
            continue
        rpr = run_el.find(qn("w:rPr"))
        rfonts = rpr.find(qn("w:rFonts")) if rpr is not None else None
        text_value = "".join(node.text or "" for node in run_el.iter(qn("w:t")))
        label = f"title#{index}({text_value[:12]!r})"
        if rfonts is None:
            problems.append(f"{label}: 缺 w:rFonts")
            continue
        east_asia = rfonts.get(qn("w:eastAsia")) or ""
        if not east_asia:
            problems.append(f"{label}: 标题未写东亚字体（会继承宋体）")
        elif not any(token in east_asia for token in TITLE_ALLOWED_EAST_ASIA):
            problems.append(f"{label}: 标题字体 {east_asia!r} 不是原表字体")
        for attr in _THEME_ATTRS:
            if rfonts.get(qn(attr)) is not None:
                problems.append(f"{label}: 残留 {attr}（会盖过显式字体）")
    return problems


def _problems_of(label: str, rfonts: Any, policy: tuple[str, str, str]) -> list[str]:
    """单个 `w:rFonts` 的四件套校验（`None` = 根本没写）。"""
    if rfonts is None:
        return [f"{label}: 缺 w:rFonts"]
    problems: list[str] = []
    for attr, expected in (
        ("w:ascii", policy[0]),
        ("w:hAnsi", policy[0]),
        ("w:eastAsia", policy[1]),
        ("w:cs", policy[2]),
    ):
        actual = rfonts.get(qn(attr))
        if actual != expected:
            problems.append(f"{label}: {attr}={actual!r} 期望 {expected!r}")
    for attr in _THEME_ATTRS:
        if rfonts.get(qn(attr)) is not None:
            problems.append(f"{label}: 残留 {attr}（会盖过显式字体）")
    return problems


def _banned_tokens_for(region: str) -> tuple[str, ...]:
    """该区域「不该出现」的字体名：标题放行楷体/黑体，表号与表头放行 Times New Roman。"""
    if region == REGION_TITLE:
        return tuple(
            token
            for token in FOREIGN_FONT_TOKENS
            if token not in ("楷体", "KaiTi", "黑体", "SimHei", "Times New Roman")
        )
    if region in (REGION_LABEL, REGION_HEADER):
        return tuple(token for token in FOREIGN_FONT_TOKENS if token != "Times New Roman")
    return FOREIGN_FONT_TOKENS


def foreign_fonts_in_docx(data: bytes) -> list[str]:
    """在 docx 字节里搜「run 上真的引用了不该出现的字体」的地方（去重后返回）。

    只扫**真正承载 run 属性**的 part：`document.xml` / `styles.xml` / `header*.xml` /
    `footer*.xml` / `footnotes.xml` / `endnotes.xml`；且只看 `w:rFonts` 的**属性值**
    与残留的 `*Theme` 引用。

    三个刻意的排除：

    - **不扫** `fontTable.xml` / `theme/theme1.xml` / `settings.xml`：前两者是「声明清单 +
      主题定义」，python-docx 默认模板天然带 Calibri / Cambria / Times New Roman，
      run 不引用就完全不影响渲染（实测默认模板会因此假报 4 条）。
    - **不扫正文字符**：表 42 / 43 / 75 的说明里就写着「楷体」两个字（让人换字体书写），
      那是**内容**不是字体，按字符串匹配会误判（实测 3 张表中招）。
    - **分区判定**（Phase 185）：标题段的楷体、表号段 / 表头行的 Times New Roman 都是
      **要保留**的，按「祖先链 → 区域」放行，不再一刀切。
    """
    hits: list[str] = []

    def _record(found: str) -> None:
        if found not in hits:
            hits.append(found)

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for name in archive.namelist():
            if not _is_font_bearing_part(name):
                continue
            root = parse_xml(archive.read(name))
            for node in root.iter(qn("w:rFonts")):
                banned = _banned_tokens_for(region_of(node))
                for key, value in node.attrib.items():
                    local = _local_name(key)
                    if local.endswith("Theme"):
                        _record(f"主题字体({local})")
                        continue
                    for token in banned:
                        if token in (value or ""):
                            _record(token)
    return hits


def _local_name(qualified: str) -> str:
    """`{ns}rFonts` → `rFonts`（不引 lxml，免得 mypy 要 lxml 的 type stubs）。"""
    return qualified.rsplit("}", 1)[-1]


_FONT_BEARING_EXACT = frozenset(
    {
        "word/document.xml",
        "word/styles.xml",
        "word/footnotes.xml",
        "word/endnotes.xml",
    }
)


def _is_font_bearing_part(name: str) -> bool:
    if name in _FONT_BEARING_EXACT:
        return True
    if not name.endswith(".xml"):
        return False
    tail = name.rsplit("/", 1)[-1]
    return tail.startswith(("header", "footer"))


def assert_plain_docx_fonts(data: bytes) -> None:
    """开发期/脚本用的硬断言：残留不该出现的字体就抛 `ValueError`（生产走日志，不炸请求）。"""
    hits = foreign_fonts_in_docx(data)
    if hits:
        raise ValueError(f"DOCX 仍含不该出现的字体：{', '.join(hits)}")


__all__ = [
    "FONT_ASCII",
    "FONT_CS",
    "FONT_EAST_ASIA",
    "FOREIGN_FONT_TOKENS",
    "LABEL_STYLE_NAME",
    "REGION_BODY",
    "REGION_HEADER",
    "REGION_LABEL",
    "REGION_TITLE",
    "SOURCE_FONT_ASCII",
    "SOURCE_FONT_CS",
    "SOURCE_FONT_EAST_ASIA",
    "TITLE_ALLOWED_EAST_ASIA",
    "TITLE_FONT_ASCII",
    "TITLE_FONT_EAST_ASIA",
    "TITLE_STYLE_NAME",
    "apply_run_font",
    "apply_title_font",
    "assert_plain_docx_fonts",
    "audit_document_fonts",
    "audit_title_fonts",
    "ensure_source_styles",
    "foreign_fonts_in_docx",
    "is_label_paragraph",
    "is_title_paragraph",
    "iter_paragraph_mark_rpr",
    "iter_run_elements",
    "mark_header_row",
    "normalize_document_fonts",
    "region_of",
]
