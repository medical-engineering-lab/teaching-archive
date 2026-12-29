"""从 Word（.docx）/ PDF 解析表格并映射成重复表的行数据（2026-12-21 / 2026-12-22）。

场景：`表56 学生奖励记录`、`表21-1`、`T09` 等重复表/学期表的原表有大量行数据，
页面上只能一行行手填。流程：

    填报页「上传 Word / PDF 导入」→ 本服务解析 → 前端预览 → 并入 content.rows → 用户点保存

约束与边界：

- 只认 `.docx` 与文字版 `.pdf`；`.doc` 请先另存为 `.docx`；扫描件 PDF 无法直接解析；
- 表头按**字段 label**（去空白、去 `*`、去全/半角括号）匹配，不认 key —— 与
  `form_field_constraints` 同一口径；
- 表头行允许出现在表格前几行（PDF 有时把标题一起框进表格）；
- 横向合并的单元格在 python-docx 里会重复返回同一个 `_tc`，这里按相邻去重对齐列；
- PDF 跨页表格：每页重复表头时按表头行跳过，数据行合并；只取与最佳表头匹配列数相同的表；
- 从 Word 转出的表格型 PDF（如「表18-1 教师任课情况」）常见**列被拆成多个物理子列**（中心列 + 两侧窄空列）、
  表头分两行、单元格跨行——解析前先做：空列压缩合并回逻辑列、表头跨行拼成一行、同页数据跨行合并；
- 「序号」列一律按导入顺序重写（不信任文档里的旧序号）；空行、跨页重复的表头行跳过；
- **只解析不写库、不校验字段值**：保存草稿时后端还会跑 `validate_content`。
"""

from __future__ import annotations

import io
import re
from typing import Any

from docx import Document  # python-docx

#: 上传大小上限（nginx 已允许 120m；2026-12-23 用户口径：上传文件上限改 50M）
MAX_WORD_BYTES = 50 * 1024 * 1024
#: 解析行数上限（防超大文档打爆内存；保存侧另有 form_service.MAX_ROWS）
MAX_PARSE_ROWS = 5000
#: 表头最多向前找几行（PDF 表格可能把标题也框进第一行）
_HEADER_SCAN_ROWS = 5
#: 表头区最多跨几行（两行表头 → 一行逻辑表头）
_MAX_HEADER_ROWS = 3

_WS_RE = re.compile(r"\s+", re.UNICODE)


class WordImportError(ValueError):
    """可读的解析失败原因（端点捕获后转 400）。"""


def _norm(text: str) -> str:
    """表头/标签归一化：去掉全部空白、必填星号与括号（全角/半角）。

    括号差异不应导致匹配失败，例如 Word 的「实验（实习）项目名称」应能匹配
    表单的「实验实习项目名称」；「投入资金（元）」也应匹配「投入资金(元)」。
    """
    cleaned = _WS_RE.sub("", str(text or "")).replace("*", "").replace("＊", "")
    for ch in "()（）":
        cleaned = cleaned.replace(ch, "")
    return cleaned


def _cell_text(text: Any) -> str:
    """单元格文本：None 当空；多行合并成一行（中文/日期直接拼接，英文词间补空格）。"""
    if text is None:
        return ""
    lines = [seg.strip() for seg in str(text).replace("\u00a0", " ").splitlines()]
    merged = ""
    for seg in lines:
        if not seg:
            continue
        if (
            merged
            and merged[-1].isascii()
            and merged[-1].isalnum()
            and seg[0].isascii()
            and seg[0].isalnum()
        ):
            merged += " " + seg
        else:
            merged += seg
    return merged.strip()


def _table_rows(table: Any) -> list[list[str]]:
    """读 Word 表格为二维文本；横向合并重复返回的同一格只算一次。"""
    rows: list[list[str]] = []
    for row in table.rows:
        cells: list[str] = []
        last_tc = None
        for cell in row.cells:
            tc = cell._tc
            if tc is last_tc:
                continue
            last_tc = tc
            cells.append(_cell_text(cell.text))
        rows.append(cells)
    return rows


def _is_blank_row(row: list[str]) -> bool:
    return not any(str(cell or "").strip() for cell in row)


