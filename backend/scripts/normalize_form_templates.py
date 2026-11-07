"""把全部表单模板重做一遍并落对象（Phase 174 宋体版 / Phase 185 原表样式版）。

用法（backend 目录下）::

    python scripts/normalize_form_templates.py                    # dry-run：逐表建模板 + 字体审计
    python scripts/normalize_form_templates.py --write            # 写入存储（默认 target=simsun）
    python scripts/normalize_form_templates.py --write --register  # 再把生效版本 template_path 指过去（需 DB）

    # Phase 185：原表样式模板（表号行+标题段、楷体、表头 tblHeader）
    python scripts/normalize_form_templates.py --target source-style                # dry-run
    python scripts/normalize_form_templates.py --target source-style --write       # form-templates/{表号}/source-style/
    python scripts/normalize_form_templates.py --target source-style --write --register

设计要点
--------
1. **新对象、不覆盖旧对象**。v1 的 `form-templates/{表号}/v1/template.docx` 是历史归档件
   的版式凭据（Phase 17 铁律），宋体模板另存到 `form-templates/{表号}/simsun/template.docx`，
   只把**当前生效版本**（`status=1` 且 `version_no` 最大）的 `template_path` 指过来 ——
   旧 PDF 引用的旧对象仍在，历史可复现。
2. **生成期就是宋体**。模板由 `build_template_docx` / `build_template_v2_docx` 产出，
   两者内部已调 `normalize_document_fonts`；本脚本再审计一遍，不合格直接判失败。
3. **版面一并审计（Phase 176）**。除字体外还断言「页尺寸/边距 = 源 section」
   「没有超过安全高度的固定行高」，否则模板会打得开、PDF 也出得来，只是标题单独占一页。
4. **离线可跑**。不带 `--write` 时只读权威 docx、在内存里建模板并审计，不需要 DB / 存储 ——
   这是本机（无 DB、无 LibreOffice）唯一能做的全量验证。
"""

from __future__ import annotations

import argparse
import asyncio
import io
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402
from docx.oxml.ns import qn  # noqa: E402

from app.services import docx_font  # noqa: E402
from app.services.form_field_layout import (  # noqa: E402
    V2_FORM_NOS,
    simsun_template_object_key,
    source_style_template_object_key,
)
from app.services.form_template_layout import (  # noqa: E402
    DEFAULT_RESERVE_INCHES,
    SOURCE_STYLE_RESERVE_INCHES,
    available_height,
    available_width,
    grid_width,
    layout_of,
    oversized_fixed_rows,
    row_height_of,
    row_height_rule_of,
    table_height_total,
    table_section_indexes,
)
from scripts.build_form_template_v2 import build_template_v2_docx  # noqa: E402
from scripts.build_form_templates import build_template_docx, plan  # noqa: E402
from scripts.form_docx_source import DEFAULT_SOURCE_DOCX  # noqa: E402


def build_simsun_template(source: Path, form_no: str, name: str, positions: list[int]) -> bytes:
    """纯函数：按表号产出模板字节（v2 样板表走带占位符的 v2 构建器）。

    名字沿自 Phase 174（正文统一宋体）；Phase 185 起标题段按源表用楷体，
    `--target` 只决定**写到哪个对象键**，不改变这里生成的内容 ——
    两种 target 结果相同，保留 target 的意义是**不覆盖** Phase 174 已落地的
    `simsun/` 对象（历史归档件仍要能复现）。
    """
    if form_no in V2_FORM_NOS:
        return build_template_v2_docx(source, form_no)
    return build_template_docx(source, positions, form_no, name)


def audit_template_bytes(data: bytes) -> list[str]:
    """模板字节 → 问题清单（逐 run 四件套 + 外来字体扫描，空 = 合格）。"""
    problems = docx_font.audit_document_fonts(Document(io.BytesIO(data)))
    problems.extend(f"外来字体：{token}" for token in docx_font.foreign_fonts_in_docx(data))
    return problems


