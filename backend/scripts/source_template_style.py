"""Phase 185：从权威 85 表 docx 提取**源表样式清单**（表号行 / 标题段 / 表头行）。

为什么必须是「提取」而不是「手写 80 张表」：

- 标题字号并不统一 —— 实测 77 个 run 是楷体 18pt，但表 1 是 22pt、表 8 的「博 」是黑体 16pt、
  表 60 第二个 run 是 16pt、表 19 中间那个 run 根本没写字号（继承）；手写必然漏，而且没法审计；
- 标题文本里有大量**排版空格**（`发 展 史`、`学  术  骨  干`），手抄十有八九会归一掉；
- 表头行数不一（表 19 / 表 45 / 表 77 是两层表头）—— 靠猜必然错。

## 提取规则（实测反推，不是猜的）

### 表号段与标题段

源 docx 有两种排法，**都必须支持**：

```text
① 分两段（多数）                  ② 挤在同一段（表 12 / 18-2 / 18-3）
   p: 表2                            p: 表12          教 师 人 员 简 况
   p: 学院、教研室历届负责人           （表号 + 若干空格 + 标题，字体从标题那一段起变楷体）
```

做法：从表格**往前**找最近一个「以表号开头」的段落；若该段整段只有表号 → 标题 = 下一非空段；
否则 → 标题 = 该段里表号之后的部分（run 逐个切片，字体按各自的 rPr 保留）。

### 表号写坏的三种表（21-2 / 40 / 78）—— 见 `TITLE_ANOMALIES`

源文件里有三处表号**没有按 `表N` 的规矩写**，靠 `_label_regex` 自动识别必然失败，
旧版本就是因为这个把它们**并进了前一张表**（21-2→21-1、40→38、78→77）。实据（原文段落，逐条核对过）：

| 表号 | 物理表 | 表格前的原文 | 现在的定位方式 |
| --- | --- | --- | --- |
| `21-2` | #25 | `21-2                  大学生创新基地科研项目一览`（**同一段**，没有「表」字） | 放宽正则为 `21-2`，同段切片取标题 |
| `40` | #42 | `注：附教学任务书表39 ` → `同行专家评价制度`（**全文没有「表40」**） | 认那句「注：…表39」为定位锚点，标题取下一段，表号文本改写为 `表40` |
| `78` | #72 | `填表人：       年   月   日表78` → `教学改革规划`（编号**挂在段尾**） | 正则要求「表78 在段尾」，标题取下一段，表号文本取 `表78` |

**为什么 40 敢改写表号文本**：那句「注：附教学任务书表39」指的是**附件型的逻辑表 39**
（教学任务书），而紧跟其后的物理表标题是「同行专家评价制度」—— 系统目录里它是 `40`。
表号与标题对不上时，以「物理表 + 标题」为准，这正是 §二 的人工核对结论。

### 表头行

源 docx **一个 `w:tblHeader` 都没有**（实测 0 / 1061 行），只能自己判。判据只有两条结构信号：

1. 第 0 行「唯一单元格」全部有文字且**至少 2 列**（1×1 内容框不算表头，如 表 42/43 的书写框）；
2. 第 0 行有 `vMerge=restart`（纵向合并）时，往后数到合并结束 —— 这才是**两层表头**的证据
   （表 19 的「类 别」、表 45 的「时 间」、表 77 的「合 计」）。

为什么不按「文字短不短」判：表 19 的第 2 行 `理论课 / A / B / C` 也全是短词，
按长度判会把数据行当表头，跨页时反复重复 —— 比不标更糟。

## 用法

```bash
python scripts/source_template_style.py              # 打印提取结果（dry-run）
python scripts/source_template_style.py --write      # 重写 source_template_styles_generated.py
python scripts/source_template_style.py --check      # 与已生成文件比对（不一致 → exit 1）
```
"""

from __future__ import annotations

import argparse
import pprint
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402
from docx.enum.text import WD_ALIGN_PARAGRAPH  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402
from docx.shared import Pt  # noqa: E402
from docx.table import Table  # noqa: E402
from docx.text.paragraph import Paragraph  # noqa: E402

from scripts.form_docx_source import (  # noqa: E402
    DEFAULT_SOURCE_DOCX,
    NO_TABLE_FORM_NOS,
    physical_positions,
)