def _compress_columns(
    rows: list[list[str]], *, groups: list[list[int]] | None = None
) -> list[list[str]]:
    """把「中心列 + 两侧空壳列」结构的子列合并回逻辑列。

    Word/PDF 转换后常见两类多列结构：
      1) 一整列为空的物理列（相邻表边框、列间隙）——直接丢掉；
      2) 一个逻辑列被排成 **中心列 + 左右两列（或一列）**：左列与中心列同一行都有值
         （如「姓名」+「课程」），右列在下一行接续（如「与高通量」）——按**互斥性**配对：
         某列与左邻列没有任何一行同时有值，就是它的续行/兄弟列。
    只在「整列为空」或「与邻列完全互斥」时合并；把「同一行同时有值」的列保持分开。
    """
    if not rows:
        return rows
    width = max((len(r) for r in rows), default=1)
    width = max(width, 1)
    padded = [list(r) + [""] * (width - len(r)) for r in rows]
    has_data = [any(str(padded[i][c] or "").strip() for i in range(len(padded))) for c in range(width)]
    if groups is None:
        groups = _column_groups_from(padded, has_data)
    if not groups:
        return rows

    result: list[list[str]] = []
    for r in padded:
        row_out: list[str] = []
        for group in groups:
            parts = [str(r[c]).strip() for c in group if c < len(r) and str(r[c]).strip()]
            row_out.append("".join(parts))
        result.append(row_out)
    return result


def _column_groups_from(
    padded: list[list[str]], has_data: list[bool]
) -> list[list[int]]:
    """按「非空且与左邻列互斥」的规则把物理列归并成逻辑列。

    规则（从左到右）：
      - 空列丢弃；
      - 当前列与「上一个逻辑列的主列」在**任何**一行同时有值 → 新开一个逻辑列
        （如「姓名」列与「课程」列同行都有值，是两个逻辑列）；
      - 否则（无任何一行同时有值）→ 视为上一个逻辑列的续行/兄弟列（如「课程」与
        「与高通量」互斥，同一逻辑列）。
    """
    co_values = max((len(r) for r in padded), default=0)
    main_of: list[int] = []  # 每个逻辑列的主列（第一个加入的列）
    groups: list[list[int]] = []
    prev_main: int | None = None
    for c in range(co_values):
        if not has_data[c]:
            continue
        if prev_main is None:
            groups.append([c])
            main_of.append(c)
            prev_main = c
            continue
        # 与上一个逻辑列的主列是否存在同一行同时有值？
        same_row = any(
            str(padded[i][c] or "").strip() and str(padded[i][prev_main] or "").strip()
            for i in range(len(padded))
        )
        if same_row:
            groups.append([c])
            main_of.append(c)
            prev_main = c
        else:
            groups[-1].append(c)
    return groups


def _merge_header_rows(
    rows: list[list[str]], label_index: dict[str, dict[str, Any]]
) -> list[list[str]]:
    """表头跨多行时（如「序 / 号」「起止时 / 间」），把前几行按列拼成一行逻辑表头。"""
    if not rows:
        return rows
    first_hit = -1
    for i, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        if any(_norm(c) in label_index for c in row):
            first_hit = i
            break
    if first_hit < 0:
        return rows
    # 表头区 = 从第一行命中字段的行开始，连续「不是数据行」的行
    # （数据行特征：编号/年号/中文姓名等，靠"是否含数字开头"粗判）
    end = first_hit
    for i in range(first_hit + 1, min(len(rows), first_hit + _MAX_HEADER_ROWS)):
        if any(_looks_like_data(c) for c in rows[i]):
            break
        end = i
    if end <= 0:
        return rows
    top = rows[: end + 1]
    width = max((len(r) for r in top), default=0)
    merged: list[str] = []
    for c in range(width):
        parts = [str(r[c]).strip() for r in top if c < len(r) and str(r[c]).strip()]
        merged.append("".join(parts))
    return [merged] + rows[end + 1 :]


def _column_groups(tables: list[list[list[str]]]) -> list[list[int]] | None:
    """取各表里列数最多的那一张算列块（跨页/跨表复用同一套逻辑列）。"""
    if not tables:
        return None
    widest = max(tables, key=lambda t: max((len(r) for r in t), default=0))
    width = max((len(r) for r in widest), default=0)
    if width <= 0:
        return None
    padded = [list(r) + [""] * (width - len(r)) for r in widest]
    has_data = [
        any(str(padded[i][c] or "").strip() for i in range(len(padded))) for c in range(width)
    ]
    return _column_groups_from(padded, has_data) or None


