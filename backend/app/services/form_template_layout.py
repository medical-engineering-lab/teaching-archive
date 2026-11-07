"""Phase 176/177：模板的**页面设置、表格宽度、强制分页、内容行行高**。

纯函数，供 v1 / v2 两个构建器与审计脚本共用 —— **只允许有一份实现**。

## 为什么需要这个模块

模板构建器过去是 `Document()` → 追加源表的 `deepcopy`。问题都不报错，
只在用户打印出来时才看得见：

1. **页面尺寸丢了** —— `Document()` 默认 Letter 8.5×11 + 1in 边距，源 docx 是 A4；
2. **写死的行高超过可用高度** —— 源表 41 行写死 `w:trHeight`（0.29–9.12in）。
   单行 9.0–9.12in 落在 9.0in 的可用高度里必然溢出 → 标题孤零零占一页；
3. **多张物理表格叠加** —— 表 38 曾是 2 张表合计 17.93in、表 77 曾是 3 张合计 11.24in，
   单行判据完全抓不到（每行都不超高），但合起来必然把后面的表推到第二页；
   **Phase 188 更正**：那两组「叠加」其实是**表号写坏导致的误归属** —— 17.93in 的第二张是
   表 40、11.24in 的第三张是表 78。修正后 38/40/78 各自都只是「单行 9.0–9.11in 超高」，
   77 只剩 2.12in。逐表总预算的判据**保留**（表 19/77 仍各有多张物理表，源文件再变也兜得住）；
4. **表格宽度越界** —— `w:tblInd`（左缩进）不计入可用宽度时，表格右边界会出纸。

## Phase 177 的关键改动

行高从「**单行 > 安全高度**」改成「**逐表总预算**」（`clamp_content_row_heights`）：

```text
budget  = 可用高度 − 预留 − Σ(非内容行的写死行高)
per_row = max(budget / 内容行数, MIN_CONTENT_ROW_INCHES)
新行高  = min(源行高, per_row)，hRule 显式写 atLeast
```

内容行**必须来自 `TABLE_LAYOUTS` 的实测清单**，不允许靠「这行高得像内容行」去猜 ——
表 23/24/26/28 的固定信息行只有 0.3in、内容行 7.4–8.7in，单看高度猜得中；
但表 77 的三张表全是固定行 + 一行计划区，猜法会压错行。

## 刻意不做的

- **不改源 docx**（只读）；
- **不迁移历史 PDF**、不覆盖旧模板对象（模板修改 = 新版本，Phase 17 铁律）；
- **不动 `w:cantSplit`** —— 跨页行内断行是 Word 的既有行为，与本问题无关；
- **不改横竖方向** —— 实测 24 张高风险表全在纵向 A4 节，改向会彻底改版式。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from docx.enum.section import WD_ORIENT
from docx.oxml.ns import qn
from docx.shared import Inches

#: 页面上**留给标题 / 落款 / 余量**的高度（英寸）。
#:
#: 0.75 = 标题一行（约 0.35in）+ 落款一行（约 0.25in）+ 段落间距。
#:
#: **这个值是实测反推出来的，不是拍的**：源表 41 行写死行高集中在 9.0–9.12in，
#: 而 A4 纵向可用高度是 9.883in —— `9.883 − 0.75 = 9.133`，正好把 9.0–9.12in 全兜住。
#: 也就是说源文件本来就按「标题占 0.75in」设计，只是被 Letter 的 9.0in 卡掉了。
#: 早期取 1.2in 会让 44/77 张表被判「超预算」，属于把设计意图误当溢出。
DEFAULT_RESERVE_INCHES = 0.75

#: 内容行的**下限**。低于这个高度就没有书写意义了，宁可让它自然跨页。
MIN_CONTENT_ROW_INCHES = 1.2

#: Phase 185：标题改成「表号行 + 标题行」两段后，页眉之上固定占位要相应加大。
#:
#: 0.75（Phase 177 实测：标题一行 + 落款一行 + 段落间距）
#: + 0.30（多出来的 12pt 表号行 + 行距）
#: + 0.25（LibreOffice 实测的换页安全余量）
#: = 1.30。1.05/1.20 会让表 1/23/77 的落款或表尾单独落到第二页；
#: 1.25 已能单页，但贴边风险高，故取 1.30。
SOURCE_STYLE_RESERVE_INCHES = 1.30

#: A4 纵向的兜底尺寸（源 section 读不出时用）。
A4_WIDTH_INCHES = 8.27
A4_HEIGHT_INCHES = 11.69

_TWIPS_PER_INCH = 1440.0


@dataclass(frozen=True)
class TableLayout:
    """一张表的手工版面清单（**实测得出，不推断**）。

    - `section_index=None`：自动取该表第一张物理表格所属节；
    - `content_rows`：`{模板内表格下标: (行号, ...)}` —— 只压这些行；
    - `landscape=None`：跟源节走（本轮恒为 None，见模块 docstring 末条）。
    """

    section_index: int | None = None
    content_rows: dict[int, tuple[int, ...]] = field(default_factory=dict)
    landscape: bool | None = None


#: 25 张高风险表的逐表清单。行号来自 2026-10-22 源 docx 实测（docs/phase177 §2.2）。
#:
#: Phase 188 按物理表归属修正后（表 38/40/78 各自独立，77 只剩两张小表）：
#:
#: - `38` 从「2 张表各一行」改成「1 张表一行」—— 原来第 2 张是 **表 40** 的物理表；
#: - 新增 `40`（同行专家评价制度）与 `78`（教学改革规划）：都是 1×1 书写框、单行 9.0–9.11in，
#:   与 `42`/`43`/`55` 同版式；
#: - 删除 `77`：它现在只有 #70、#71 两张小表，合计 **2.12in**，没有任何需要收的行。
TABLE_LAYOUTS: dict[str, TableLayout] = {
    # —— 单一大内容框（1 张表、1 行） ——
    "1": TableLayout(content_rows={0: (0,)}),
    "13": TableLayout(content_rows={0: (0,)}),
    "16": TableLayout(content_rows={0: (0,)}),
    "22": TableLayout(content_rows={0: (0,)}),
    "25": TableLayout(content_rows={0: (0,)}),
    "27": TableLayout(content_rows={0: (0,)}),
    "29": TableLayout(content_rows={0: (0,)}),
    "30": TableLayout(content_rows={0: (0,)}),
    "31": TableLayout(content_rows={0: (0,)}),
    "33": TableLayout(content_rows={0: (0,)}),
    "36": TableLayout(content_rows={0: (0,)}),
    "40": TableLayout(content_rows={0: (0,)}),
    "42": TableLayout(content_rows={0: (0,)}),
    "43": TableLayout(content_rows={0: (0,)}),
    "44": TableLayout(content_rows={0: (0,)}),
    "46": TableLayout(content_rows={0: (0,)}),
    "51": TableLayout(content_rows={0: (0,)}),
    "55": TableLayout(content_rows={0: (0,)}),
    "78": TableLayout(content_rows={0: (0,)}),
    "84": TableLayout(content_rows={0: (0,)}),
    # —— 单张 1×1 书写框（表 38 现在只剩 #41 这一张） ——
    "38": TableLayout(content_rows={0: (0,)}),
    # —— 固定信息 + 记录区（末行才是内容行） ——
    "23": TableLayout(content_rows={0: (4,)}),
    "24": TableLayout(content_rows={0: (4,)}),
    "26": TableLayout(content_rows={0: (1,)}),
    "28": TableLayout(content_rows={0: (2,)}),
}


@dataclass(frozen=True)
class HeightPlan:
    """`clamp_content_row_heights` 的结果。"""

    content_rows: int
    clamped_rows: int
    fixed_in: float
    budget_in: float
    per_row_in: float
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class WidthPlan:
    """`normalize_table_widths` 的结果。"""

    shrunk_tables: int
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class LayoutReport:
    """一次布局整理的结果（审计脚本与构建器都读它）。"""

    section_index: int
    page_width_in: float
    page_height_in: float
    available_in: float
    safe_row_in: float
    clamped_rows: int
    tables: int
    #: 该表的物理表格是否跨了**多个源 section**（跨了就只能按第一张表那节排版，
    #: 审计脚本据此报警 —— 不静默按一种页尺寸装作没事）。
    mixed_sections: bool = False
    notes: list[str] = field(default_factory=list)
    # —— Phase 177 ——
    content_rows: int = 0
    per_row_in: float = 0.0
    shrunk_tables: int = 0
    breaks_removed: int = 0
    width_notes: list[str] = field(default_factory=list)


def layout_of(form_no: str | None) -> TableLayout | None:
    """按表号取手工清单（没有就是 `None` → 调用方走兜底口径）。"""
    if not form_no:
        return None
    return TABLE_LAYOUTS.get(form_no)


# --------------------------------------------------------------------------- #
# 页面设置
# --------------------------------------------------------------------------- #
def _sections(doc: Any) -> list[Any]:
    return list(getattr(doc, "sections", None) or [])


def _has_section_break(paragraph_element: Any) -> bool:
    """段落属性里带 `w:sectPr` = 这是一个**分节符**。"""
    ppr = paragraph_element.find(qn("w:pPr"))
    if ppr is None:
        return False
    return ppr.find(qn("w:sectPr")) is not None


def table_section_indexes(doc: Any) -> list[int]:
    """body 顺序扫描：每个 **body 级表格**属于第几节（0 起）。

    分节符挂在**段落的 `w:pPr/w:sectPr`** 上，表示「这一节到本段结束」；
    故扫到它就 `+1`。表格本身不带分节信息，只能靠扫描顺序归属。
    """
    indexes: list[int] = []
    section = 0
    for child in doc.element.body:
        if child.tag == qn("w:p"):
            if _has_section_break(child):
                section += 1
        elif child.tag == qn("w:tbl"):
            indexes.append(section)
    return indexes


def append_before_section_properties(doc: Any, element: Any) -> None:
    """把 body 元素插到最终 `w:sectPr` **之前**。

    `python-docx` 新建文档时 body 末尾已有 `w:sectPr`；直接 `body.append(table)`
    会把节属性留在表格前面，既不符合 OOXML 结构，也会让 LibreOffice 在部分
    repeating 表后面多造一页空白。v1 / v2 两个构建器必须共用这一处修正。
    """
    body = doc.element.body
    section_properties = body.sectPr
    if section_properties is None:
        body.append(element)
    else:
        section_properties.addprevious(element)


def apply_section_setup(target: Any, source: Any, section_index: int = 0) -> Any:
    """把**源**第 `section_index` 节的页面设置复制到**目标**文档（目标只有一个 section）。

    复制项：纸张宽高、方向、四个页边距、页眉/页脚距离、装订线。
    顺序上**先设方向再设宽高** —— python-docx 的 `orientation` setter 会在横竖切换时
    交换宽高，所以必须让显式的宽高赋值排在它后面，否则横版模板会被换回竖版尺寸。
    """
    src_sections = _sections(source)
    dst_sections = _sections(target)
    if not src_sections or not dst_sections:
        return None
    src = src_sections[min(max(section_index, 0), len(src_sections) - 1)]
    dst = dst_sections[0]

    if src.orientation is not None:
        dst.orientation = src.orientation
    for attribute in (
        "page_width",
        "page_height",
        "top_margin",
        "bottom_margin",
        "left_margin",
        "right_margin",
        "header_distance",
        "footer_distance",
        "gutter",
    ):
        value = getattr(src, attribute, None)
        if value is not None:
            setattr(dst, attribute, value)
    return dst


def force_a4_page(section: Any, *, landscape: bool = False) -> Any:
    """把**新合成文档**的 section 明确设为 A4；模板文档不要调用本函数。"""
    section.orientation = WD_ORIENT.LANDSCAPE if landscape else WD_ORIENT.PORTRAIT
    width = A4_HEIGHT_INCHES if landscape else A4_WIDTH_INCHES
    height = A4_WIDTH_INCHES if landscape else A4_HEIGHT_INCHES
    section.page_width = Inches(width)
    section.page_height = Inches(height)
    return section


def apply_a4_defaults(section: Any) -> list[str]:
    """源 section 读不出某一项时**兜底成 A4 纵向 + 1in 边距**，返回被补的项名。

    只补 `None`，绝不覆盖已有值 —— 这是「安全网」，不是「统一改版式」。
    顺序同样是**先方向再宽高**（理由见 `apply_section_setup`）。
    """
    patched: list[str] = []
    if getattr(section, "orientation", None) is None:
        section.orientation = WD_ORIENT.PORTRAIT
        patched.append("orientation")
    for attribute, fallback in (
        ("page_width", A4_WIDTH_INCHES),
        ("page_height", A4_HEIGHT_INCHES),
    ):
        if getattr(section, attribute, None) is None:
            setattr(section, attribute, Inches(fallback))
            patched.append(attribute)
    for attribute in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
        if getattr(section, attribute, None) is None:
            setattr(section, attribute, Inches(1))
            patched.append(attribute)
    return patched


def available_height(section: Any) -> float:
    """页面**可用高度**（英寸）= 纸高 − 上边距 − 下边距。

    读不出纸高时按 A4 纵向兜底，并要求边距兜底为 1in —— 宁可算得保守，
    也不要因为 `None` 抛异常（模板生成是批处理，一炸就整批写不进去）。
    """
    page_height = getattr(section, "page_height", None)
    height_in = page_height.inches if page_height is not None else A4_HEIGHT_INCHES
    top = getattr(section, "top_margin", None)
    bottom = getattr(section, "bottom_margin", None)
    top_in = top.inches if top is not None else 1.0
    bottom_in = bottom.inches if bottom is not None else 1.0
    return height_in - top_in - bottom_in


# --------------------------------------------------------------------------- #
# 表格宽度
# --------------------------------------------------------------------------- #
def _tbl_indent_in(table: Any) -> float:
    """`w:tblInd` 的**正**缩进（英寸）。负缩进（悬挂）不占右侧空间，按 0 算。"""
    tbl_pr = getattr(table._tbl, "tblPr", None)  # noqa: SLF001
    if tbl_pr is None:
        return 0.0
    node = tbl_pr.find(qn("w:tblInd"))
    if node is None:
        return 0.0
    if node.get(qn("w:type")) not in (None, "dxa"):
        return 0.0
    raw = node.get(qn("w:w"))
    if not raw:
        return 0.0
    try:
        return max(0.0, int(raw) / _TWIPS_PER_INCH)
    except ValueError:
        return 0.0


def available_width(section: Any, table: Any | None = None) -> float:
    """表格可用的**水平空间**（英寸）= 纸宽 − 左右边距 − `tblInd` 正缩进。

    `tblInd` 常被忽略：源表 1 的缩进是 104twips（0.072in），
    不计入预算时表格右边界就会出纸（实测越界 0.062in）。
    """
    page_width = getattr(section, "page_width", None)
    width_in = page_width.inches if page_width is not None else A4_WIDTH_INCHES
    left = getattr(section, "left_margin", None)
    right = getattr(section, "right_margin", None)
    left_in = left.inches if left is not None else 1.0
    right_in = right.inches if right is not None else 1.0
    indent = _tbl_indent_in(table) if table is not None else 0.0
    return width_in - left_in - right_in - indent


def grid_width(table: Any) -> float:
    """`w:tblGrid/w:gridCol` 的宽度之和（英寸）；取不到再退回 `w:tblW`。"""
    tbl = table._tbl  # noqa: SLF001
    grid = tbl.find(qn("w:tblGrid"))
    total = 0
    if grid is not None:
        for col in grid.findall(qn("w:gridCol")):
            raw = col.get(qn("w:w"))
            if raw:
                try:
                    total += int(raw)
                except ValueError:
                    continue
    if total:
        return total / _TWIPS_PER_INCH
    tbl_pr = getattr(tbl, "tblPr", None)
    if tbl_pr is not None:
        node = tbl_pr.find(qn("w:tblW"))
        if node is not None and node.get(qn("w:type")) in (None, "dxa"):
            raw = node.get(qn("w:w"))
            if raw:
                try:
                    return int(raw) / _TWIPS_PER_INCH
                except ValueError:
                    return 0.0
    return 0.0


def normalize_table_widths(tables: list[Any], *, section: Any) -> WidthPlan:
    """表格比页面宽时**按同一比例**缩 `gridCol` 与每个 `tcW`。

    只缩不放：窄表保持原样（把它拉宽就是改版式）。比例缩放而不是「砍最后一列」，
    因为源表的列宽是设计过的，等比缩只是整体小一点，不会把某一列挤没。
    """
    shrunk = 0
    notes: list[str] = []
    for index, table in enumerate(tables):
        grid = table._tbl.find(qn("w:tblGrid"))  # noqa: SLF001
        if grid is None:
            continue
        columns = grid.findall(qn("w:gridCol"))
        widths: list[int] = []
        for col in columns:
            raw = col.get(qn("w:w"))
            try:
                widths.append(int(raw) if raw else 0)
            except ValueError:
                widths.append(0)
        if not widths or not any(widths):
            continue
        total_twips = sum(widths)
        limit_in = available_width(section, table)
        total_in = total_twips / _TWIPS_PER_INCH
        if total_in <= limit_in + 1 / _TWIPS_PER_INCH:
            continue

        scale = limit_in / total_in
        scaled = [max(1, int(value * scale)) for value in widths]
        # 舍入误差补到最后一列，保证总和不超过上限
        overflow = sum(scaled) - int(limit_in * _TWIPS_PER_INCH)
        if overflow > 0:
            scaled[-1] = max(1, scaled[-1] - overflow)
        for col, value in zip(columns, scaled, strict=True):
            col.set(qn("w:w"), str(value))

        # 同步 tcW：单元格宽度与 grid 不一致时 Word 会按 tcW 重排，缩放就白做了
        for row in table._tbl.findall(qn("w:tr")):  # noqa: SLF001
            for cell in row.findall(qn("w:tc")):
                tc_pr = cell.find(qn("w:tcPr"))
                if tc_pr is None:
                    continue
                width_node = tc_pr.find(qn("w:tcW"))
                if width_node is None or width_node.get(qn("w:type")) not in (None, "dxa"):
                    continue
                raw = width_node.get(qn("w:w"))
                if not raw:
                    continue
                try:
                    width_node.set(qn("w:w"), str(max(1, int(int(raw) * scale))))
                except ValueError:
                    continue

        # tblW 若是 dxa 也要跟着缩（auto/0 时宽度由 gridCol 决定，不用动）
        tbl_pr = getattr(table._tbl, "tblPr", None)  # noqa: SLF001
        if tbl_pr is not None:
            tbl_w = tbl_pr.find(qn("w:tblW"))
            if tbl_w is not None and tbl_w.get(qn("w:type")) == "dxa":
                raw = tbl_w.get(qn("w:w"))
                if raw:
                    try:
                        tbl_w.set(qn("w:w"), str(max(1, int(int(raw) * scale))))
                    except ValueError:
                        pass

        shrunk += 1
        new_in = sum(scaled) / _TWIPS_PER_INCH
        notes.append(f"表格{index} 宽 {total_in:.3f}in → {new_in:.3f}in（上限 {limit_in:.3f}in）")
    return WidthPlan(shrunk_tables=shrunk, notes=notes)


# --------------------------------------------------------------------------- #
# 强制分页
# --------------------------------------------------------------------------- #
def remove_forced_page_breaks(doc: Any) -> int:
    """清除文档里所有 `w:pageBreakBefore`（正文段落 + 表格单元格段落），返回清除数。

    标题被强制分页是最直接的「标题孤页」成因。源表实测 0 处，
    这个函数是**防御性**的：源文件更新后若引入分页属性，构建期就抹掉，不留给运行时。
    """
    removed = 0
    body = getattr(getattr(doc, "element", None), "body", None)
    if body is None:
        return 0
    for ppr in list(body.iter(qn("w:pPr"))):
        node = ppr.find(qn("w:pageBreakBefore"))
        if node is not None:
            ppr.remove(node)
            removed += 1
    return removed


# --------------------------------------------------------------------------- #
# 行高
# --------------------------------------------------------------------------- #
def _fixed_row_heights(table: Any) -> list[tuple[Any, float]]:
    """表格里所有**写死行高**的 `(w:trHeight 元素, 英寸)`（只读，供 clamp 与审计共用）。"""
    out: list[tuple[Any, float]] = []
    for row in getattr(table, "rows", None) or []:
        tr_pr = row._tr.trPr  # noqa: SLF001 - python-docx 未暴露 trPr
        if tr_pr is None:
            continue
        height = tr_pr.find(qn("w:trHeight"))
        if height is None:
            continue
        raw = height.get(qn("w:val"))
        if not raw:
            continue
        try:
            out.append((height, int(raw) / _TWIPS_PER_INCH))
        except ValueError:
            continue
    return out


def _row_height_node(row: Any) -> Any | None:
    tr_pr = row._tr.trPr  # noqa: SLF001
    if tr_pr is None:
        return None
    return tr_pr.find(qn("w:trHeight"))


def row_height_of(row: Any) -> float | None:
    """单行的**写死**行高（英寸）；没有 `w:trHeight` 或读不出时返回 `None`。"""
    node = _row_height_node(row)
    if node is None:
        return None
    raw = node.get(qn("w:val"))
    if not raw:
        return None
    try:
        return int(raw) / _TWIPS_PER_INCH
    except ValueError:
        return None


def row_height_rule_of(row: Any) -> str | None:
    """单行行高的 `w:hRule`（`atLeast` / `exact` / `None`）。"""
    node = _row_height_node(row)
    return None if node is None else node.get(qn("w:hRule"))


def _row_height_in(row: Any) -> float | None:
    node = _row_height_node(row)
    if node is None:
        return None
    raw = node.get(qn("w:val"))
    if not raw:
        return None
    try:
        return int(raw) / _TWIPS_PER_INCH
    except ValueError:
        return None


def clamp_table_row_heights(
    table: Any, *, section: Any, reserve_in: float = DEFAULT_RESERVE_INCHES
) -> int:
    """**单表兜底口径**：把超过安全高度的固定行高压到安全值，`w:hRule` 改 `atLeast`。

    仅用于**没有手工清单**的表（24 张高风险表之外的 53 张）。
    它看不出「多张表叠加超页」，那是 `clamp_content_row_heights` 的职责。
    """
    safe_in = max(available_height(section) - reserve_in, MIN_CONTENT_ROW_INCHES)
    safe_twips = str(int(safe_in * _TWIPS_PER_INCH))
    clamped = 0
    for height, height_in in _fixed_row_heights(table):
        if height_in <= safe_in:
            continue
        height.set(qn("w:val"), safe_twips)
        height.set(qn("w:hRule"), "atLeast")
        clamped += 1
    return clamped


def oversized_fixed_rows(
    table: Any, *, section: Any, reserve_in: float = DEFAULT_RESERVE_INCHES
) -> list[float]:
    """仍**超过安全高度**的固定行高（英寸）—— `clamp` 之后应当为空，供审计断言。"""
    safe_in = max(available_height(section) - reserve_in, MIN_CONTENT_ROW_INCHES)
    return [height_in for _, height_in in _fixed_row_heights(table) if height_in > safe_in]


def row_height_total(table: Any) -> float:
    """表格所有写死行高之和（英寸）。漏了 `trHeight` 的行按 0 算 —— 调用方要留意。"""
    return sum(height_in for _, height_in in _fixed_row_heights(table))


def table_height_total(tables: list[Any]) -> float:
    """一组物理表格的写死行高总和（英寸）—— 表 38 / 77 的跨表预算依据。"""
    return sum(row_height_total(table) for table in tables)


def clamp_content_row_heights(
    tables: list[Any],
    *,
    section: Any,
    layout: TableLayout | None = None,
    reserve_in: float = DEFAULT_RESERVE_INCHES,
) -> HeightPlan:
    """按**逐表总预算**收紧内容行行高。

    三种情形：

    1. **有手工清单**（24 张高风险表）：只动 `layout.content_rows` 指定的行，
       其余行（表头 / 固定信息 / 落款）一个字节都不改；
    2. **无清单**：退回「单行 > 安全高度」兜底，行为与 Phase 176 一致；
    3. 内容行压到 `MIN_CONTENT_ROW_INCHES` 仍不够 → 按下限处理并在 `notes` 里记一条，
       让它自然跨页（**不静默**，审计脚本能看见）。
    """
    available = available_height(section)
    safe_total = max(available - reserve_in, MIN_CONTENT_ROW_INCHES)
    notes: list[str] = []

    targets: dict[int, set[int]] = {}
    if layout is not None and layout.content_rows:
        for table_index, declared_rows in layout.content_rows.items():
            if not 0 <= table_index < len(tables):
                notes.append(f"清单指向表格{table_index}，但模板只有 {len(tables)} 张表（已跳过）")
                continue
            valid = {
                row for row in declared_rows if 0 <= row < len(tables[table_index].rows)
            }
            if len(valid) != len(set(declared_rows)):
                notes.append(f"清单里表格{table_index} 有越界行号（已忽略）")
            if valid:
                targets[table_index] = valid
    else:
        safe_row = safe_total
        for index, table in enumerate(tables):
            hit = {
                row_index
                for row_index, row in enumerate(table.rows)
                if (_row_height_in(row) or 0.0) > safe_row
            }
            if hit:
                targets[index] = hit

    content_count = sum(len(rows) for rows in targets.values())
    if not content_count:
        return HeightPlan(0, 0, 0.0, safe_total, 0.0, notes)

    # 非内容行的写死高度要先扣掉，预算才是「留给内容行的」。
    # **只在有手工清单时扣**：兜底对象是没人工确认过的表（多为行式明细表），
    # 扣固定行会把「一行超高」压成一条缝，收益小于风险，故保持 Phase 176 的简单口径。
    manual = layout is not None and bool(layout.content_rows)
    fixed_in = 0.0
    if manual:
        for index, table in enumerate(tables):
            skip = targets.get(index, set())
            for row_index, row in enumerate(table.rows):
                if row_index in skip:
                    continue
                height_in = _row_height_in(row)
                if height_in is not None:
                    fixed_in += height_in

    budget = safe_total - fixed_in
    if budget < MIN_CONTENT_ROW_INCHES * content_count:
        notes.append(
            f"预算不足：{budget:.2f}in 分给 {content_count} 个内容行，"
            f"按下限 {MIN_CONTENT_ROW_INCHES}in 处理（内容将自然跨页）"
        )
    per_row = max(budget / content_count, MIN_CONTENT_ROW_INCHES)

    clamped = 0
    for index, content_row_ids in targets.items():
        table = tables[index]
        for row_index in sorted(content_row_ids):
            node = _row_height_node(table.rows[row_index])
            if node is None:
                # 没有写死行高 = 自动高度，内容多了自然长高，不需要动
                continue
            # 内容行一律放宽成 atLeast：exact 会把用户写的多行内容裁掉
            if node.get(qn("w:hRule")) != "atLeast":
                node.set(qn("w:hRule"), "atLeast")
            current = _row_height_in(table.rows[row_index])
            if current is None or current <= per_row:
                continue
            node.set(qn("w:val"), str(int(per_row * _TWIPS_PER_INCH)))
            clamped += 1

    return HeightPlan(
        content_rows=content_count,
        clamped_rows=clamped,
        fixed_in=fixed_in,
        budget_in=budget,
        per_row_in=per_row,
        notes=notes,
    )


# --------------------------------------------------------------------------- #
# 组合入口
# --------------------------------------------------------------------------- #
def prepare_template_layout(
    target: Any,
    source: Any,
    positions: list[int],
    *,
    form_no: str | None = None,
    reserve_in: float = DEFAULT_RESERVE_INCHES,
) -> LayoutReport:
    """套页面设置 → 限宽 → 清强制分页 → 按预算收紧内容行，返回可审计的报告。

    `target` 是**已追加完表格**的模板文档；`positions` 与模板内表格顺序一致。
    `form_no` 决定用哪份手工清单（不传 = 走兜底口径）。
    """
    indexes = table_section_indexes(source)
    first = positions[0] if positions else 0
    layout = layout_of(form_no)

    if layout is not None and layout.section_index is not None:
        section_index = layout.section_index
    else:
        section_index = indexes[first] if first < len(indexes) else 0

    section = apply_section_setup(target, source, section_index)
    if section is None:
        section = _sections(target)[0]
    patched = apply_a4_defaults(section)

    tables = list(getattr(target, "tables", None) or [])
    width_plan = normalize_table_widths(tables, section=section)
    breaks_removed = remove_forced_page_breaks(target)
    height_plan = clamp_content_row_heights(
        tables, section=section, layout=layout, reserve_in=reserve_in
    )

    source_sections = {indexes[pos] for pos in positions if pos < len(indexes)}
    notes = list(height_plan.notes)
    if patched:
        notes.append(f"源 section 缺以下属性，已按 A4 兜底：{', '.join(patched)}")
    if len(source_sections) > 1:
        notes.append(
            f"表内物理表格跨 {len(source_sections)} 个源 section"
            f"（{sorted(source_sections)}），按第 {section_index} 节排版"
        )

    return LayoutReport(
        section_index=section_index,
        page_width_in=(
            section.page_width.inches if section.page_width is not None else A4_WIDTH_INCHES
        ),
        page_height_in=(
            section.page_height.inches if section.page_height is not None else A4_HEIGHT_INCHES
        ),
        available_in=available_height(section),
        safe_row_in=max(available_height(section) - reserve_in, MIN_CONTENT_ROW_INCHES),
        clamped_rows=height_plan.clamped_rows,
        tables=len(tables),
        mixed_sections=len(source_sections) > 1,
        notes=notes,
        content_rows=height_plan.content_rows,
        per_row_in=height_plan.per_row_in,
        shrunk_tables=width_plan.shrunk_tables,
        breaks_removed=breaks_removed,
        width_notes=width_plan.notes,
    )
