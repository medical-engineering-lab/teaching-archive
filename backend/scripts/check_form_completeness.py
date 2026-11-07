"""Phase 22.9：表单配置/模板/PDF 完整性门禁（只读，不写库不改文件）。

用法（backend 目录下）::

    python scripts/check_form_completeness.py    # 打印报告；有失败项时退出码 1

对账口径（解释「85 张 vs 81 目录项」，避免假报缺表）：

Phase 188 起口径修正为 **82 = 80 + 2，81 = 80 + 1**：

- **85** = 权威 docx 的编号口径（表1～表85-2，含 79-1/79-2、85-1/85-2 拆分）；
- **82** = docx 物理表格数。按**人工核对过的归属**聚合后是 **80 个「有物理表的表号」**：
  表 19 跨页延续 2 张、表 77 有 #70/#71 两个子表，其余 78 个表号各 1 张；
- **81** = 系统目录项 = **80 个有物理表的表号** + ``39``（附件型逻辑表：源文件只用
  「注：附教学任务书表39」提到它，没有独立物理表，PDF 走合成版式）。

> Phase 188 之前这里写的是「82 → 77 → 81，其中 21-2/39/40/78 无表格」——
> 那是**误判**：21-2、40、78 都有自己的物理表，只是表号写坏了（缺「表」字 /
> 页眉写成「表39」/ 编号挂在段尾），被旧的正则并进了 21-1、38、77。
> 归属真源见 `scripts.form_docx_source.SOURCE_TABLE_BINDINGS` 与 `TITLE_ANOMALIES`。

检查项：目录（表定义/类型/周期）、字段（覆盖/类型合法/零发明选项）、
模板（v1 可抽取或显式豁免）、PDF 映射（每类型有渲染分支）、特殊规则
（矩阵 options、附件字段原文依据、自动计算约定）。
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.models.enums import FormFieldType, FormType  # noqa: E402
from scripts.form_docx_source import (  # noqa: E402
    DEFAULT_SOURCE_DOCX,
    NO_TABLE_FORM_NOS,
    physical_positions,
    validate_physical_ownership,
)
from scripts.seed_forms import (  # noqa: E402
    SEED_FORM_FIELDS,
    catalog_entries,
)

VALID_FORM_TYPES = {e.value for e in FormType}
VALID_FIELD_TYPES = {e.value for e in FormFieldType}
VALID_FREQUENCIES = {"annual", "semester", "on_change", "first", "na"}

# 源文件**没有独立物理表**的目录表（PDF 合成版式豁免；不参与 v1/source-style 模板抽取）。
# Phase 188：只剩 39（附件型逻辑表）。21-2 / 40 / 78 都有自己的物理表，已正常建模板；
# 42/43 是 1×1 **空白框物理表格**（可抽模板保留原版式），也不算无表格。
# 口径唯一真源在 `scripts.form_docx_source.LOGICAL_ONLY_FORMS`，这里只做别名。
NO_TEMPLATE_FORM_NOS = set(NO_TABLE_FORM_NOS)
# Phase 154：表单附件字段已退役；任何表再出现 attachment 字段都算失败。

# 行式表（靠「可见列全部命中表头」填充，不靠 pdf_binding）
ROW_TABLE_TYPES = frozenset({"repeating", "semester_table"})
# 「源表有表格、每个字段都该有落点」的表型
BINDING_REQUIRED_TYPES = frozenset({"doc", "rich", "matrix", "composite"})

#: 「必须有 PDF 落点」的显式豁免（表号 → {字段 key: 原因}）。
#: Phase 208 当前**没有**任何豁免：80 张有物理表的表逐字段都能落到绑定 / footer。
#: 以后确实落不进去的字段必须写在这里并带原因，否则门禁红 —— 不允许悄悄漏。
FIELD_PLACEMENT_EXEMPTIONS: dict[str, dict[str, str]] = {}


@dataclass
class CheckResult:
    """单项检查结果：name + 是否通过 + 明细（失败原因/说明）。"""

    name: str
    passed: bool
    detail: str = ""


@dataclass
class CompletenessReport:
    """完整性门禁报告：sections 为各组检查，notes 为对账说明。"""

    sections: list[tuple[str, list[CheckResult]]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(r.passed for _, rs in self.sections for r in rs)

    @property
    def total(self) -> int:
        return sum(len(rs) for _, rs in self.sections)

    @property
    def failures(self) -> list[CheckResult]:
        return [r for _, rs in self.sections for r in rs if not r.passed]


def check_catalog(entries: list[dict[str, Any]]) -> list[CheckResult]:
    """目录检查：81 项、必填元数据、类型与周期合法。"""
    results: list[CheckResult] = []
    nos = [e["form_no"] for e in entries]
    results.append(
        CheckResult("目录项数量 = 81", len(entries) == 81, f"实际 {len(entries)}")
    )
    results.append(
        CheckResult("表号唯一", len(nos) == len(set(nos)))
    )
    bad_meta = [
        e["form_no"]
        for e in entries
        if not e.get("name") or not e.get("category_code")
    ]
    results.append(
        CheckResult("表名/栏目非空", not bad_meta, f"缺失: {bad_meta}" if bad_meta else "")
    )
    bad_type = [e["form_no"] for e in entries if e.get("form_type") not in VALID_FORM_TYPES]
    results.append(
        CheckResult("表类型合法（6 类）", not bad_type, f"非法: {bad_type}" if bad_type else "")
    )
    bad_freq = [
        e["form_no"] for e in entries if e.get("form_frequency") not in VALID_FREQUENCIES
    ]
    results.append(
        CheckResult("填报周期合法（5 类）", not bad_freq, f"非法: {bad_freq}" if bad_freq else "")
    )
    return results


def check_fields(entries: list[dict[str, Any]]) -> list[CheckResult]:
    """字段检查：81/81 覆盖、键/类型合法、必填纪律、附件字段原文依据。"""
    results: list[CheckResult] = []
    catalog = {e["form_no"] for e in entries}
    covered = {no for no in catalog if SEED_FORM_FIELDS.get(no)}
    missing = sorted(catalog - covered)
    results.append(
        CheckResult(
            "字段覆盖 81/81",
            len(covered) == 81,
            f"覆盖 {len(covered)}/81，缺失: {missing}" if missing else "",
        )
    )
    orphans = sorted(set(SEED_FORM_FIELDS) - catalog)
    results.append(
        CheckResult("无目录外字段配置", not orphans, f"孤儿: {orphans}" if orphans else "")
    )
    bad_type: list[str] = []
    bad_required: list[str] = []
    for no, fields in SEED_FORM_FIELDS.items():
        for spec in fields:
            if spec.get("field_type") not in VALID_FIELD_TYPES:
                bad_type.append(f"{no}:{spec.get('key')}")
            if spec.get("required"):
                bad_required.append(f"{no}:{spec.get('key')}")
    results.append(
        CheckResult("字段类型合法", not bad_type, f"非法: {bad_type}" if bad_type else "")
    )
    # 必填纪律：原表无必填标注 → 一律非必填（完整性由 has_content 兜底）
    results.append(
        CheckResult(
            "必填纪律（required 全 False）",
            not bad_required,
            f"必填: {bad_required}" if bad_required else "",
        )
    )
    attachment_forms = {
        no
        for no, fields in SEED_FORM_FIELDS.items()
        if any(spec.get("field_type") == str(FormFieldType.ATTACHMENT) for spec in fields)
    }
    results.append(
        CheckResult(
            "附件字段已全部退役",
            not attachment_forms,
            f"残留: {sorted(attachment_forms)}" if attachment_forms else "0 张",
        )
    )
    return results


def check_matrix_and_options() -> list[CheckResult]:
    """特殊规则：矩阵 options 完整、auto_compute 约定、select 选项原文语义。"""
    results: list[CheckResult] = []
    bad_matrix: list[str] = []
    bad_auto: list[str] = []
    for no, fields in SEED_FORM_FIELDS.items():
        for spec in fields:
            if spec.get("field_type") != str(FormFieldType.MATRIX):
                continue
            options = spec.get("options") or {}
            if not options.get("columns") or not options.get("rows"):
                bad_matrix.append(f"{no}:{spec.get('key')}")
            elif options.get("auto_compute"):
                cols = [str(c) for c in options["columns"]]
                if not any("合计" in c or "%" in c for c in cols):
                    bad_auto.append(f"{no}:{spec.get('key')}")
    results.append(
        CheckResult("矩阵 options 含 columns/rows", not bad_matrix, f"缺失: {bad_matrix}" if bad_matrix else "")
    )
    results.append(
        CheckResult("auto_compute 表含 合计/% 列", not bad_auto, f"异常: {bad_auto}" if bad_auto else "")
    )
    return results


def check_templates_and_pdf(entries: list[dict[str, Any]]) -> list[CheckResult]:
    """模板与 PDF 映射：v1 可抽取覆盖、无表格豁免、每类型有渲染分支。"""
    results: list[CheckResult] = []
    positions = physical_positions(DEFAULT_SOURCE_DOCX)
    catalog = {e["form_no"] for e in entries}

    # Phase 188：归属唯一性 —— 每张物理表恰好归属一个表号，逻辑表必须写明原因。
    # 这条比「零孤儿」更强：孤儿只查「没人要」，查不出「两个表号抢同一张表」。
    ownership = validate_physical_ownership(DEFAULT_SOURCE_DOCX)
    results.append(
        CheckResult(
            "物理表归属唯一（每张恰好一次）",
            ownership.ok,
            "；".join(ownership.problems) if ownership.problems else ownership.describe(),
        )
    )

    orphans = sorted(set(positions) - catalog)
    results.append(
        CheckResult(
            "docx 物理表格零孤儿（全部归属目录表号）",
            not orphans,
            f"孤儿: {orphans}" if orphans else f"{sum(len(v) for v in positions.values())} 个物理表格",
        )
    )

    # 模板：有表格结构的表号 → v1 模板可抽取；无表格 → 显式豁免（合成版式）
    with_table = set(positions)
    expected_no_template = NO_TEMPLATE_FORM_NOS
    actual_no_template = catalog - with_table
    results.append(
        CheckResult(
            "无表格表与豁免清单一致",
            actual_no_template == expected_no_template,
            f"差异: {sorted(actual_no_template ^ expected_no_template)}"
            if actual_no_template != expected_no_template
            else f"豁免 {len(expected_no_template)} 张（合成版式）",
        )
    )
    results.append(
        CheckResult(
            "v1 模板可抽取覆盖",
            len(with_table) == 80,
            f"实际 {len(with_table)} 张（82 物理表格聚合，含 42/43 空白框）",
        )
    )

    # PDF 映射：每个 form_type 都有渲染分支（row_table / matrix / flat+多区块 / attachment 提示）
    renderable = {"repeating", "semester_table", "matrix", "doc", "rich", "composite"}
    used_types = {e["form_type"] for e in entries}
    results.append(
        CheckResult(
            "全部表类型有 PDF 渲染分支",
            used_types <= renderable,
            f"无分支: {sorted(used_types - renderable)}" if used_types - renderable else "",
        )
    )
    return results


def fields_by_form() -> dict[str, list[dict[str, Any]]]:
    """种子字段 + v2 样板字段（新实例用的就是 v2，审计必须按它核对）。"""
    from app.services.form_field_layout import V2_FIELD_SETS, V2_FORM_NOS

    return {**SEED_FORM_FIELDS, **{form_no: V2_FIELD_SETS[form_no] for form_no in V2_FORM_NOS}}


def check_pdf_bindings(entries: list[dict[str, Any]]) -> list[CheckResult]:
    """**逐字段**检查 PDF 落点（Phase 208 收紧）。

    旧判据是「这张表至少有一个 `pdf_binding`」。表 77 就是这么漏的：`plan` 有一个
    （而且位置是错的）绑定 → 整张表判定过关，可 `books` / `periodicals` 两个真正
    要打印的矩阵一格都没配，数字全丢。

    现在每个**可见**字段都必须命中下列之一，否则该表失败：

    - `pdf_binding`（v2 模板的 `{{field:key}}` 占位符同样要求配置了绑定，见方案 §3.3）；
    - `layout_options.footer.fields` 明确声明（表 26/28 的记录人 / 记录日期写在文末）；
    - `FIELD_PLACEMENT_EXEMPTIONS` 里带原因的显式豁免（当前为空）。

    行式表（`repeating` / `semester_table`）不靠绑定，由 `check_row_table_headers` 守。
    """
    from app.services.form_field_layout import (
        V2_LAYOUT_OPTIONS,
        has_pdf_binding,
    )

    catalog_fields = fields_by_form()
    problems: list[str] = []
    checked_forms = 0
    checked_fields = 0
    for entry in entries:
        form_no = entry["form_no"]
        if form_no in NO_TABLE_FORM_NOS:
            # 表 39 没有物理表 → 只能合成版式，是口径内的预期行为（见文件头对账说明）
            continue
        if entry["form_type"] not in BINDING_REQUIRED_TYPES:
            continue
        checked_forms += 1
        footer_spec = (V2_LAYOUT_OPTIONS.get(form_no) or {}).get("footer") or {}
        footer_keys = set(footer_spec.get("fields") or [])
        exempt = FIELD_PLACEMENT_EXEMPTIONS.get(form_no) or {}
        for spec in catalog_fields.get(form_no) or []:
            options = spec.get("options") or {}
            if options.get("pdf_hide"):
                continue
            checked_fields += 1
            key = str(spec.get("key") or "")
            if has_pdf_binding(options) or key in footer_keys or key in exempt:
                continue
            problems.append(f"{form_no}:{key}")
    return [
        CheckResult(
            "每个可见字段都有 PDF 落点（绑定 / footer / 带原因豁免）",
            not problems,
            f"缺落点: {problems}" if problems else f"{checked_forms} 张表 / {checked_fields} 个字段",
        )
    ]


def check_row_table_headers(entries: list[dict[str, Any]]) -> list[CheckResult]:
    """行式表：**所有可见列**都必须能在自己的模板里匹配到真实表头（Phase 208）。

    为什么必须是「所有」：`fill_template` 以前只要有 2 列命中就认为匹配成功，
    表 21-2（4 个可见列里只有「起止时间」对得上）因此把数据写进了错位的列。
    这条检查与渲染器共用 `locate_template_header` / `pdf_columns_of_specs`，同一口径。
    """
    from app.services.form_pdf_service import locate_template_header, pdf_columns_of_specs
    from scripts.form_docx_source import DEFAULT_SOURCE_DOCX, physical_positions

    if not DEFAULT_SOURCE_DOCX.exists():
        return [
            CheckResult(
                "行式表表头全覆盖",
                True,
                f"源 docx 不存在（{DEFAULT_SOURCE_DOCX}），本机跳过",
            )
        ]

    from docx import Document

    positions = physical_positions(DEFAULT_SOURCE_DOCX)
    source = Document(str(DEFAULT_SOURCE_DOCX))
    catalog_fields = fields_by_form()
    results: list[CheckResult] = []
    for entry in entries:
        form_no = entry["form_no"]
        if entry["form_type"] not in ROW_TABLE_TYPES or form_no in NO_TABLE_FORM_NOS:
            continue
        columns = pdf_columns_of_specs(catalog_fields.get(form_no) or [])
        if not columns:
            results.append(CheckResult(f"表{form_no} 表头覆盖", False, "没有可见列"))
            continue
        labels = [str(column["label"]).replace(" ", "") for column in columns]
        labels = [label.replace("\u3000", "") for label in labels]

        class _Tables:
            """只提供 `.tables` 的视图 —— `locate_template_header` 只用到这一个属性。"""

            tables = [source.tables[position] for position in positions.get(form_no, [])]

        _table, _row, _matched, score = locate_template_header(_Tables(), labels)
        missing = score < len(labels)
        results.append(
            CheckResult(
                f"表{form_no} 表头覆盖 {len(labels)} 列",
                not missing,
                f"只命中 {score}/{len(labels)} 列" if missing else "",
            )
        )
    return results


def run_checks() -> CompletenessReport:
    """执行全部完整性检查，返回结构化报告。"""
    entries = catalog_entries()
    report = CompletenessReport()
    report.sections.append(("目录", check_catalog(entries)))
    report.sections.append(("字段", check_fields(entries)))
    report.sections.append(("特殊规则", check_matrix_and_options()))
    report.sections.append(("模板与PDF", check_templates_and_pdf(entries)))
    report.sections.append(("PDF绑定", check_pdf_bindings(entries)))
    report.sections.append(("行式表表头", check_row_table_headers(entries)))

    # 85 vs 81 对账说明（不是失败项，是口径解释）
    positions = physical_positions(DEFAULT_SOURCE_DOCX)
    multi = {k: len(v) for k, v in positions.items() if len(v) > 1}
    report.notes.extend(
        [
            "对账口径：85（原文编号）→ 82（docx 物理表格）→ 80（有物理表的表号）→ 81（系统目录项）。",
            f"多物理表格表号：{multi}（82 张物理表按归属聚合后 80 个表号）。",
            "81 = 80（有物理表，含 42/43 空白框）+ 39（附件型逻辑表，无独立物理表，合成版式）。",
            "21-2 / 40 / 78 已各自独立建模板（源文件表号写坏，归属见 SOURCE_TABLE_BINDINGS）。",
        ]
    )
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="表单配置完整性门禁（Phase 22.9）")
    parser.parse_args()
    report = run_checks()
    for title, results in report.sections:
        print(f"\n== {title} ==")
        for r in results:
            mark = "PASS" if r.passed else "FAIL"
            detail = f"  [{r.detail}]" if r.detail else ""
            print(f"  [{mark}] {r.name}{detail}")
    print("\n== 对账说明 ==")
    for note in report.notes:
        print(f"  - {note}")
    if report.passed:
        print(f"\n完整性门禁：全部通过（{report.total} 项）")
        return 0
    print(f"\n完整性门禁：{len(report.failures)}/{report.total} 项失败")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