def _looks_like_data(text: str) -> bool:
    """粗判：编号（01 / 12.）、日期、或含数字的单元格像数据行。"""
    t = str(text or "").strip()
    if not t:
        return False
    if re.match(r"^[\d０-９]+[.、]?$", t):
        return True
    return bool(re.search(r"\d{2,}", t))


def _merge_wrapped_rows(
    rows: list[dict[str, str]], serial_keys: list[str]
) -> list[dict[str, str]]:
    """数据行跨行时（续行没有序号等首列），把续行并入上一行同名字段。"""
    if not rows or not serial_keys:
        return rows
    serial_key = serial_keys[0]
    merged: list[dict[str, str]] = []
    for row in rows:
        if not str(row.get(serial_key, "")).strip() and merged:
            prev = merged[-1]
            for key, value in row.items():
                if not value:
                    continue
                prev[key] = (prev.get(key, "") + value).strip()
            continue
        merged.append(dict(row))
    return merged


def _find_header(
    rows: list[list[str]], label_index: dict[str, dict[str, Any]]
) -> tuple[int, dict[int, dict[str, Any]]]:
    """在表格前几行里找匹配字段最多的行作为表头。"""
    best_idx = -1
    best_mapping: dict[int, dict[str, Any]] = {}
    for idx, row in enumerate(rows[:_HEADER_SCAN_ROWS]):
        mapping: dict[int, dict[str, Any]] = {}
        used_keys: set[str] = set()
        for col, cell in enumerate(row):
            field = label_index.get(_norm(cell))
            if field is None or str(field.get("key")) in used_keys:
                continue
            mapping[col] = field
            used_keys.add(str(field.get("key")))
        if len(mapping) > len(best_mapping):
            best_idx = idx
            best_mapping = mapping
    return best_idx, best_mapping


def _parse_tables(
    tables: list[list[list[str]]], *, fields: list[dict[str, Any]]
) -> dict[str, Any]:
    """把若干二维表格（可能跨页）按字段 label 映射成行对象。"""
    label_index: dict[str, dict[str, Any]] = {}
    for field in fields:
        label_index.setdefault(_norm(str(field.get("label") or "")), field)

    # 不同页/不同表的物理列结构可能不一样（列被拆成的子列数不同）→ **逐表本地算列块**，
    # 不跨表复用；且每个排版差异算一份候选，最后挑「单表匹配列数最多」的那一套。
    candidates: list[tuple[list[list[str]], int, dict[int, dict[str, Any]]]] = []
    for raw_rows in tables:
        if not raw_rows:
            continue
        # 同一张原始表可能先被分成多个碎片表（python-docx/pdfplumber 的横向合并碎片），
        # 这里只看「列数足够多」的主表；列块按本表自己算。
        width = max((len(r) for r in raw_rows), default=0)
        if width < 2:
            continue
        rows = _compress_columns(raw_rows)
        rows = _merge_header_rows(rows, label_index)
        header_idx, mapping = _find_header(rows, label_index)
        if header_idx < 0 or not mapping:
            continue
        candidates.append((rows, header_idx, mapping))
    if not candidates:
        labels = " / ".join(str(f.get("label") or "") for f in fields if f.get("label"))
        raise WordImportError(
            f"未在文档表格中找到与表单字段匹配的列（表单字段：{labels}）；"
            "请确认表格第一行是表头且列名与页面一致"
        )

    best_count = max(len(mapping) for _, _, mapping in candidates)
    best_rows, best_header_idx, best_mapping = next(
        item for item in candidates if len(item[2]) == best_count
    )
    header = best_rows[best_header_idx]
    header_norm = [_norm(c) for c in header]
    matched_keys = {str(f["key"]) for f in best_mapping.values()}
    serial_keys = [str(f["key"]) for f in fields if _norm(str(f.get("label") or "")) == "序号"]

    out_rows: list[dict[str, str]] = []
    for rows, header_idx, mapping in candidates:
        if {str(f["key"]) for f in mapping.values()} != matched_keys:
            continue
        page_rows: list[dict[str, str]] = []
        for raw in rows[header_idx + 1 :]:
            if len(out_rows) + len(page_rows) >= MAX_PARSE_ROWS:
                break
            if _is_blank_row(raw):
                continue
            if [_norm(c) for c in raw] == header_norm:  # 跨页重复的标题行
                continue
            row: dict[str, str] = {}
            for idx, field in mapping.items():
                row[str(field["key"])] = _cell_text(raw[idx]) if idx < len(raw) else ""
            page_rows.append(row)
        out_rows.extend(_merge_wrapped_rows(page_rows, serial_keys))

    if serial_keys:
        for no, row in enumerate(out_rows, start=1):
            for key in serial_keys:
                row[key] = str(no)

    unmatched = [
        header[i]
        for i in range(len(header))
        if i not in best_mapping and str(header[i]).strip()
    ]
    missing = [
        {"key": str(f["key"]), "label": str(f.get("label") or "")}
        for f in fields
        if str(f["key"]) not in matched_keys
    ]
    columns = [
        {
            "index": idx,
            "header": header[idx],
            "label": str(f.get("label") or ""),
            "key": str(f["key"]),
        }
        for idx, f in sorted(best_mapping.items())
    ]
    return {
        "rows": out_rows,
        "total": len(out_rows),
        "columns": columns,
        "unmatched_headers": unmatched,
        "missing_fields": missing,
    }


