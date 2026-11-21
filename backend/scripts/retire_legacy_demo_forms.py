"""停用两类不该在用的历史表（2026-11-19，幂等，默认 dry-run）。

背景：用户看表格配置页时指出 —— **T01 发展史 是「文件上传」类，条目下面却挂着一张表**，
类型看起来就错了。查下来是 6 张 2026-10 的「演示表」（`发展史（演示表）` 等），
字段是 `材料名称 / 发生日期 / 数量 / 备注` 这种通用假列，跟权威 85 表的表头毫无关系。

本脚本按两条规则停用（`status=0`，**不删数据、不删字段、不删版本**，随时可改回来）：

1. **`entry_mode='UPLOAD'` 的栏目上还在用的表** —— 文件上传类按定义就是「老师传 word」，
   不该有在线表格（T01 发展史 / T26 集体备课记录 / T29 教案）；
2. **表名带「演示表」的** —— 历史假字段表，留着会让人以为「表格类就是这个样子」
   （T11 教师情况统计 / T18-1 教师任课情况 / T56 学生奖励记录 三项本该有真表）。

停用后重跑 `scripts/seed_category_forms.py --apply`，第 2 类那三项会按 85 表表头补出真表
（该脚本只跳过「已有**在用**表格」的栏目，停用后自然不再跳过）。

用法：

    python scripts/retire_legacy_demo_forms.py            # 只打印计划
    python scripts/retire_legacy_demo_forms.py --apply    # 落库
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.form import ArchiveForm  # noqa: E402

NOTE = "2026-11-19 停用：{reason}"


async def main() -> None:
    parser = argparse.ArgumentParser(description="停用历史演示表 / 文件上传类上的表")
    parser.add_argument("--apply", action="store_true", help="真正落库（默认只打印）")
    args = parser.parse_args()

    factory = get_session_factory()
    async with factory() as session:
        forms = (
            await session.scalars(
                select(ArchiveForm).where(ArchiveForm.status == 1).order_by(ArchiveForm.id)
            )
        ).all()
        categories = {
            c.id: c
            for c in (await session.scalars(select(ArchiveCategory))).all()
        }

        targets: list[tuple[ArchiveForm, str]] = []
        for form in forms:
            category = categories.get(form.category_id) if form.category_id else None
            code = getattr(category, "code", "") or "—"
            mode = (getattr(category, "entry_mode", "") or "").upper()

            if mode == "UPLOAD":
                targets.append((form, f"栏目 {code} 属「文件上传」，不设在线表格"))
            elif "演示表" in (form.name or ""):
                targets.append((form, "历史演示表，字段与权威 85 表无关"))

        if not targets:
            print("没有需要停用的表（已经是干净状态）")
            return

        print(f"{'要停用' if args.apply else '待停用'} {len(targets)} 张表：\n")
        for form, reason in targets:
            category = categories.get(form.category_id) if form.category_id else None
            code = getattr(category, "code", "") or "—"
            print(f"  id={form.id:<3d} {form.form_no:<6s} {form.name[:24]:24s} 栏目={code:<6s} ← {reason}")

        if not args.apply:
            print("\n（dry-run：加 --apply 才落库）")
            return

        for form, reason in targets:
            form.status = 0
            form.remark = f"{form.remark}；{NOTE.format(reason=reason)}" if form.remark else NOTE.format(reason=reason)
        await session.commit()
        print(f"\n已停用 {len(targets)} 张表。下一步：跑 seed_category_forms.py --apply 补真表。")


asyncio.run(main())
