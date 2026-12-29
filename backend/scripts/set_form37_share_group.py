"""表 37「听课登记与记录」佐证列改成「同人连续行共用一份 PDF（合集）」（2026-12-23 用户口径）。

用户原话（截图 T37 填报页，第 1~6 行听课教师都是刘跃娟、第 7~8 行是臧懿锌）：
> 上传的ＰＤＦ这是一个合集，同一个人连续的几行都共用一个ＰＤＦ作为佐证

做法：前端 `FormRenderer` 按附件列的 `options.share_group_field` 找「分组列」，
把同组**连续**的行共用一份 PDF 引用。本脚本只给 T37 的 `col8` 补这个配置：

- `col8.options.share_group_field = "col7"`（听课教师）；
- 顺带把 `note` 改成「同一位听课教师连续的几行共用一份 PDF 合集」（说明文字）。
- 幂等：已配 `share_group_field` 则跳过；默认 dry-run，`--apply` 落库。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.models.form import (  # noqa: E402
    ArchiveForm,
    ArchiveFormField,
    ArchiveFormVersion,
)

FORM_NO = "37"
FIELD_KEY = "col8"
GROUP_FIELD = "col7"
NOTE = "同一位听课教师连续的几行共用一份 PDF 合集"


async def run(*, apply: bool) -> int:
    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        form = await session.scalar(select(ArchiveForm).where(ArchiveForm.form_no == FORM_NO))
        if form is None:
            print(f"找不到 form_no='{FORM_NO}' 的表定义")
            return 1
        version = await session.scalar(
            select(ArchiveFormVersion)
            .where(ArchiveFormVersion.form_id == form.id, ArchiveFormVersion.status == 1)
            .order_by(ArchiveFormVersion.version_no.desc())
            .limit(1)
        )
        if version is None:
            print(f"表{FORM_NO}（{form.name}）没有在用版本，跳过")
            return 1
        field = await session.scalar(
            select(ArchiveFormField).where(
                ArchiveFormField.version_id == version.id,
                ArchiveFormField.key == FIELD_KEY,
            )
        )
        if field is None:
            print(f"表{FORM_NO} 在用版本里找不到字段 {FIELD_KEY}")
            return 1
        options = dict(field.options or {})
        if options.get("share_group_field") == GROUP_FIELD:
            print(f"{FIELD_KEY} 已配置 share_group_field={GROUP_FIELD}，无需改动。")
            return 0
        options["share_group_field"] = GROUP_FIELD
        options["note"] = NOTE
        print(f"表定义：id={form.id} · version={version.id} · 字段 id={field.id}")
        print(f"计划：{FIELD_KEY}.options = {options}")
        if not apply:
            print("dry-run 结束（未写库）。--apply 执行。")
            return 0

        field.options = options
        await session.commit()
        print(f"已更新 {FIELD_KEY}.options：share_group_field={GROUP_FIELD}")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="表37 佐证列配置共享分组列（col7 听课教师）")
    parser.add_argument("--apply", action="store_true", help="真正写库")
    args = parser.parse_args()
    setup_logging()
    return asyncio.run(run(apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
