"""Phase 92 §F 收口前的**只读**调查（原交办 §D / §C 的前置计数）。

背景（`docs/phase92-backlog-fix.md` §F.D）：本批要把「项目档案附件」从
`archive_form_attachment`（**表格字段附件**）收成**只走材料化附件**。切换前必须先量一次存量 ——
若 `archive_form_attachment` 里仍有**挂 PROJECT** 且业务上属误传的行，则**本批不改代码**，
先出清零方案交用户拍板。

**本脚本只读**：没有 `--apply`，不执行任何 UPDATE / DELETE / commit。

输出（对应文档 §F.D / §F.C 的判据）：
  ① 档案按 `archive_type` 分布（未删除）
  ② PROJECT 档案：总量 / 有 `archive_form_instance` / 有 `maintenance_item`（材料）
  ③ `archive_form_attachment` 挂 PROJECT 的两种形态：
     形态 A = 经 `instance_id`（表格字段附件）；形态 B = 经 `maintenance_item_id`
  ④ 成员维度附件 `archive_member_attachment` 按档案类型分布（§D 要停用的那条链）
  ⑤ 维护档案 `series_key IS NULL`（= §B 的回填目标）与「`series_key` 已带 `:form=`」计数（= §C 的判据）

用法（生产库执行，**无需** `--apply`）：

    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/survey_phase92_project_form_links.py

可选：`--details 50` 控制明细打印条数（默认 20，`0` = 不打印明细）。
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import Select, func, select  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive, ArchiveMemberAttachment  # noqa: E402
from app.models.form import ArchiveFormAttachment, ArchiveFormInstance  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402

PROJECT = "PROJECT"
MAINTENANCE = "MAINTENANCE"


def _rule(title: str) -> None:
    print()
    print("=" * 72)
    print(title)
    print("=" * 72)


async def _count(session, stmt: Select) -> int:  # noqa: ANN001
    return int((await session.execute(stmt)).scalar_one())


async def survey(details: int) -> int:  # noqa: ANN201
    factory = get_session_factory()
    async with factory() as session:
        alive = Archive.deleted_at.is_(None)

        _rule("① 档案按类型分布（未删除）")
        rows = (
            await session.execute(
                select(Archive.archive_type, func.count())
                .where(alive)
                .group_by(Archive.archive_type)
                .order_by(func.count().desc())
            )
        ).all()
        total = 0
        for archive_type, count in rows:
            print(f"  {str(archive_type):<14} {int(count):>6}")
            total += int(count)
        print(f"  {'合计':<12} {total:>6}")

        _rule("② PROJECT 档案：总量 / 有实例 / 有材料")
        project_ids = [
            int(v)
            for v in (
                await session.execute(select(Archive.id).where(alive, Archive.archive_type == PROJECT))
            ).scalars()
        ]
        inst_archive_ids = {
            int(v)
            for v in (
                await session.execute(
                    select(ArchiveFormInstance.archive_id).distinct().where(
                        ArchiveFormInstance.archive_id.is_not(None)
                    )
                )
            ).scalars()
        }
        item_archive_ids = {
            int(v)
            for v in (
                await session.execute(
                    select(MaintenanceItem.archive_id).distinct().where(
                        MaintenanceItem.archive_id.is_not(None)
                    )
                )
            ).scalars()
        }
        p_inst = [i for i in project_ids if i in inst_archive_ids]
        p_item = [i for i in project_ids if i in item_archive_ids]
        print(f"  PROJECT 档案总数                : {len(project_ids)}")
        print(f"  其中有 archive_form_instance    : {len(p_inst)}")
        print(f"  其中有 maintenance_item（材料） : {len(p_item)}")
        print(f"  ⚠️ 有实例但**无材料**（单向孤儿）: {len([i for i in p_inst if i not in p_item])}")

        _rule("③ archive_form_attachment 挂 PROJECT 的存量（§D 的关键计数）")
        join_inst = (
            select(func.count())
            .select_from(ArchiveFormAttachment)
            .join(ArchiveFormInstance, ArchiveFormInstance.id == ArchiveFormAttachment.instance_id)
            .join(Archive, Archive.id == ArchiveFormInstance.archive_id)
            .where(Archive.archive_type == PROJECT, Archive.deleted_at.is_(None))
        )
        cnt_a = await _count(session, join_inst)
        join_item = (
            select(func.count())
            .select_from(ArchiveFormAttachment)
            .join(MaintenanceItem, MaintenanceItem.id == ArchiveFormAttachment.maintenance_item_id)
            .join(Archive, Archive.id == MaintenanceItem.archive_id)
            .where(Archive.archive_type == PROJECT, Archive.deleted_at.is_(None))
        )
        cnt_b = await _count(session, join_item)
        archive_ids_a = [
            int(v)
            for v in (
                await session.execute(
                    select(ArchiveFormInstance.archive_id)
                    .distinct()
                    .join(ArchiveFormAttachment, ArchiveFormAttachment.instance_id == ArchiveFormInstance.id)
                    .join(Archive, Archive.id == ArchiveFormInstance.archive_id)
                    .where(Archive.archive_type == PROJECT, Archive.deleted_at.is_(None))
                )
            ).scalars()
        ]
        print(f"  形态 A（经 instance_id，表格字段附件）: {cnt_a} 行 / {len(archive_ids_a)} 个档案")
        print(f"  形态 B（经 maintenance_item_id）      : {cnt_b} 行")
        print("  ➜ §D 判据：上面两行都应为 **0**；否则**本批不改代码**，先出清零方案。")
        if details and (cnt_a or cnt_b):
            print()
            print(f"  明细（最多 {details} 行，形态 A 优先）：")
            sample = (
                await session.execute(
                    select(
                        ArchiveFormAttachment.id,
                        ArchiveFormAttachment.instance_id,
                        ArchiveFormAttachment.maintenance_item_id,
                        ArchiveFormAttachment.field_key,
                        ArchiveFormAttachment.file_name,
                        Archive.id.label("archive_id"),
                        Archive.archive_no,
                        ArchiveFormInstance.archive_id.label("via_instance"),
                        ArchiveFormInstance.member_user_id,
                        ArchiveFormInstance.year,
                        ArchiveFormInstance.term,
                        ArchiveFormInstance.seq,
                    )
                    .select_from(ArchiveFormAttachment)
                    .join(ArchiveFormInstance, ArchiveFormInstance.id == ArchiveFormAttachment.instance_id)
                    .join(Archive, Archive.id == ArchiveFormInstance.archive_id)
                    .where(Archive.archive_type == PROJECT, Archive.deleted_at.is_(None))
                    .order_by(ArchiveFormAttachment.id)
                    .limit(details)
                )
            ).all()
            for row in sample:
                print(f"    attachment#{row.id} archive={row.archive_no}(#{row.archive_id}) "
                      f"instance={row.instance_id} member_user_id={row.member_user_id} "
                      f"year={row.year} term={row.term} seq={row.seq} "
                      f"field={row.field_key} file={row.file_name}")

        _rule("④ 成员维度附件 archive_member_attachment 按档案类型分布（§D 要停用的链）")
        rows = (
            await session.execute(
                select(Archive.archive_type, func.count(), func.count(func.distinct(Archive.id)))
                .select_from(ArchiveMemberAttachment)
                .join(Archive, Archive.id == ArchiveMemberAttachment.archive_id)
                .where(alive, ArchiveMemberAttachment.deleted_at.is_(None))
                .group_by(Archive.archive_type)
            )
        ).all()
        if not rows:
            print("  （无未删除的成员附件行）")
        for archive_type, count, archive_count in rows:
            print(f"  {str(archive_type):<14} {int(count):>6} 行 / {int(archive_count):>5} 个档案")

        _rule("⑤ 维护档案 series_key（§B 回填目标 / §C 判据）")
        null_series = await _count(
            session,
            select(func.count()).select_from(Archive).where(
                alive, Archive.archive_type == MAINTENANCE, Archive.series_key.is_(None)
            ),
        )
        with_form = await _count(
            session,
            select(func.count()).select_from(Archive).where(
                alive, Archive.archive_type == MAINTENANCE, Archive.series_key.contains(":form=")
            ),
        )
        maintenance_total = await _count(
            session,
            select(func.count()).select_from(Archive).where(
                alive, Archive.archive_type == MAINTENANCE
            ),
        )
        print(f"  维护档案总数                     : {maintenance_total}")
        print(f"  其中 series_key IS NULL（§B 目标）: {null_series}")
        print(f"  其中 series_key 已含 ':form='     : {with_form}")
        print("  ➜ §C 判据：§B `--apply` 之后若『series_key IS NULL』归零、")
        print("     且每条都带 ':form='，则**维护档案侧**的『已有材料』兜底成为死路径，可删；")
        print("     （PROJECT 的 `batch_has_form` 不在此列 —— 它是 §3.3 学院下发批次修复，与 series_key 无关。）")

        # 只读收尾：显式回滚，杜绝任何意外写
        await session.rollback()

    print()
    print("（只读调查结束，未做任何写入；事务已 rollback）")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 92 §F 收口前只读调查")
    parser.add_argument("--details", type=int, default=20, help="明细打印条数（0 = 不打印）")
    args = parser.parse_args()
    return asyncio.run(survey(args.details))


if __name__ == "__main__":
    raise SystemExit(main())
