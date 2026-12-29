"""把已上传的佐证 PDF 同步给「同一位听课教师的连续行」（Phase 353 修复已有数据）。

背景（2026-12-23）：用户第一次上传时前端还没做「共用」，所以 T37 实例 263 只有第 1 行
`col8` 有引用；按新口径（同组连续行共用一份合集）应补写到同组其余行。

范围：只处理 37 表在用版本的所有实例；只改 `content.rows[i].col8` 引用，
不新增附件行、不动 revision。幂等：已同步则无改动。默认 dry-run，`--apply` 写库。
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
    ArchiveFormData,
    ArchiveFormInstance,
    ArchiveFormVersion,
)

FORM_NO = "37"
ATTACH_FIELD = "col8"
GROUP_FIELD = "col7"


def _group_of(rows: list, index: int) -> tuple[int, int]:
    key = str(rows[index].get(GROUP_FIELD) or "").strip()
    if not key:
        return index, index
    start = end = index
    while start > 0 and str(rows[start - 1].get(GROUP_FIELD) or "").strip() == key:
        start -= 1
    while end < len(rows) - 1 and str(rows[end + 1].get(GROUP_FIELD) or "").strip() == key:
        end += 1
    return start, end


async def run(*, apply: bool) -> int:
    init_engine()
    async with get_session_factory()() as session:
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
            print("表37 没有在用版本")
            return 1
        instance_ids = list(
            (
                await session.scalars(
                    select(ArchiveFormInstance.id).where(
                        ArchiveFormInstance.form_id == form.id,
                        ArchiveFormInstance.version_id == version.id,
                    )
                )
            ).all()
        )
        print(f"表37 在用实例 {len(instance_ids)} 个：{instance_ids}")
        changed = 0
        for iid in instance_ids:
            data = await session.scalar(
                select(ArchiveFormData).where(ArchiveFormData.instance_id == iid)
            )
            if data is None or not isinstance(data.content, dict):
                continue
            rows = data.content.get("rows")
            if not isinstance(rows, list) or not rows:
                continue
            # 按**连续同组**（同一位听课教师的连续行）逐组处理：组内若有一行已带附件引用，
            # 就把这份引用补到组内其余行（每组只取一份来源，避免刚补出来的引用又被
            # 当成来源继续扩散到别的组）。
            touched: set[int] = set()
            seen_ranges: set[tuple[int, int]] = set()
            for idx, row in enumerate(rows):
                if not isinstance(row, dict):
                    continue
                start, end = _group_of(rows, idx)
                if (start, end) in seen_ranges:
                    continue
                seen_ranges.add((start, end))
                if end <= start:
                    continue
                source: dict | None = None
                for i in range(start, end + 1):
                    r = rows[i]
                    if not isinstance(r, dict):
                        continue
                    ref = r.get(ATTACH_FIELD)
                    if isinstance(ref, dict) and ref.get("attachment_id"):
                        source = dict(ref)
                        break
                if source is None:
                    continue
                aid = source.get("attachment_id")
                for i in range(start, end + 1):
                    target = rows[i]
                    if not isinstance(target, dict):
                        continue
                    cur = target.get(ATTACH_FIELD)
                    if isinstance(cur, dict) and cur.get("attachment_id") == aid:
                        continue
                    target[ATTACH_FIELD] = dict(source)
                    touched.add(i)
            if not touched:
                continue
            changed += len(touched)
            print(
                f"实例 {iid}：补齐 {len(touched)} 行引用（行号 {sorted(i + 1 for i in touched)}）"
            )
            if apply:
                # ⚠️ 原地改 dict 不会被 SQLAlchemy 认成「有变动」（JSONB 默认不追踪嵌套改动）
                # → 用一条 JSONB UPDATE 直接落库，绕开 ORM 变更跟踪。
                await _write_rows_via_sql(session, iid, rows)
        if apply:
            await session.commit()
            print(f"已提交，共补齐 {changed} 行。")
        else:
            print(f"dry-run 结束（未写库），计划补齐 {changed} 行。--apply 执行。")
    return 0


async def _write_rows_via_sql(session, instance_id: int, rows: list) -> None:
    import json

    from sqlalchemy import text

    payload = json.dumps({"rows": rows}, ensure_ascii=False)
    await session.execute(
        text("update archive_form_data set content = cast(:c as jsonb) where instance_id = :iid"),
        {"c": payload, "iid": int(instance_id)},
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="表37 已上传佐证 PDF 同步给同人连续行")
    parser.add_argument("--apply", action="store_true", help="真正写库")
    args = parser.parse_args()
    setup_logging()
    return asyncio.run(run(apply=args.apply))


if __name__ == "__main__":
    raise SystemExit(main())