def parse_word_rows(data: bytes, *, fields: list[dict[str, Any]]) -> dict[str, Any]:
    """解析 docx 表格为 `{rows, total, columns, unmatched_headers, missing_fields}`。"""
    if not data:
        raise WordImportError("文件内容为空")
    if len(data) > MAX_WORD_BYTES:
        raise WordImportError(f"文件过大（上限 {MAX_WORD_BYTES // (1024 * 1024)}MB）")
    if data[:2] != b"PK":
        raise WordImportError("文件不是 .docx 格式（.doc 请先在 Word 中「另存为」.docx 再上传）")
    try:
        doc = Document(io.BytesIO(data))
    except Exception as exc:  # noqa: BLE001 - 损坏的 zip / 非 docx 一律转可读错误
        raise WordImportError("无法打开 Word 文件，请确认是有效的 .docx") from exc
    if not doc.tables:
        raise WordImportError("Word 文档里没有表格，无法导入")

    tables = [_table_rows(table) for table in doc.tables]
    return _parse_tables(tables, fields=fields)


def parse_pdf_rows(data: bytes, *, fields: list[dict[str, Any]]) -> dict[str, Any]:
    """解析文字版 PDF 中的表格（要求表格有框线；扫描件请先 OCR）。"""
    if not data:
        raise WordImportError("文件内容为空")
    if len(data) > MAX_WORD_BYTES:
        raise WordImportError(f"文件过大（上限 {MAX_WORD_BYTES // (1024 * 1024)}MB）")
    if not data.lstrip()[:4] == b"%PDF":
        raise WordImportError("文件不是 PDF 格式")
    try:
        import pdfplumber  # 延迟导入：未安装时不影响 Word 导入
    except Exception as exc:  # noqa: BLE001
        raise WordImportError("服务端未安装 PDF 解析组件，请联系管理员") from exc

    tables: list[list[list[str]]] = []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            if not pdf.pages:
                raise WordImportError("PDF 文档里没有页面")
            for page in pdf.pages:
                page_tables = page.extract_tables() or []
                for table in page_tables:
                    if not table:
                        continue
                    rows = [[_cell_text(cell) for cell in row] for row in table]
                    if any(any(cell.strip() for cell in row) for row in rows):
                        tables.append(rows)
    except WordImportError:
        raise
    except Exception as exc:  # noqa: BLE001 - 加密/损坏 PDF 转可读错误
        raise WordImportError("无法打开 PDF 文件，请确认是未加密的有效 PDF") from exc
    if not tables:
        raise WordImportError(
            "未在 PDF 中找到可解析的表格（需文字版 PDF 且表格带框线；扫描件请先 OCR 再上传）"
        )
    return _parse_tables(tables, fields=fields)
