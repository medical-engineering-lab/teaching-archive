"""物理删除 6 张历史「演示表」（2026-11-19，用户裁定：停用不够，要删）。

⚠️ 这 6 张表不是孤立的空壳 —— 删之前必须先搬开三类引用，否则要么被 RESTRICT 拦住，
要么把维护链路指空：

| 引用 | 行数 | 处理 |
| --- | --- | --- |
| `maintenance_assignment.form_id` | 71 | 同栏目有真表 → 改指真表；「文件上传」类 → `NULL`（只传附件） |
| `maintenance_item.form_id` | 27 | 同上（另 1 行 `form_version_id` 跟着改到真表版本） |
| `archive.series_key` 里的 `:form=N` | 1 | 同上（无真表则删掉这一段 → 档案变附件型） |
| `archive_form_instance` | 1 | 直接删（一张草稿演示档案的空材料） |

`archive_form_version` / `archive_form_field` / `form_catalog_topic` 是 `ON DELETE CASCADE`，
删主表自动带走。

**先备份**：所有被删/被改的行先落 `backend/backups/demo_forms_<时间戳>.json`，
需要回滚时按文件里的主键插回即可（`archive_form_field` 走 `version_id`）。

用法：

    python scripts/purge_demo_forms.py            # 只打印计划（默认）
    python scripts/purge_demo_forms.py --apply    # 备份 + 改指 + 删除
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, or_, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.form import (  # noqa: E402
    ArchiveForm,
    ArchiveFormField,
    ArchiveFormInstance,
    ArchiveFormVersion,
)
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem  # noqa: E402

BACKUP_DIR = Path(__file__).resolve().parents[1] / "backups"


def _replace_form_in_series_key(key: str, old: int, new: int | None) -> str:
    """把 `series_key` 里的 `:form=<old>` 换成 `new`；`new=None` 时整段删掉（→ 附件型）。"""
    parts = [p for p in key.split(":")]
    out: list[str] = []
    for part in parts:
        if part == f"form={old}":
            if new is not None:
                out.append(f"form={new}")
            continue
        out.append(part)
    return ":".join(out)


async def main() -> None:
    parser = argparse.ArgumentParser(description="物理删除历史演示表（先备份、再改指、后删除）")
    parser.add_argument("--apply", action="store_true", help="真正执行（默认只打印）")
    args = parser.parse_args()

    factory = get_session_factory()
    async with factory() as session:
        demos = (
            await session.scalars(
                select(ArchiveForm).where(ArchiveForm.name.like("%演示表%")).order_by(ArchiveForm.id)
            )
        ).all()
        if not demos:
            print("没有「演示表」了（已经清理过）")
            return
        demo_ids = [f.id for f in demos]

        # 每个演示表所在栏目，当前在用的真表（幂等：反复跑不会自指）
        categories = {c.id: c for c in (await session.scalars(select(ArchiveCategory))).all()}
        replacement: dict[int, ArchiveForm | None] = {}
        for form in demos:
            candidates = (
                await session.scalars(
                    select(ArchiveForm).where(
                        ArchiveForm.category_id == form.category_id,
                        ArchiveForm.status == 1,
                        ArchiveForm.id.notin_(demo_ids),
                    )
                )
            ).all()
            replacement[form.id] = candidates[0] if candidates else None

        assignments = (
            await session.scalars(
                select(MaintenanceAssignment).where(MaintenanceAssignment.form_id.in_(demo_ids))
            )
        ).all()
        items = (
            await session.scalars(
                select(MaintenanceItem).where(MaintenanceItem.form_id.in_(demo_ids))
            )
        ).all()
        instances = (
            await session.scalars(
                select(ArchiveFormInstance).where(ArchiveFormInstance.form_id.in_(demo_ids))
            )
        ).all()
        archives = (
            await session.scalars(select(Archive).where(Archive.series_key.like("%:form=%")))
        ).all()
        touched_archives = [
            a for a in archives if any(f":form={i}" in (a.series_key or "") for i in demo_ids)
        ]

        print(f"{'要删除' if args.apply else '待删除'} {len(demos)} 张演示表：\n")
        for form in demos:
            cat = categories.get(form.category_id) if form.category_id else None
            code = getattr(cat, "code", "—")
            mode = (getattr(cat, "entry_mode", "") or "").upper()
            target = replacement[form.id]
            tgt = f"→ 改指真表 id={target.id}（表号 {target.form_no}）" if target else "→ 无真表，改指 NULL（只传附件）"
            print(f"  id={form.id:<3d} {form.form_no:<6s} {form.name[:22]:22s} 栏目={code:<6s} {mode:5s} {tgt}")

        print(f"\n连带引用：分配 {len(assignments)} 行 / 维护项 {len(items)} 行 / "
              f"档案 series_key {len(touched_archives)} 份 / 表单实例 {len(instances)} 行")

        if not args.apply:
            print("\n（dry-run：加 --apply 才执行）")
            return

        # ---------------- 1) 备份 ----------------
        BACKUP_DIR.mkdir(exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        versions = (
            await session.scalars(
                select(ArchiveFormVersion).where(ArchiveFormVersion.form_id.in_(demo_ids))
            )
        ).all()
        version_ids = [v.id for v in versions]
        fields = (
            await session.scalars(
                select(ArchiveFormField).where(ArchiveFormField.version_id.in_(version_ids))
            )
        ).all() if version_ids else []

        def dump(rows):
            """按模型列自动导出整行 —— 手写列名容易和实际字段对不上（第一次就踩了）。"""
            out = []
            for row in rows:
                cols = [c.key for c in row.__table__.columns]
                out.append({c: getattr(row, c) for c in cols})
            return out

        payload = {
            "created_at": stamp,
            "note": "删掉 6 张历史演示表前的快照；按主键插回即可回滚",
            "archive_form": dump(demos),
            "archive_form_version": dump(versions),
            "archive_form_field": dump(fields),
            "archive_form_instance": dump(instances),
            "maintenance_assignment": dump(assignments),
            "maintenance_item": dump(items),
            "archive": dump(touched_archives),
        }
        backup_file = BACKUP_DIR / f"demo_forms_{stamp}.json"
        backup_file.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        print(f"\n已备份 → {backup_file}（{backup_file.stat().st_size} B）")

        # ---------------- 2) 改指 ----------------
        archive_by_key = {a.id: a for a in touched_archives}
        for a in touched_archives:
            old_key = a.series_key or ""
            for demo_id in demo_ids:
                if f":form={demo_id}" not in old_key:
                    continue
                target = replacement[demo_id]
                new_key = _replace_form_in_series_key(
                    old_key, demo_id, target.id if target else None
                )
                if new_key != old_key:
                    a.series_key = new_key
                    print(f"  档案 {a.id} series_key: {old_key} → {new_key}")

        for row in assignments:
            target = replacement.get(row.form_id)
            print(f"  分配 {row.id}: form_id {row.form_id} → {target.id if target else None}")
            row.form_id = target.id if target else None
            if target is None:
                row.form_version_id = None

        for row in items:
            target = replacement.get(row.form_id)
            print(f"  维护项 {row.id}: form_id {row.form_id} → {target.id if target else None}")
            row.form_id = target.id if target else None
            if target is None:
                row.form_version_id = None
            elif row.form_version_id is not None:
                # 原来指着演示表版本 → 换成真表的当前版本
                latest = (
                    await session.scalars(
                        select(ArchiveFormVersion)
                        .where(ArchiveFormVersion.form_id == target.id)
                        .order_by(ArchiveFormVersion.version_no.desc())
                        .limit(1)
                    )
                ).first()
                row.form_version_id = latest.id if latest else None

        # ---------------- 3) 删除 ----------------
        for row in instances:
            print(f"  删表单实例 {row.id}（form_id={row.form_id}, archive_id={row.archive_id}）")
            await session.delete(row)
        await session.flush()

        for form in demos:
            print(f"  删演示表 {form.id} {form.name}")
            await session.delete(form)
        await session.commit()

        left = await session.scalar(select(func.count()).select_from(ArchiveForm))
        print(f"\n完成。archive_form 剩余 {left} 张（含停用的其它表）。")


asyncio.run(main())
