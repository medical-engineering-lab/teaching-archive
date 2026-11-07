"""Phase 22.5：把权威 85 表 docx 逐表抽取为独立 v1 模板，纳入模板库。

用法（backend 目录下）::

    python scripts/build_form_templates.py             # dry-run：只打印抽取计划
    python scripts/build_form_templates.py --write     # 写入 StorageDriver（form-templates/...）
    python scripts/build_form_templates.py --write --register   # 同时回填 archive_form_version.template_path

- 每张表生成独立 docx：**表号行 + 标题段（按源表样式）** + 该表全部物理表格（含跨页延续，
  **原版式不动**）；
- 原始 85 表 docx 只读，永不修改；模板修改=新版本，旧版本不覆盖（Phase 17 铁律）；
- **Phase 188**：物理表归属以 `scripts.form_docx_source.physical_positions()` 为准，
  82 张物理表 → **80 个表号各建一份模板**（表 77 占 #70、#71 两张，其余各一张）；
  只有 **39**（附件型逻辑表，源文件没有独立物理表）不建模板，PDF 走合成版式回退。
  （旧版本把 21-2/40/78 判成「无表格表」，是因为它们的表号写坏了 —— 见 `TITLE_ANOMALIES`。）
  42/43 的 1×1 空白框**是物理表格**，正常生成模板（保留原空白框版式）。

Phase 185：标题不再合成 `表N 表名`，改为按**源表结构**写两段 ——
表号行（`TamsSourceLabel`）+ 标题段（`TamsSourceTitle`，逐 run 还原楷体/黑体与字号），
并把表头行标成 `w:tblHeader`。样式清单来自 `scripts/source_template_style.py` 的提取结果。
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document  # noqa: E402

from scripts.form_docx_source import (  # noqa: E402
    DEFAULT_SOURCE_DOCX,
    assert_physical_ownership,
    physical_positions,
)
from scripts.seed_forms import catalog_entries  # noqa: E402

TEMPLATE_OBJECT_PREFIX = "form-templates"


def build_template_docx(source: Path, positions: list[int], form_no: str, name: str) -> bytes:
    """抽取一张表的模板：表号行 + 标题段（源表样式）+ 该表全部物理表格（deepcopy）。

    Phase 174：**这一步就把字体压成宋体**。模板是 PDF 的骨架，骨架里残留
    等线 / Noto / Calibri 的话，运行时再补也补不回版式里那些看不见的
    `w:rPr`（例如空单元格的段落标记）。

    Phase 176：`Document()` 默认是 Letter + 1in 边距，而源 docx 是 A4。
    复制完表格后立刻 `prepare_template_layout` —— 套上源 section 的页面设置，
    并把写死到超过可用高度的行高（源表里 25 行 7.38–9.12in）收紧到安全值，
    否则「标题 + 超大行 + 落款」必然翻页，标题会独自占一页。

    Phase 185：标题按源表还原（表号行 + 标题段两段、楷体逐 run、表头行打 `tblHeader`）；
    因为多出一行表号，页面预算的 `reserve_in` 同步加大（见 `SOURCE_STYLE_RESERVE_INCHES`）。
    """
    import io

    from app.services import docx_font
    from app.services.form_template_layout import (
        SOURCE_STYLE_RESERVE_INCHES,
        append_before_section_properties,
        prepare_template_layout,
    )
    from scripts.source_template_style import apply_source_header_rows, apply_source_title

    src = Document(str(source))
    out = Document()
    # 没有源表样式的表（理论上只剩 39 这种逻辑表，它本来就不建模板）退回合成标题
    if not apply_source_title(out, form_no):
        out.add_paragraph(f"表{form_no} {name}")
    for pos in positions:
        element = copy.deepcopy(src.tables[pos]._element)  # noqa: SLF001
        append_before_section_properties(out, element)
    # 表头打标要在 normalize 之前：normalize 靠这个标记决定「宋体 + TNR」而不是 SimSun
    apply_source_header_rows(out, form_no)
    prepare_template_layout(
        out, src, positions, form_no=form_no, reserve_in=SOURCE_STYLE_RESERVE_INCHES
    )
    docx_font.normalize_document_fonts(out)
    stream = io.BytesIO()
    out.save(stream)
    return stream.getvalue()


def template_object_key(form_no: str) -> str:
    return f"{TEMPLATE_OBJECT_PREFIX}/{form_no}/v1/template.docx"


def plan(source: Path) -> list[tuple[str, str, list[int]]]:
    """(表号, 表名, 物理表格序号) 抽取计划 —— 只含有物理表格的目录表。

    Phase 188 起恒为 **80 条**（82 张物理表），缺的只有逻辑表 39；
    条数不再靠常数断言，而是由 `physical_positions()` 的归属结果直接推出来。
    """
    positions = physical_positions(source)
    name_of = {e["form_no"]: e["name"] for e in catalog_entries()}
    out: list[tuple[str, str, list[int]]] = []
    for form_no, pos_list in sorted(
        positions.items(), key=lambda kv: (int(kv[0].split("-")[0]), kv[0])
    ):
        if form_no not in name_of:
            continue
        out.append((form_no, name_of[form_no], pos_list))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="85 表模板库抽取")
    parser.add_argument("--write", action="store_true", help="写入存储（默认 dry-run）")
    parser.add_argument(
        "--register", action="store_true", help="回填 version.template_path（需 DB）"
    )
    parser.add_argument(
        "--source",
        default=None,
        help="权威 85 表 docx 路径（缺省取 TAMS_FORM_DOCX 环境变量，再缺省用本机基准路径）",
    )
    args = parser.parse_args()

    import os

    source = Path(
        args.source
        or os.environ.get("TAMS_FORM_DOCX")
        or str(DEFAULT_SOURCE_DOCX)
    )
    if not source.exists():
        raise SystemExit(f"找不到权威 docx：{source}（用 --source 指定或设 TAMS_FORM_DOCX）")

    # Phase 188 启动闸门：先确认 82 张物理表各有唯一归属，否则宁可整批不跑 ——
    # 归属错一位，生成的就是「夹带别人表格」的模板，打印出来才发现。
    report = assert_physical_ownership(source)
    print(f"物理表归属校验通过：{report.describe()}")

    jobs = plan(source)
    print(f"抽取计划：{len(jobs)} 张表（源文件只读：{source}）")

    if not args.write:
        for form_no, name, pos_list in jobs:
            print(f"  表{form_no} {name} <- 物理表格 {pos_list}")
        print("dry-run 结束；加 --write 实际写入，--register 回填数据库。")
        return

    from app.core.storage_drivers import get_storage_driver

    driver = get_storage_driver()
    written = 0
    for form_no, name, pos_list in jobs:
        data = build_template_docx(source, pos_list, form_no, name)
        with tempfile.TemporaryDirectory(prefix="tams-tpl-") as tmp:
            path = Path(tmp) / "template.docx"
            path.write_bytes(data)
            driver.put_stream(path, template_object_key(form_no))
        written += 1
    print(f"已写入 {written} 个模板对象（{TEMPLATE_OBJECT_PREFIX}/{{表号}}/v1/template.docx）")

    if args.register:
        asyncio.run(register_template_paths([form_no for form_no, _, _ in jobs]))
    else:
        print("未回填数据库（--register 可同时回填 version.template_path）。")


async def register_template_paths(form_nos: list[str]) -> None:
    from sqlalchemy import select

    from app.core.database import get_session_factory
    from app.models.form import ArchiveForm, ArchiveFormVersion

    factory = get_session_factory()
    async with factory() as session:
        forms = {
            row.form_no: row
            for row in (
                await session.execute(
                    select(ArchiveForm).where(ArchiveForm.form_no.in_(form_nos))
                )
            ).scalars()
        }
        updated = 0
        for form_no in form_nos:
            form = forms.get(form_no)
            if form is None:
                continue
            versions = (
                await session.execute(
                    select(ArchiveFormVersion)
                    .where(
                        ArchiveFormVersion.form_id == form.id,
                        ArchiveFormVersion.version_no == 1,
                    )
                )
            ).scalars()
            version = versions.first()
            if version is not None and not version.template_path:
                version.template_path = template_object_key(form_no)
                updated += 1
        await session.commit()
    print(f"已回填 {updated} 个版本的 template_path。")


if __name__ == "__main__":
    main()