#: 生成文件（入库，供模板构建器与测试共用）
GENERATED_PATH = Path(__file__).with_name("source_template_styles_generated.py")

#: 最多认几层表头（源表实际最深 2 层；留一层余量）
MAX_HEADER_ROWS = 3

#: 标题里允许出现的对齐值
_ALIGN_NAMES = {0: "left", 1: "center", 2: "right", 3: "justify"}
_ALIGN_BY_NAME = {
    "left": WD_ALIGN_PARAGRAPH.LEFT,
    "center": WD_ALIGN_PARAGRAPH.CENTER,
    "right": WD_ALIGN_PARAGRAPH.RIGHT,
    "justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}

#: 自动规则判不出、但有明确实据的表 —— **人工钉死，且逐条写明理由**。
#:
#: 判定规则（见 `header_rows_of`）依赖两个结构信号：「第 0 行唯一单元格全有字」
#: 与「`vMerge=restart` 的纵向合并」。下面两张表恰好都不满足，但确实是表头：
#:
#: - **表 23**：第 0 行是「姓 名 / 职 称 / 学 历」三个标题格 + 若干空值格，
#:   有空单元格 → 规则判不出。它是表头（不是数据），跨页重复也是对的。
#: - **表 77 第 1 张物理表**：「种 类 / 公共图书 / …」+「册 数」是两层表头，
#:   但源文件没写 `vMerge`，第二行只有首格有字 → 规则判不出。
#:
#: Phase 188 追加 **表 21-2**：第 0 行是「序号 / 科研项目名称 / 指导教师 / 学生名单 /
#: （空格，横向合并的续格）/ 起止时间」，有一个空单元格 → 规则同样判不出；
#: 它与 21-1（物理表 #24）是同版式的登记表，第 0 行必须是表头。
HEADER_ROW_OVERRIDES: dict[str, list[list[int]]] = {
    "23": [[0]],
    "21-2": [[0]],
    # Phase 188：77 只剩 #70、#71 两张物理表（#72 是表 78），故只有 2 组
    "77": [[0, 1], [0, 1]],
}


# --------------------------------------------------------------------------- #
# 表号写坏的三种表（Phase 188）
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class TitleAnomaly:
    """表号在原文件里没按 `表N` 写 —— 怎么定位，为什么这么定位。

    每个字段都是「实据驱动」，没有一处是猜的（原文段落见模块 docstring 的表）。
    """

    #: 在「表格前 8 段」窗口里 `re.match` 用的正则（不是 `search`，必须从段首起算）
    label_pattern: str
    #: 表号段的**落盘文本**；`None` = 直接用正则命中的原文
    label_text: str | None = None
    #: 源文件该段完全没有标题字体时，收敛到哪个东亚字体（`None` = 不动）
    title_east_asia: str | None = None
    #: 同上，字号 / 加粗（`None` = 不动）
    title_size_pt: float | None = None
    title_bold: bool | None = None
    #: 标题段落对齐（`None` = 沿用源文件）
    title_alignment: str | None = None
    #: 表号段字号（`None` = 取源文件第一个有文字的 run）
    label_size_pt: float | None = None
    #: 为什么需要这条例外（写清实据，供复核）
    reason: str = ""


#: Phase 188：三处表号异常。**归属由 `physical_positions()` 的强制映射兜底**，
#: 这里的正则只负责「把表号段和标题段从段落里切出来」。
TITLE_ANOMALIES: dict[str, TitleAnomaly] = {
    "21-2": TitleAnomaly(
        # 原文：`21-2                  大学生创新基地科研项目一览`（同一段，无「表」字）
        label_pattern=r"^\s*21\s*-\s*2(?![0-9])",
        label_text=None,  # 原文就是 `21-2`，不替它补「表」字
        # 该段整段是 12pt 宋体（表号写坏时的排版残留），没有标题字体；
        # 其余 79 张表的标题都是楷体_GB2312 18pt 粗 → 收敛过去，否则 PDF 里这一行明显偏小。
        title_east_asia="楷体_GB2312",
        title_size_pt=18.0,
        title_bold=True,
        # 原表是靠「21-2」与标题之间那 18 个空格把标题推到视觉居中的；拆成两段后
        # 空格被剥掉，不显式居中就会贴在左边距上。
        title_alignment="center",
        reason="表号与标题写在同一段且缺「表」字；该段无标题字体（12pt 宋体），按全表标题口径收敛",
    ),
    "40": TitleAnomaly(
        # 原文：38 的物理表之后是 `注：附教学任务书表39 `，再下一段才是标题
        label_pattern=r"^\s*注\s*[:：]\s*附教学任务书\s*表\s*39\s*$",
        # 那句「表39」指的是附件型的逻辑表 39，不是这张；系统目录里这张是 40
        label_text="表40",
        reason="全文没有「表40」；该物理表的定位锚点是「注：附教学任务书表39」，标题为「同行专家评价制度」",
    ),
    "78": TitleAnomaly(
        # 原文：`填表人：       年   月   日表78`（编号挂在段尾），下一段才是标题
        label_pattern=r"^.*表\s*78\s*$",
        label_text="表78",
        # 该段第一个有文字的 run 是「填表人：…」且没写字号（继承 docDefaults 12pt），
        # 取它的 sz 会得到 None；真正的表号 run「表78」是 12pt，与其余 79 张表一致。
        label_size_pt=12.0,
        reason="表号挂在「填表人： 年 月 日」段尾，不是独立表号段；标题是下一段「教学改革规划」",
    ),
}


def _pattern_for(form_no: str) -> re.Pattern[str]:
    """该表号用哪条正则定位表号段（三处异常走 `TITLE_ANOMALIES`）。"""
    anomaly = TITLE_ANOMALIES.get(form_no)
    if anomaly is not None:
        return re.compile(anomaly.label_pattern)
    return _label_regex(form_no)


# --------------------------------------------------------------------------- #
# 段落 / run 的小工具
# --------------------------------------------------------------------------- #
def _label_regex(form_no: str) -> re.Pattern[str]:
    """`表14 -1` 这种带空格的分隔也要认（源 docx 表 14-1 就是这么写的）。"""
    head, _, tail = form_no.partition("-")
    pattern = r"^\s*表\s*" + re.escape(head) + (r"\s*-\s*" + re.escape(tail) if tail else "")
    return re.compile(pattern)


def _effective_font(run: Any, doc_defaults: dict[str, str]) -> dict[str, str]:
    """run 的东亚 / 拉丁字体（没写就回落 `docDefaults`，源表大量 run 就是这样）。"""
    out = dict(doc_defaults)
    rpr = run._element.find(qn("w:rPr"))
    if rpr is not None:
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is not None:
            for key, attr in (
                ("east_asia", "w:eastAsia"),
                ("ascii", "w:ascii"),
            ):
                value = rfonts.get(qn(attr))
                if value:
                    out[key] = value
    return out


def _run_size_pt(run: Any, fallback: float | None) -> float | None:
    rpr = run._element.find(qn("w:rPr"))
    if rpr is not None:
        size = rpr.find(qn("w:sz"))
        if size is not None:
            try:
                return int(size.get(qn("w:val"))) / 2
            except (TypeError, ValueError):
                return fallback
    return fallback


def _doc_defaults(doc: Any) -> dict[str, str]:
    """源 docx 的 `docDefaults` —— 表头字体就是靠它（宋体 + Times New Roman）。"""
    defaults = {"east_asia": "宋体", "ascii": "Times New Roman"}
    try:
        styles_el = doc.styles.element
    except Exception:  # noqa: BLE001
        return defaults
    node = styles_el.find(qn("w:docDefaults"))
    if node is None:
        return defaults
    rpr_default = node.find(qn("w:rPrDefault"))
    if rpr_default is None:
        return defaults
    rpr = rpr_default.find(qn("w:rPr"))
    if rpr is None:
        return defaults
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        return defaults
    if rfonts.get(qn("w:eastAsia")):
        defaults["east_asia"] = rfonts.get(qn("w:eastAsia")) or defaults["east_asia"]
    if rfonts.get(qn("w:ascii")):
        defaults["ascii"] = rfonts.get(qn("w:ascii")) or defaults["ascii"]
    return defaults


def _paragraph_spacing(paragraph: Any) -> dict[str, Any]:
    """标题段的段落属性（对齐 / 缩进 / 间距 / 行距），`None` = 源表没写。"""
    fmt = paragraph.paragraph_format
    spacing: dict[str, Any] = {
        "alignment": _ALIGN_NAMES.get(int(paragraph.alignment)) if paragraph.alignment is not None else None,
        "first_line_indent_pt": fmt.first_line_indent.pt if fmt.first_line_indent is not None else None,
        "left_indent_pt": fmt.left_indent.pt if fmt.left_indent is not None else None,
        "space_before_pt": fmt.space_before.pt if fmt.space_before is not None else None,
        "space_after_pt": fmt.space_after.pt if fmt.space_after is not None else None,
        "line_spacing": fmt.line_spacing if isinstance(fmt.line_spacing, float) else None,
        "keep_with_next": bool(fmt.keep_with_next) if fmt.keep_with_next is not None else None,
    }
    return spacing


# --------------------------------------------------------------------------- #
# 标题段提取
# --------------------------------------------------------------------------- #
def _title_of(
    paragraphs: list[Any],
    label_pattern: re.Pattern[str],
    defaults: dict[str, str],
    form_no: str = "",
    anomaly: TitleAnomaly | None = None,
) -> dict[str, Any] | None:
    """从「表格前面的段落列表」（正序）里取表号段 + 标题段。

    `anomaly` 只用于表号写坏的三张表（21-2 / 40 / 78）：修正表号文本、
    必要时把标题字体收敛到全表口径。判定逻辑本身不变。
    """
    label_index: int | None = None
    for index in range(len(paragraphs) - 1, -1, -1):
        if label_pattern.match(paragraphs[index].text):
            label_index = index
            break
    if label_index is None:
        return None

    label_paragraph = paragraphs[label_index]
    match = label_pattern.match(label_paragraph.text)
    assert match is not None  # 上面刚匹配过
    rest_of_label = label_paragraph.text[match.end() :]

    if rest_of_label.strip():
        # ② 表号与标题挤在同一段：按字符偏移把 run 切开
        title_paragraph = label_paragraph
        title_runs = _runs_after(label_paragraph, match.end(), defaults)
        title_text = "".join(item["text"] for item in title_runs).strip()
        label_text = label_paragraph.text[: match.end()].strip()
    else:
        # ① 分两段：标题是表号段后面的第一个非空段
        title_paragraph = None
        for paragraph in paragraphs[label_index + 1 :]:
            if paragraph.text.strip():
                title_paragraph = paragraph
                break
        if title_paragraph is None:
            return None
        title_runs = _all_runs(title_paragraph, defaults)
        title_text = title_paragraph.text.strip()
        label_text = label_paragraph.text.strip()

    if not title_text or not title_runs:
        return None

    title_runs, font_fixed = _normalize_title_fonts(title_runs, form_no)

    if anomaly is not None:
        label_text = anomaly.label_text or label_text
        if anomaly.title_east_asia or anomaly.title_size_pt or anomaly.title_bold is not None:
            for run in title_runs:
                if anomaly.title_east_asia:
                    run["east_asia"] = anomaly.title_east_asia
                if anomaly.title_size_pt:
                    run["size_pt"] = anomaly.title_size_pt
                if anomaly.title_bold is not None:
                    run["bold"] = anomaly.title_bold
            font_fixed = True
            print(f"  [WARN] 表{form_no} 标题字体按异常口径收敛（{anomaly.reason}）")

    # 表号段的字号取**第一个有文字**的 run：源表 23 的表号段前面挂了一个
    # 18pt 的空 run（排版残留），取 runs[0] 会把表号放大成 18pt。
    label_run = next((run for run in label_paragraph.runs if run.text.strip()), None)
    label_size = _run_size_pt(label_run, None) if label_run is not None else None
    spacing = _paragraph_spacing(title_paragraph)
    if anomaly is not None:
        if anomaly.label_size_pt is not None:
            label_size = anomaly.label_size_pt
        if anomaly.title_alignment is not None:
            spacing["alignment"] = anomaly.title_alignment

    return {
        "label_text": label_text,
        "label_size_pt": label_size,
        "title_text": title_text,
        "title_runs": title_runs,
        "title_font_normalized": font_fixed,
        **spacing,
    }


#: 标题允许的东亚字体（与 `app.services.docx_font.TITLE_ALLOWED_EAST_ASIA` 同口径，
#: 这里独立写一份是为了让脚本能单独跑，不必先 import 应用包）
_ALLOWED_TITLE_FONTS = (
    "楷体_GB2312",
    "KaiTi_GB2312",
    "KaiTi",
    "楷体",
    "黑体",
    "SimHei",
)


def _normalize_title_fonts(
    runs: list[dict[str, Any]], form_no: str
) -> tuple[list[dict[str, Any]], bool]:
    """把标题里**混进来的非标题字体**收敛到该标题的主字体。

    唯一的实据案例是表 19：标题里那段「（**系或**教研室）」是后来粘进去的占位说明，
    在源文件里是 12pt 宋体 —— 留着它，PDF 的标题就一行三种字体，
    与「标题恢复楷体」的验收口径直接冲突。

    做法是取**字符数最多的允许字体**当主语（表 8 因此仍是「楷体为主、黑体保留」），
    只改不合法的那几个 run，并在结果里记 `title_font_normalized=True` 便于复核。
    """
    counts: dict[str, int] = {}
    for run in runs:
        east_asia = str(run.get("east_asia") or "")
        if any(token in east_asia for token in _ALLOWED_TITLE_FONTS):
            counts[east_asia] = counts.get(east_asia, 0) + len(str(run.get("text") or ""))
    if not counts:
        return runs, False
    dominant = max(counts.items(), key=lambda kv: kv[1])[0]

    fixed = False
    for run in runs:
        east_asia = str(run.get("east_asia") or "")
        if any(token in east_asia for token in _ALLOWED_TITLE_FONTS):
            continue
        print(f"  [WARN] 表{form_no} 标题里混入 {east_asia or '未声明'}，已收敛为 {dominant}：{run['text']!r}")
        run["east_asia"] = dominant
        fixed = True
    return runs, fixed


def _runs_after(paragraph: Any, start: int, defaults: dict[str, str]) -> list[dict[str, Any]]:
    """取段落里**第 `start` 个字符之后**的 run（表号与标题同段时用）。"""
    out: list[dict[str, Any]] = []
    offset = 0
    for run in paragraph.runs:
        text_value = run.text
        run_start, run_end = offset, offset + len(text_value)
        offset = run_end
        if run_end <= start:
            continue
        piece = text_value[max(0, start - run_start) :]
        if not piece.strip():
            # 纯空白（表号与标题之间的填充空格、制表位）不进标题
            continue
        out.append(_run_spec(run, piece.lstrip() if not out else piece, defaults))
    return out


def _all_runs(paragraph: Any, defaults: dict[str, str]) -> list[dict[str, Any]]:
    return [_run_spec(run, run.text, defaults) for run in paragraph.runs if run.text.strip()]


def _run_spec(run: Any, text_value: str, defaults: dict[str, str]) -> dict[str, Any]:
    font = _effective_font(run, defaults)
    return {
        "text": text_value,
        "east_asia": font["east_asia"],
        "ascii": font["ascii"],
        "size_pt": _run_size_pt(run, None),
        "bold": bool(run.bold) if run.bold is not None else False,
    }


# --------------------------------------------------------------------------- #
# 表头行提取
# --------------------------------------------------------------------------- #
def _cell_text(tc: Any) -> str:
    return "".join(node.text or "" for node in tc.iter(qn("w:t"))).strip()


def _vmerge_of(tc: Any) -> str | None:
    tc_pr = tc.find(qn("w:tcPr"))
    if tc_pr is None:
        return None
    node = tc_pr.find(qn("w:vMerge"))
    if node is None:
        return None
    # 无值为 continue（OOXML 老写法），`restart` 才是合并起点
    return node.get(qn("w:val")) or "continue"


def header_rows_of(table: Table) -> list[int]:
    """表头行号（0 起）。规则见模块 docstring「表头行」一节。"""
    rows = list(table.rows)
    if not rows:
        return []
    first_cells = rows[0]._tr.findall(qn("w:tc"))  # noqa: SLF001 - 唯一单元格，不展开合并
    if len(first_cells) < 2:
        return []
    if any(not _cell_text(tc) for tc in first_cells):
        return []

    depth = 1
    if any(_vmerge_of(tc) == "restart" for tc in first_cells):
        for row in rows[1:MAX_HEADER_ROWS]:
            cells = row._tr.findall(qn("w:tc"))  # noqa: SLF001
            if not cells:
                break
            continues = [tc for tc in cells if _vmerge_of(tc) == "continue"]
            if not continues:
                break
            # 续行里的 `vMerge=continue` 单元格**本来就没有文字**（表 19「类 别」、
            # 表 45「时 间」、表 77「合 计」都是这样），所以只校验有文字的那部分。
            labelled = [tc for tc in cells if _vmerge_of(tc) != "continue"]
            if any(not _cell_text(tc) for tc in labelled):
                break
            depth += 1
    return list(range(depth))


def _header_sizes(table: Table, row_indexes: list[int]) -> list[float]:
    """表头行里出现过的字号（升序去重）—— 供快照与审计核对。"""
    sizes: set[float] = set()
    for index in row_indexes:
        if index >= len(table.rows):
            continue
        for cell in table.rows[index].cells:
            for paragraph in cell.paragraphs:
                for run in paragraph.runs:
                    size = _run_size_pt(run, None)
                    if size is not None:
                        sizes.add(size)
    return sorted(sizes)


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def extract(source: Path = DEFAULT_SOURCE_DOCX) -> dict[str, dict[str, Any]]:
    """`表号 -> 源表样式`。

    Phase 188 起覆盖**全部 80 个有物理表的表号**（82 张物理表）；
    唯一不在其中的是 `39`（附件型逻辑表，源文件没有独立物理表，走合成版式）。
    """
    doc = Document(str(source))
    defaults = _doc_defaults(doc)
    body = list(doc.element.body.iterchildren())
    table_children = [child for child in body if child.tag == qn("w:tbl")]
    positions = physical_positions(source)

    out: dict[str, dict[str, Any]] = {}

    def _sort_key(item: tuple[str, list[int]]) -> tuple[int, str]:
        head = int(item[0].split("-")[0])
        return head, item[0]

    for form_no, pos_list in sorted(positions.items(), key=_sort_key):
        if form_no in NO_TABLE_FORM_NOS:
            continue
        anomaly = TITLE_ANOMALIES.get(form_no)
        first_pos = pos_list[0]
        body_index = next(
            index for index, child in enumerate(body) if child is table_children[first_pos]
        )
        # 表格前面最多看 8 段：源表里标题段与表格之间可能夹空段（表 77 夹了 2 个空段）
        # 或一行「院系 / 教研室」信息行（表 19 / 45）。
        window = [
            Paragraph(body[index], doc)
            for index in range(max(0, body_index - 8), body_index)
            if body[index].tag == qn("w:p")
        ]
        style = _title_of(window, _pattern_for(form_no), defaults, form_no, anomaly)
        if style is None:
            # 有物理表却提不出标题 —— 不能静默跳过，否则「80 张模板」会悄悄少一张
            print(f"  [WARN] 表{form_no}（物理表 {pos_list}）提取不到表号/标题段，请核对 TITLE_ANOMALIES")
            continue

        header_rows: list[list[int]] = []
        header_sizes: list[list[float]] = []
        for pos in pos_list:
            table = Table(table_children[pos], doc)
            rows = header_rows_of(table)
            header_rows.append(rows)
            header_sizes.append(_header_sizes(table, rows))

        if form_no in HEADER_ROW_OVERRIDES:
            header_rows = [list(rows) for rows in HEADER_ROW_OVERRIDES[form_no]]
            header_sizes = [
                _header_sizes(Table(table_children[pos], doc), header_rows[index])
                if index < len(pos_list)
                else []
                for index, pos in enumerate(pos_list)
            ]

        record = {
            "form_no": form_no,
            **style,
            "header_rows": header_rows,
            "header_size_pt": header_sizes,
            "header_east_asia": defaults["east_asia"],
            "header_ascii": defaults["ascii"],
            "template_tables": len(pos_list),
        }
        if anomaly is not None:
            # 只有表号写坏的表才有这个键（21-2 / 40 / 78），正常表不带 → 生成文件 diff 干净
            record["title_anomaly"] = anomaly.reason
        out[form_no] = record
    return out


def render_module(styles: dict[str, dict[str, Any]]) -> str:
    """把手写清单渲染成可入库的 Python 模块（`pprint` 保证是合法字面量）。"""
    body = pprint.pformat(styles, width=108, sort_dicts=False)
    return (
        '"""Phase 185：源表标题 / 表头样式清单 —— **自动生成，请勿手改**。\n'
        "\n"
        "来源：`scripts/source_template_style.py`（读权威 85 表 docx 提取）。\n"
        "重新生成：`python scripts/source_template_style.py --write`\n"
        "校验未漂移：`python scripts/source_template_style.py --check`\n"
        "\n"
        "字段说明：\n"
        "\n"
        "- `label_text` / `title_text`：表号段与标题段的**原文**（标题里的排版空格保留）；\n"
        "- `title_runs`：标题逐 run 的字体/字号/加粗 —— 表 8 的「博 」就是黑体 16pt，\n"
        "  整段统一成楷体会与原表不符，所以按 run 保存；\n"
        "- `alignment` / `*_indent_pt` / `line_spacing`：标题段段落属性，`None` = 源表没写；\n"
        "- `header_rows`：**每个物理表格**的表头行号（表 19/45/77 是两层表头）；\n"
        "- `header_size_pt`：该表头行里出现过的字号；\n"
        "- `header_east_asia` / `header_ascii`：表头字体（= 源 docx 的 docDefaults）；\n"
        "- `template_tables`：该表号占几张物理表（21-1/38/40/78 各 1 张，77 是 2 张）；\n"
        "- `title_anomaly`：表号在原文件里写坏时的定位说明（仅 21-2 / 40 / 78 有此键）。\n"
        '"""\n'
        "\n"
        "from __future__ import annotations\n"
        "\n"
        "from typing import Any\n"
        "\n"
        "SOURCE_STYLES: dict[str, dict[str, Any]] = " + body + "\n\n"
        '__all__ = ["SOURCE_STYLES"]\n'
    )


def style_of(form_no: str | None) -> dict[str, Any] | None:
    """按表号取源表样式（构建器与测试共用；没有就 `None` → 走合成版式）。"""
    if not form_no:
        return None
    from scripts.source_template_styles_generated import SOURCE_STYLES

    return SOURCE_STYLES.get(form_no)


# --------------------------------------------------------------------------- #
# 写入模板：表号行 + 标题段（构建器调用）
# --------------------------------------------------------------------------- #
def apply_source_title(doc: Any, form_no: str) -> bool:
    """在文档末尾追加「表号行」与「标题段」，返回是否写入。

    构建器都在**复制表格之前**调用，此时正文还是空的，所以实际落在文档开头；
    这一步本身只负责 append（不插到最前），避免与 `w:sectPr` 的位置纠缠。

    两条硬约束（都来自源表实测）：

    1. **表号与标题是两个段落** —— 源 docx 里它们是两段（表 12/18-2/18-3 挤在一段，
       提取时已切开），合并成一段就不是原表版式了；
    2. **标题逐 run 还原** —— 表 8 的「博 」是黑体 16pt，整段统一成楷体会与原表不符。

    段落样式分别挂 `TamsSourceLabel` / `TamsSourceTitle`：这既是版式，
    也是后续 `normalize_document_fonts` 的**分区标记**。
    """
    from app.services import docx_font

    style = style_of(form_no)
    if style is None:
        return False

    docx_font.ensure_source_styles(doc)

    label = doc.add_paragraph(style=docx_font.LABEL_STYLE_NAME)
    label_run = label.add_run(style["label_text"])
    if style.get("label_size_pt"):
        label_run.font.size = Pt(float(style["label_size_pt"]))

    title = doc.add_paragraph(style=docx_font.TITLE_STYLE_NAME)
    alignment = _ALIGN_BY_NAME.get(str(style.get("alignment") or ""))
    if alignment is not None:
        title.alignment = alignment
    fmt = title.paragraph_format
    if style.get("first_line_indent_pt") is not None:
        fmt.first_line_indent = Pt(float(style["first_line_indent_pt"]))
    if style.get("left_indent_pt") is not None:
        fmt.left_indent = Pt(float(style["left_indent_pt"]))
    if style.get("space_before_pt") is not None:
        fmt.space_before = Pt(float(style["space_before_pt"]))
    if style.get("space_after_pt") is not None:
        fmt.space_after = Pt(float(style["space_after_pt"]))
    if style.get("line_spacing") is not None:
        fmt.line_spacing = float(style["line_spacing"])
    if style.get("keep_with_next"):
        fmt.keep_with_next = True

    for spec in style["title_runs"]:
        run = title.add_run(spec["text"])
        if spec.get("size_pt"):
            run.font.size = Pt(float(spec["size_pt"]))
        if spec.get("bold"):
            run.bold = True
        docx_font.apply_title_font(run, east_asia=str(spec.get("east_asia") or docx_font.TITLE_FONT_EAST_ASIA))
    return True


def apply_source_header_rows(doc: Any, form_no: str) -> int:
    """把该表的表头行标成 `w:tblHeader`，返回标记的行数。

    为什么要标：一是**跨页重复表头**（长表第 2 页也看得懂列是什么），
    二是给 `normalize_document_fonts` 一个稳定信号 —— 表头要保留「宋体 + Times New Roman」，
    不能跟着正文压成 SimSun。
    """
    from app.services import docx_font

    style = style_of(form_no)
    if style is None:
        return 0
    marked = 0
    for table_index, row_indexes in enumerate(style["header_rows"]):
        if table_index >= len(doc.tables):
            continue
        table = doc.tables[table_index]
        for row_index in row_indexes:
            if row_index >= len(table.rows):
                continue
            docx_font.mark_header_row(table.rows[row_index])
            marked += 1
    return marked


def main() -> None:
    parser = argparse.ArgumentParser(description="提取源表标题/表头样式")
    parser.add_argument("--source", default=None, help="权威 docx 路径")
    parser.add_argument("--write", action="store_true", help="重写生成文件")
    parser.add_argument("--check", action="store_true", help="与已生成文件比对")
    args = parser.parse_args()

    source = Path(args.source or DEFAULT_SOURCE_DOCX)
    if not source.exists():
        raise SystemExit(f"找不到权威 docx：{source}")

    styles = extract(source)
    print(f"提取到 {len(styles)} 张表的样式（源文件只读：{source}）")

    title_sizes: dict[str, int] = {}
    header_depth: dict[int, int] = {}
    for item in styles.values():
        key = "/".join(str(run["size_pt"]) for run in item["title_runs"])
        title_sizes[key] = title_sizes.get(key, 0) + 1
        for rows in item["header_rows"]:
            header_depth[len(rows)] = header_depth.get(len(rows), 0) + 1
    print("标题字号分布:", dict(sorted(title_sizes.items(), key=lambda kv: str(kv[0]))))
    print("每张物理表的表头行数分布:", dict(sorted(header_depth.items())))
    flagged = [form_no for form_no, item in styles.items() if item.get("title_anomaly")]
    print("表号异常（走 TITLE_ANOMALIES 定位）:", flagged or "无")
    print("逻辑表（源文件无独立物理表，走合成版式）:", list(NO_TABLE_FORM_NOS) or "无")
    missing = [form_no for form_no in physical_positions(source) if form_no not in styles]
    print("未提取到样式的表:", missing or "无")
    if missing:
        raise SystemExit(
            f"有 {len(missing)} 个表号有物理表却提取不到表号/标题段：{missing}；"
            "请核对 TITLE_ANOMALIES 或源文件是否变更"
        )

    text_value = render_module(styles)
    if args.check:
        current = GENERATED_PATH.read_text(encoding="utf-8") if GENERATED_PATH.exists() else ""
        if current != text_value:
            raise SystemExit("生成文件与源 docx 不一致，请运行 --write 重新生成")
        print("生成文件与源 docx 一致。")
        return
    if args.write:
        GENERATED_PATH.write_text(text_value, encoding="utf-8", newline="\n")
        print(f"已写入 {GENERATED_PATH.name}")
        return
    print("dry-run 结束；加 --write 写入，--check 校验。")


if __name__ == "__main__":
    main()