def audit_template_layout(
    data: bytes,
    source: Path,
    positions: list[int],
    *,
    form_no: str | None = None,
    reserve_in: float = DEFAULT_RESERVE_INCHES,
) -> list[str]:
    """模板字节 → **版面**问题清单（空 = 合格）。

    Phase 176 起与 `audit_template_bytes` 同一节奏 —— 生成完立刻断言，
    不合格就整批不写。这几类问题都是**静默**的（docx 打得开、PDF 也生成得出来，
    只是打印出来标题单独一页 / 表格出纸），所以必须由脚本点出来：

    1. 模板的 section 页尺寸/边距必须与**源 docx 该表所属 section** 一致
       （历史 bug：`Document()` 的 Letter 默认值盖掉了 A4）；
    2. clamp 之后不应再有超过安全高度的固定行高；
    3. **表格宽度**（含 `tblInd`）不得超出页面可用宽度；
    4. 模板里不得留 `w:pageBreakBefore`（标题被强制分页 = 标题孤页）；
    5. Phase 177 新增：**有手工清单**的表，物理表格**合计高度**必须装进一页 ——
       表 38（曾是 2 张表 17.9in）、表 77（曾是 3 张 11.2in）单行都不超高，只有合计才看得出来。
       Phase 188 修正表号归属后，38/40/78 各自都只是**单行** 9.0–9.11in 超高，77 只剩 2.1in；
       这条判据保留，因为它对「源文件再变」仍是唯一的保护网。
       无清单的表（如 21-1/21-2 的 20 行明细）天然就该跨页，不做这条断言。

    `reserve_in` 是标题/落款在版心内预留的高度：Phase 185 的模板多了一行「表号行」，
    预算按 `SOURCE_STYLE_RESERVE_INCHES`（1.05in）算；老模板仍用 0.75in。
    """
    if not positions:
        return []
    doc = Document(io.BytesIO(data))
    src = Document(str(source))
    indexes = table_section_indexes(src)
    first = positions[0]
    expected_index = indexes[first] if first < len(indexes) else 0
    src_sections = list(src.sections)
    if not src_sections or not doc.sections:
        return []
    src_section = src_sections[min(expected_index, len(src_sections) - 1)]
    out_section = doc.sections[0]

    problems: list[str] = []
    for attribute in (
        "page_width",
        "page_height",
        "top_margin",
        "bottom_margin",
        "left_margin",
        "right_margin",
    ):
        got = getattr(out_section, attribute, None)
        want = getattr(src_section, attribute, None)
        if got is None or want is None:
            continue
        if abs(got.twips - want.twips) > 1:
            problems.append(f"页面设置不一致：{attribute} {got.inches:.2f}in ≠ 源 {want.inches:.2f}in")

    for index, table in enumerate(doc.tables):
        oversized = oversized_fixed_rows(table, section=out_section)
        if oversized:
            problems.append(
                f"表格{index} 仍有超高固定行高：{', '.join(f'{value:.2f}in' for value in oversized)}"
            )
        width = grid_width(table)
        limit = available_width(out_section, table)
        if width > limit + 0.002:
            problems.append(f"表格{index} 宽 {width:.3f}in 超出可用 {limit:.3f}in（会出纸）")

    breaks = sum(
        1
        for ppr in doc.element.body.iter(qn("w:pPr"))
        if ppr.find(qn("w:pageBreakBefore")) is not None
    )
    if breaks:
        problems.append(f"存在 {breaks} 处强制分页（w:pageBreakBefore）")

    if layout_of(form_no) is not None:
        budget = available_height(out_section) - reserve_in
        total = table_height_total(doc.tables)
        if total > budget + 0.02:
            problems.append(
                f"表格合计高 {total:.3f}in 超过单页预算 {budget:.3f}in（标题/落款会另起一页）"
            )
    return problems


