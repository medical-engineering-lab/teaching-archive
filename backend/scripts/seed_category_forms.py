"""给「表格 / 自动计算」类栏目补齐在线表格（2026-11-19，幂等）。

依据：权威 `教学档案纵表格式(85).docx` 的**表头**就是这些条目的列定义，
所以字段定义不手工编，直接从源表表头生成，保证「在线表格」与「原表」列一致。

规则：

- 只处理 `entry_mode IN ('FORM','AUTO')` 的叶栏目；**文件上传类不建**（它靠 word 模板下载）；
- 栏目已有在用表格（`archive_form.category_id` 命中且 status=1）→ 跳过，不覆盖人工建的；
- 表号沿用目录写法（`T02` → `2`、`T18-2` → `18-2`），与源文档、表格目录同一套；
- 结构类型取 `scripts.seed_forms.FORM_TYPE_OVERRIDES`（缺省 repeating）；
- 字段：`col1..colN`，label 用源表表头（去空白）；合并单元格造成的重复表头加「（2）」区分；
  源表表头为空的（空白记录框）退回一个 `content` 长文本字段。

用法：

    python scripts/seed_category_forms.py            # 只打印计划
    python scripts/seed_category_forms.py --apply    # 落库
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.enums import FormType  # noqa: E402
from app.models.form import ArchiveForm, ArchiveFormField, ArchiveFormVersion  # noqa: E402
from scripts.form_docx_source import header_of, physical_positions  # noqa: E402
from scripts.seed_forms import FORM_TYPE_OVERRIDES  # noqa: E402

SOURCE = Path("/mnt/h/档案/教学档案纵表格式(85).docx")


def normalized_no(code: str) -> str:
    """`T02` → `2`；`T18-2` → `18-2`（与源文档、表格目录同一套表号写法）。"""
    raw = code[1:] if code.upper().startswith("T") else code
    major, _, minor = raw.partition("-")
    return f"{int(major)}-{minor}" if minor else str(int(major))


def positions_of(positions: dict[str, list[int]], code: str) -> list[int]:
    no = normalized_no(code)
    return positions.get(no) or positions.get(code[1:]) or []


def column_labels(source: Path, spots: list[int]) -> list[str]:
    """合并该条目全部物理表的表头，去重后作为列名。"""
    labels: list[str] = []
    for spot in spots:
        for cell in header_of(source, spot):
            label = cell.strip()
            if not label:
                continue
            if label in labels:
                suffix = 2
                while f"{label}（{suffix}）" in labels:
                    suffix += 1
                label = f"{label}（{suffix}）"
            labels.append(label)
    return labels


async def run(apply: bool) -> int:
    positions = physical_positions(SOURCE)
    factory = get_session_factory()
    async with factory() as session:
        categories = list(
            (
                await session.scalars(
                    select(ArchiveCategory)
                    .where(
                        ArchiveCategory.deleted_at.is_(None),
                        ArchiveCategory.level == 2,
                        ArchiveCategory.entry_mode.in_(("FORM", "AUTO")),
                    )
                    .order_by(ArchiveCategory.code)
                )
            ).all()
        )
        existing = set(
            (
                await session.scalars(
                    select(ArchiveForm.category_id).where(
                        ArchiveForm.category_id.is_not(None), ArchiveForm.status == 1
                    )
                )
            ).all()
        )

        created = skipped = 0
        for category in categories:
            if int(category.id) in existing:
                skipped += 1
                continue
            spots = positions_of(positions, category.code)
            labels = column_labels(SOURCE, spots)
            if not labels:
                # 源表是空白记录框（无表头）→ 给一个长文本字段兜住
                labels = ["内容"]
            form_no = normalized_no(category.code)
            form_type = FORM_TYPE_OVERRIDES.get(form_no, str(FormType.REPEATING))
            print(
                f"  {'·' if not apply else '✓'} {category.code} {category.name} | 表号 {form_no} | "
                f"{form_type} | {len(labels)} 列：{'/'.join(labels[:6])}{'…' if len(labels) > 6 else ''}"
            )
            created += 1
            if not apply:
                continue
            form = ArchiveForm(
                form_no=form_no,
                name=category.name,
                form_type=form_type,
                form_frequency=category.form_frequency,
                category_id=int(category.id),
                status=1,
                remark="2026-11-19 按权威 85 表表头生成，字段可直接在「表格配置」里调整",
            )
            session.add(form)
            await session.flush()
            version = ArchiveFormVersion(form_id=int(form.id), version_no=1, status=1)
            session.add(version)
            await session.flush()
            for index, label in enumerate(labels, start=1):
                session.add(
                    ArchiveFormField(
                        version_id=int(version.id),
                        key=f"col{index}",
                        label=label[:100],
                        field_type="text",
                        required=False,
                        sort_order=index,
                    )
                )

        if apply:
            await session.commit()
        print(f"\n{'已建' if apply else '待建'} {created} 张表 / 已有表格跳过 {skipped} 项")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="按 85 表表头补齐栏目在线表格")
    parser.add_argument("--apply", action="store_true", help="真正落库")
    args = parser.parse_args()
    if not SOURCE.is_file():
        print(f"✗ 找不到源文档 {SOURCE}")
        return 2
    return asyncio.run(run(apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
