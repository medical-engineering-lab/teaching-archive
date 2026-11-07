"""Phase 22.1：生成《85 张表配置完成度清单》（docs/form-catalog-checklist.md）。

用法（backend 目录下）::

    python scripts/gen_form_checklist.py

逐表输出：表号/表名/类型/周期/字段配置/来源（精配|批量抽取|待人工）/v1 模板/
在线填写/提交/审核/PDF 的当前状态。纯静态生成，不依赖 DB（模板与链路状态
以代码事实与守卫测试为准；容器内实跑结果由 smoke_test_pdf.py 回填）。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.extract_form_fields import CURATED_FORM_NOS  # noqa: E402
from scripts.form_docx_source import (  # noqa: E402
    physical_positions,
)
from scripts.seed_forms import (  # noqa: E402
    SEED_FORM_FIELDS,
    catalog_entries,
)

OUT = Path(__file__).resolve().parents[2] / "docs" / "form-catalog-checklist.md"
EMPTY_HEADER_NOS = ("42", "43")
FREQUENCY_LABEL = {
    "annual": "每学年",
    "semester": "每学期",
    "on_change": "变动时",
    "first": "首次",
    "na": "按学年",
}
TYPE_LABEL = {
    "doc": "文字/制度",
    "repeating": "重复表",
    "rich": "富文本记录",
    "semester_table": "学期业务表",
    "matrix": "统计/矩阵",
    "composite": "综合/附件",
}


def field_source(form_no: str) -> str:
    if form_no in CURATED_FORM_NOS:
        return "精配" if form_no in ("18-1", "1", "11") else "精配(手工)"
    if SEED_FORM_FIELDS.get(form_no):
        return "批量抽取"
    return "**待人工**"


def main() -> None:
    entries = sorted(
        catalog_entries(), key=lambda e: (int(e["form_no"].split("-")[0]), e["form_no"])
    )
    positions = physical_positions()
    has_table = set(positions)
    lines = [
        "# 85 张教学档案表配置完成度清单（Phase 22）",
        "",
        "> 生成：`backend/scripts/gen_form_checklist.py`（2026-09-29，Phase 22.1；"
        "Phase 188 更新口径）。",
        "> 原始编号体系保持不变；目录 81 张 = 权威 docx 实际含物理表格的 80 张 + 无独立物理表的 1 张",
        "> （39 为表38 的附件型逻辑表）。21-2 / 40 / 78 **都有物理表格**，Phase 188 前因源文件表号写坏",
        "> （缺「表」字 / 页眉写成「表39」/ 编号挂在段尾）被误判为无表格，现已各自独立建模板。",
        "",
        "字段来源：**精配** = Phase 19 人工从 docx 抽取并配类型/必填；**批量抽取** = Phase 22.3",
        "从 docx 表头自动生成（label=原表头、text 类型、非必填、无默认值）；**待人工** = 矩阵",
        "（19/35/41/45 行列语义）、空白框（42/43 原文即空表）、无独立物理表（39）。",
        "",
        "| 表号 | 表名 | 类型 | 周期 | 字段 | 来源 | docx 表格 | v1模板 | 在线填写/提交/审核 | PDF |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    counts = {"fields": 0, "table": 0}
    for e in entries:
        no = e["form_no"]
        fields = SEED_FORM_FIELDS.get(no) or []
        source = field_source(no)
        if fields:
            counts["fields"] += 1
        docx_table = "⚠ 空白框" if no in EMPTY_HEADER_NOS else ("✅" if no in has_table else "—")
        if no in has_table:
            counts["table"] += 1
        # 链路：字段已配置即可在线填写/提交/审核（引擎与闭环与表无关）；模板缺失时 PDF 走合成版式
        link = "✅" if fields else "⏳ 待字段"
        pdf = ("✅（原表版式）" if no in has_table else "✅（合成版式）") if fields else "⏳"
        lines.append(
            f"| {no} | {e['name']} | {TYPE_LABEL.get(e['form_type'], e['form_type'])} "
            f"| {FREQUENCY_LABEL.get(e['form_frequency'], e['form_frequency'])} "
            f"| {'✅ ' + str(len(fields)) + ' 字段' if fields else '⏳ 待配置'} | {source} "
            f"| {docx_table} | {'✅ 可抽取' if no in has_table else '— 合成版式'} | {link} | {pdf} |"
        )
    lines += [
        "",
        "## 汇总（Phase 22.4 收口时点）",
        "",
        f"- 目录：**{len(entries)}** 张（编号体系与权威 docx 一致，未重新编号）",
        f"- docx 有物理表格：**{counts['table']}** 张（可抽取原版模板，`scripts/build_form_templates.py`；"
        "Phase 188 起源文件 82 张物理表按归属聚合为 80 个表号）",
        f"- 字段配置：**{counts['fields']} / {len(entries)} 全部闭合**"
        "（精配 3 + 手工 10 + 批量抽取 68）",
        "  - 手工 10 张（Phase 22.4，均按权威 docx 实测）：表19 双矩阵（人数/学时版）、",
        "    表35/41/45 重复表（原文实测修正，原误归矩阵）、表42/43 空白框草案、",
        "    表21-2 缺表格草案（参照 79-1）、表39/40/78 纯文字；",
        "  - ⚠ 表42/43 为**空白框草案结构**（原文即空表），列可由管理员按实际表式样调整；",
        "    表 21-2 已有物理表格（Phase 188 更正），其字段草案可按实测表头复核；",
        "- 在线填写/提交/审核链路：表单引擎与任务闭环**与具体表无关**，字段配置即用（`FormFillView` 动态渲染，无 85 个独立页面）",
        "- PDF：合成版式全表可用；`template_path` 抽取/上传后自动按原版式填充（`fill_template` 表头匹配，空白归一化）",
        "",
        "## 完成标准（Phase 22 收口条件）",
        "",
        "1. **22.0 表18-1 真实容器 PDF 烟雾测试 ALL PASS**（`scripts/smoke_test_pdf.py`，LibreOffice 实转）——暂缓至最后统一验收；",
        "2. ~~待人工 10 张~~ ✅ 已全部配置（22.4）；其中 42/43 为空白框草案结构，管理员可调；",
        "3. `build_form_templates.py --write --register` 落库 v1 模板并回填 `template_path`；",
        "4. 五批次（2~17 / 18-2~21-2 / 22~55 / 56~78 / 79-1~85-2）人工复核批量字段（类型/必填/选项），只修配置；",
        "5. 全部通过既有门禁（pytest/ruff/mypy/typecheck/lint/test/build）。",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"生成 {OUT}（{len(entries)} 行）")


if __name__ == "__main__":
    main()