def describe_template(data: bytes, source: Path, form_no: str, positions: list[int]) -> str:
    """dry-run 的一行摘要：纸张 / 节 / 每张表的行高与宽度 / 分页属性。

    目的很朴素 —— 80 张表一口气跑完时，出问题要能**一眼看出是哪一行**，
    而不是只知道「表 38 不合格」。
    """
    doc = Document(io.BytesIO(data))
    src = Document(str(source))
    indexes = table_section_indexes(src)
    sec_index = indexes[positions[0]] if positions and positions[0] < len(indexes) else 0
    section = doc.sections[0]
    # `WD_ORIENT` 是 IntEnum，`str()` 不一定给出枚举名 —— 直接比整数值（LANDSCAPE=1）
    try:
        landscape = int(section.orientation) == 1
    except (TypeError, ValueError):
        landscape = False
    bits = [
        f"{'横' if landscape else '纵'}A4 "
        f"{section.page_width.inches:.2f}×{section.page_height.inches:.2f} 节{sec_index}"
    ]
    for index, table in enumerate(doc.tables):
        heights = [
            f"{row_index}={height:.3f}{'(exact!)' if rule == 'exact' else ''}"
            for row_index, row in enumerate(table.rows)
            if (height := row_height_of(row)) is not None
            for rule in (row_height_rule_of(row),)
        ]
        if len(heights) > 6:
            heights = [f"{len(table.rows)}行 合计{table_height_total([table]):.3f}"]
        src_width = grid_width(src.tables[positions[index]]) if index < len(positions) else 0.0
        now_width = grid_width(table)
        width_bit = (
            f"宽 {src_width:.3f}→{now_width:.3f}"
            if abs(src_width - now_width) > 0.001
            else f"宽 {now_width:.3f}"
        )
        bits.append(f"表{index}: 行高 {'/'.join(heights) or '自动'} | {width_bit}")
    return " | ".join(bits)


#: 分批跑（方案要求：不许一次性 80 张；每批结束看内存与日志）。
#: `samples` 是五张样板表，先确认这五张通过再往下走。
#: Phase 188：与 `TABLE_LAYOUTS` 的 25 张高风险表保持同集 —— 移出 77（已不再是高风险），
#: 补入 40、78（各自独立成表、单行 9.0–9.11in 超高）。
BATCHES: dict[str, list[str]] = {
    "samples": ["1", "23", "24", "26", "28"],
    "boxes": ["13", "16", "22", "25", "27", "29", "30", "31", "33", "36", "38"],
    "rest": ["40", "42", "43", "44", "46", "51", "55", "78", "84"],
}


def _select_jobs(
    jobs: list[tuple[str, str, list[int]]], forms: str | None, batch: str | None
) -> list[tuple[str, str, list[int]]]:
    """按 `--forms` / `--batch` 过滤（两者可叠加，先并集）。"""
    wanted: set[str] = set()
    if forms:
        wanted |= {item.strip() for item in forms.split(",") if item.strip()}
    if batch:
        wanted |= set(BATCHES[batch])
    if not wanted:
        return jobs
    picked = [job for job in jobs if job[0] in wanted]
    missing = wanted - {job[0] for job in picked}
    if missing:
        print(f"  [WARN] 这些表不在抽取计划里，已忽略：{', '.join(sorted(missing))}")
    return picked


