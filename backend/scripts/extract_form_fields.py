"""Phase 22.3/22.A：从权威 85 表 docx 批量抽取字段定义（含人工复核后的类型推断规则）。

用法（backend 目录下）::

    python scripts/extract_form_fields.py            # 生成 form_fields_generated.py

规则（铁律：不虚构字段、不把历史示例数据当默认值）：

- 列表头即字段 label（去空白）；key 用 `c1..cn`（技术标识，前端只展示 label）；
- 批量字段一律非必填、**无 default_value**；
- 类型推断（22.A 人工审读全部表头后固化的规则）：数值列（学时/人数/数量/单价/资金/
  面积/容纳/设备值/分数/册数/应开/开出/毕业生数/接待）→ `number`；「是否××」列 →
  `select[是,否]`（原文二选一语义）；doc 类 1×1 制度框 → `textarea`；其余 `text`；
- 精配表（CURATED，含 22.4 手工 10 张与 22.A-1 复核 15 张）不覆盖；
- 源文件没有独立物理表的表（Phase 188 起只剩 39）→ 已在精配，留观清单里只报它。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.form_docx_source import (  # noqa: E402
    DEFAULT_SOURCE_DOCX,
    NO_TABLE_FORM_NOS,
    header_of,
    physical_positions,
)

# 精配表（seed_forms.CURATED 已含，不覆盖）——单一事实源：直接取自 seed_forms.CURATED_FORM_FIELDS
from scripts.seed_forms import CURATED_FORM_FIELDS as _CURATED  # noqa: E402
from scripts.seed_forms import form_type_for  # noqa: E402

CURATED_FORM_NOS = tuple(sorted({"18-1", *_CURATED}))
# 矩阵表待人工清单：22.4 已闭合（19 双矩阵已精配；35/41/45 实测为重复表）
MATRIX_MANUAL_FORM_NOS: tuple[str, ...] = ()

HEADER = '''"""批量抽取的字段定义（Phase 22.3，生成文件——勿手改）。

来源：权威 85 表 docx 的表格表头（`scripts/extract_form_fields.py` 自动生成）。
规则：label=原表头（去空白）、key=c1..cn（列序技术标识）、text 类型、非必填、
**无默认值**（原表历史示例数据严禁进入 default_value）。精配的 18-1/01/11 与
矩阵表（19/35/41/45，待人工行列配置）及无独立物理表的 39 不在本文件
（21-2/40/78 有自己的物理表，但字段已精配，故也不由批量抽取覆盖）。

再生成：`python scripts/extract_form_fields.py`
"""

from __future__ import annotations

from typing import Any

FORM_FIELDS_GENERATED: dict[str, list[dict[str, Any]]] = {
'''


# Phase 22.A 复核规则（人工审读全部表头后固化）：
# ① 数值列（学时/人数/单价/资金/面积/容纳/设备值/分数/册数/应开/开出/毕业生数/接待）
#    → number；② 「是否××」列 → select[是,否]（原文二选一语义）；
# ③ doc 类 1×1 框（制度、措施等）→ textarea；④ 序号列剔除、一律非必填、无 default。

_NUMBER_RE = re.compile(r"学时|人数|数量|单价|资金|面积|容纳|设备值|分数|册数|应开|开出|毕业生数|接待")
_YESNO_RE = re.compile(r"^是否")


def infer_type(label: str, *, form_type: str, is_single_col: bool) -> tuple[str, dict[str, Any] | None]:
    """列名 → (字段类型, options)。纯函数，便于测试。"""
    if form_type == "doc" and is_single_col:
        return "textarea", None
    if _YESNO_RE.match(label):
        return "select", {"choices": ["是", "否"]}
    if _NUMBER_RE.search(label):
        return "number", None
    return "text", None


def extract() -> tuple[dict[str, list[dict[str, Any]]], list[str]]:
    positions = physical_positions(DEFAULT_SOURCE_DOCX)
    out: dict[str, list[dict[str, Any]]] = {}
    empty_header: list[str] = []
    for form_no, pos_list in sorted(
        positions.items(), key=lambda kv: (int(kv[0].split("-")[0]), kv[0])
    ):
        if form_no in CURATED_FORM_NOS or form_no in MATRIX_MANUAL_FORM_NOS:
            continue
        header = header_of(DEFAULT_SOURCE_DOCX, pos_list[0])
        form_type = form_type_for(form_no)
        # 过滤纯序号列（「序号」由引擎渲染行号，不作为字段）
        fields: list[dict[str, Any]] = []
        for col, label in enumerate(header, start=1):
            clean = label.strip()
            if not clean or clean == "序号":
                continue
            field_type, options = infer_type(
                clean, form_type=form_type, is_single_col=len([c for c in header if c.strip()]) == 1
            )
            merged_options = {"source_column": col}
            if options:
                merged_options.update(options)
            fields.append(
                {
                    "key": f"c{len(fields) + 1}",
                    "label": clean,
                    "field_type": field_type,
                    "required": False,
                    "options": merged_options,
                }
            )
        if fields:
            out[form_no] = fields
        else:
            # 原文即空白占位框（如 44/46 等单列制度框已由 textarea 覆盖；其余待人工配置）
            empty_header.append(form_no)
    return out, sorted(empty_header)


def main() -> None:
    fields, empty_header = extract()
    target = Path(__file__).resolve().parent / "form_fields_generated.py"
    lines = [HEADER]
    for form_no, defs in fields.items():
        lines.append(f'    "{form_no}": [')
        for spec in defs:
            options = spec["options"]
            lines.append(
                f'        {{"key": "{spec["key"]}", "label": "{spec["label"]}", '
                f'"field_type": "text", "required": False, '
                f'"options": {{"source_column": {options["source_column"]}}}}},'
            )
        lines.append("    ],")
    lines.append("}\n")
    lines.append(f'# 空白占位框（无表头可抽，待人工配置）：{empty_header}\n')
    target.write_text("\n".join(lines), encoding="utf-8")
    total = sum(len(v) for v in fields.values())
    print(f"生成 {target.name}：{len(fields)} 张表 / {total} 个字段")
    print(
        "留待人工：矩阵",
        sorted(MATRIX_MANUAL_FORM_NOS),
        "空白框",
        empty_header,
        "无表格",
        sorted(NO_TABLE_FORM_NOS),
    )


if __name__ == "__main__":
    main()