def main() -> None:
    parser = argparse.ArgumentParser(description="生成宋体模板（Phase 174/177）")
    parser.add_argument("--write", action="store_true", help="写入存储（默认 dry-run）")
    parser.add_argument("--register", action="store_true", help="回填生效版本 template_path（需 DB）")
    parser.add_argument("--source", default=None, help="权威 85 表 docx 路径")
    parser.add_argument("--forms", default=None, help="只跑这些表号（逗号分隔，如 1,23,77）")
    parser.add_argument(
        "--batch",
        default=None,
        choices=sorted(BATCHES),
        help="按批次跑：samples=样板五张 / boxes=单框类 / rest=剩余（含 77、84）",
    )
    parser.add_argument(
        "--target",
        default="simsun",
        choices=("simsun", "source-style"),
        help=(
            "写哪个对象：simsun=Phase174 宋体版（form-templates/{表号}/simsun/）；"
            "source-style=Phase185 原表样式版（form-templates/{表号}/source-style/，不覆盖 simsun）"
        ),
    )
    args = parser.parse_args()

    is_source_style = args.target == "source-style"
    object_key = (
        source_style_template_object_key if is_source_style else simsun_template_object_key
    )
    reserve_in = SOURCE_STYLE_RESERVE_INCHES if is_source_style else DEFAULT_RESERVE_INCHES

    source = Path(
        args.source or os.environ.get("TAMS_FORM_DOCX") or str(DEFAULT_SOURCE_DOCX)
    )
    if not source.exists():
        raise SystemExit(f"找不到权威 docx：{source}（用 --source 指定或设 TAMS_FORM_DOCX）")

    jobs = _select_jobs(plan(source), args.forms, args.batch)
    print(f"模板计划：{len(jobs)} 张表（target={args.target}，源文件只读：{source}）")

    built: list[tuple[str, bytes, str]] = []
    failures: list[tuple[str, list[str]]] = []
    for form_no, name, positions in jobs:
        try:
            data = build_simsun_template(source, form_no, name, positions)
        except ValueError as error:  # 源里没有物理表格的表
            failures.append((form_no, [str(error)]))
            continue
        problems = audit_template_bytes(data)
        problems.extend(
            audit_template_layout(
                data, source, positions, form_no=form_no, reserve_in=reserve_in
            )
        )
        summary = describe_template(data, source, form_no, positions)
        if problems:
            failures.append((form_no, problems[:5]))
            print(f"  [FAIL] 表{form_no} {name}: {summary}")
        else:
            print(f"  [ OK ] 表{form_no} {name}: {summary}")
        built.append((form_no, data, summary))

    print(f"已生成 {len(built)} 份，字体/版面不合格 {len(failures)} 份")
    for form_no, problems in failures:
        print(f"  [FAIL] 表{form_no}: {problems}")
    if failures:
        raise SystemExit("存在字体或版面不合格的模板，未写入任何对象（先修再跑）")

    if not args.write:
        print("dry-run 结束（仅在内存中构建并审计）。加 --write 写入存储。")
        return

    from app.core.storage_drivers import get_storage_driver

    driver = get_storage_driver()
    with tempfile.TemporaryDirectory(prefix=f"tams-tpl-{args.target}-") as tmp:
        for form_no, data, _summary in built:
            path = Path(tmp) / f"template-{form_no}.docx"
            path.write_bytes(data)
            driver.put_stream(path, object_key(form_no))
    print(f"已写入 {len(built)} 个模板对象（{object_key('<表号>')}）")

    if args.register:
        asyncio.run(
            register_active_versions([form_no for form_no, _data, _s in built], object_key=object_key)
        )
    else:
        print("未回填数据库（--register 可把生效版本 template_path 指过去）。")


async def register_active_versions(
    form_nos: list[str], *, object_key: Callable[[str], str] | None = None
) -> None:
    """把每张表**当前生效版本**的 template_path 指向目标模板对象。"""
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.form import ArchiveForm, ArchiveFormVersion

    key_of = object_key or simsun_template_object_key

    factory = get_session_factory()
    async with factory() as session:
        forms = {
            row.form_no: row
            for row in (
                await session.execute(select(ArchiveForm).where(ArchiveForm.form_no.in_(form_nos)))
            ).scalars()
        }
        updated = 0
        for form_no in form_nos:
            form = forms.get(form_no)
            if form is None:
                continue
            version = (
                await session.execute(
                    select(ArchiveFormVersion)
                    .where(
                        ArchiveFormVersion.form_id == form.id,
                        ArchiveFormVersion.status == 1,
                    )
                    .order_by(ArchiveFormVersion.version_no.desc())
                )
            ).scalars().first()
            if version is None:
                continue
            version.template_path = key_of(form_no)
            updated += 1
        await session.commit()
    print(f"已回填 {updated} 个生效版本的 template_path。")


if __name__ == "__main__":
    main()
