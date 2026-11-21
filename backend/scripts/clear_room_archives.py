"""按教研室清空档案域（默认 dry-run）——「某教研室暂不设置档案」的数据手术。

背景（2026-11-18）：真实花名册重建后，用户裁决「学生部门暂时不设置档案」，
清理范围（AskUserQuestion）：**档案全清** —— 该教研室的档案 + 维护项 + 年度任务
全部删除，组织与人员保留。本脚本按 room code 做部门级手术，可复用于其他教研室。

外键安全顺序（与 `clear_archives.DELETE_STEPS` 同源，实测 delete_rule 已核对）：
  CASCADE（随 archive 走）：archive_form_instance.archive_id / archive_member /
    archive_member_attachment.archive_id / archive_revision.archive_id /
    archive_version.archive_id / archive_view_grant / review_record
  RESTRICT（必须先删引用方）：archive_version.file_id / archive_member_attachment.file_id
  NO ACTION：archive_form_instance.task_item_id（先清实例或置空）
  SET NULL：archive.task_item_id / maintenance_item.archive_id /
    archive_version.pdf_file_id / archive_file.source_file_id
不走 CASCADE 的独立挂接（必须手工删）：archive_form_attachment（instance_id /
  maintenance_item_id / file_id）、archive_form_data/pdf（instance_id）、
  archive_revision.maintenance_item_id、task_required_form（task_id）。

安全约定（与 clear_archives.py / rebuild_real_roster.py 一致）：
- 默认 dry-run，逐表打印「将删 N 行」，不写库；
- `--apply` 必须带 `--dump-file` 且文件存在非空；
- 只删数据行，不动表结构；栏目 / 表目录 / 权限 / 组织 / 人员 / 审核授权 /
  maintenance_assignment（维护配置行，暂缓 = 保留以便恢复）全保留。

用法：
    python scripts/clear_room_archives.py --room R-JX-XS                  # dry-run
    pg_dump ... > /tmp/pre-clear.dump
    python scripts/clear_room_archives.py --room R-JX-XS --apply --dump-file /tmp/pre-clear.dump
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402


async def _count(session, sql: str) -> int:
    return int(await session.scalar(text(sql)) or 0)


async def _delete(session, label: str, sql: str) -> tuple[str, int]:
    n = await _count(session, sql.replace("DELETE FROM", "SELECT count(*) FROM", 1))
    await session.execute(text(sql))
    return (label, n)


async def run(*, room_code: str, apply: bool, dump_file: str | None) -> int:
    factory = get_session_factory()
    async with factory() as session:
        dept_id = await session.scalar(
            text("SELECT id FROM department WHERE code = :c"), {"c": room_code}
        )
        if dept_id is None:
            print(f"找不到教研室 code={room_code}")
            return 2
        dept_name = await session.scalar(
            text("SELECT name FROM department WHERE id = :i"), {"i": dept_id}
        )
        print(f"目标教研室：{dept_name}（code={room_code}，id={dept_id}）")

        # —— 口径集合（先圈定，删除过程中子表会消失）——
        archive_ids = [
            int(r[0])
            for r in (
                await session.execute(
                    text("SELECT id FROM archive WHERE department_id = :i"),
                    {"i": dept_id},
                )
            ).all()
        ]
        item_ids = [
            int(r[0])
            for r in (
                await session.execute(
                    text("SELECT id FROM maintenance_item WHERE department_id = :i"),
                    {"i": dept_id},
                )
            ).all()
        ]
        task_ids = [
            int(r[0])
            for r in (
                await session.execute(
                    text(
                        "SELECT id FROM archive_annual_task WHERE department_id = :i"
                    ),
                    {"i": dept_id},
                )
            ).all()
        ]
        task_item_rows = (
            await session.execute(
                text(
                    "SELECT i.id FROM archive_annual_task_item i "
                    "WHERE i.task_id = ANY(:t)"
                ),
                {"t": task_ids},
            )
        ).all()
        task_item_ids = [int(r[0]) for r in task_item_rows]

        def _in(ids: list[int]) -> str:
            return "(" + ",".join(str(i) for i in ids) + ")" if ids else "(NULL)"

        a_in, mi_in = _in(archive_ids), _in(item_ids)
        ti_in = _in(task_item_ids)
        tk_in = _in(task_ids)

        inst_rows = (
            await session.execute(
                text(
                    f"SELECT id FROM archive_form_instance "
                    f"WHERE archive_id IN {a_in} OR task_item_id IN {ti_in}"
                )
            )
        ).all()
        inst_ids = [int(r[0]) for r in inst_rows]
        i_in = _in(inst_ids)

        file_rows = (
            await session.execute(
                text(
                    f"SELECT file_id FROM archive_version WHERE archive_id IN {a_in} AND file_id IS NOT NULL "
                    f"UNION SELECT pdf_file_id FROM archive_version WHERE archive_id IN {a_in} AND pdf_file_id IS NOT NULL "
                    f"UNION SELECT file_id FROM archive_member_attachment WHERE archive_id IN {a_in} AND file_id IS NOT NULL"
                )
            )
        ).all()
        file_ids = [int(r[0]) for r in file_rows]
        f_in = _in(file_ids)

        print(
            f"口径：archive={len(archive_ids)} maintenance_item={len(item_ids)} "
            f"annual_task={len(task_ids)} task_item={len(task_item_ids)} "
            f"form_instance={len(inst_ids)} 关联 file={len(file_ids)}"
        )

        report: list[tuple[str, int]] = []
        # ① 断环（本室 archive + 指向本室维护项的 archive）
        n = await _count(
            session,
            f"SELECT count(*) FROM archive WHERE (department_id = {dept_id} "
            f"AND (current_version_id IS NOT NULL OR maintenance_item_id IS NOT NULL)) "
            f"OR (maintenance_item_id IN {mi_in})",
        )
        await session.execute(
            text(
                f"UPDATE archive SET current_version_id = NULL, maintenance_item_id = NULL "
                f"WHERE (department_id = {dept_id} AND (current_version_id IS NOT NULL OR maintenance_item_id IS NOT NULL)) "
                f"OR (maintenance_item_id IN {mi_in})"
            )
        )
        report.append(("① 断环 current_version_id/maintenance_item_id", n))

        steps: list[tuple[str, str]] = [
            (f"② 任务项引用置空 archive.task_item_id", f"UPDATE archive SET task_item_id = NULL WHERE task_item_id IN {ti_in}"),
            (f"③ 任务项引用置空 archive_form_instance.task_item_id", f"UPDATE archive_form_instance SET task_item_id = NULL WHERE task_item_id IN {ti_in}"),
            ("④ 附件成员关联 archive_member_attachment", f"DELETE FROM archive_member_attachment WHERE archive_id IN {a_in}"),
            ("⑤ 材料/实例附件 archive_form_attachment", f"DELETE FROM archive_form_attachment WHERE instance_id IN {i_in} OR maintenance_item_id IN {mi_in}"),
            ("⑥ 表单 PDF archive_form_pdf", f"DELETE FROM archive_form_pdf WHERE instance_id IN {i_in}"),
            ("⑦ 表单数据 archive_form_data", f"DELETE FROM archive_form_data WHERE instance_id IN {i_in}"),
            ("⑧ 修订记录 archive_revision", f"DELETE FROM archive_revision WHERE archive_id IN {a_in} OR maintenance_item_id IN {mi_in}"),
            ("⑨ 版本 archive_version", f"DELETE FROM archive_version WHERE archive_id IN {a_in}"),
            ("⑩ 文件 archive_file（仅被本室引用的才删）", f"DELETE FROM archive_file WHERE id IN {f_in} AND id NOT IN ("
             f"SELECT file_id FROM archive_version WHERE archive_id NOT IN {a_in} AND file_id IS NOT NULL "
             f"UNION SELECT pdf_file_id FROM archive_version WHERE archive_id NOT IN {a_in} AND pdf_file_id IS NOT NULL "
             f"UNION SELECT file_id FROM archive_member_attachment WHERE archive_id NOT IN {a_in} AND file_id IS NOT NULL)"),
            ("⑪ 维护项 maintenance_item", f"DELETE FROM maintenance_item WHERE department_id = {dept_id}"),
            ("⑫ 表单实例 archive_form_instance", f"DELETE FROM archive_form_instance WHERE archive_id IN {a_in} OR id IN {i_in}"),
            ("⑬ 成员 archive_member", f"DELETE FROM archive_member WHERE archive_id IN {a_in}"),
            ("⑭ 查看授权 archive_view_grant", f"DELETE FROM archive_view_grant WHERE archive_id IN {a_in}"),
            ("⑮ 审核记录 review_record", f"DELETE FROM review_record WHERE archive_id IN {a_in}"),
            ("⑯ 档案 archive", f"DELETE FROM archive WHERE department_id = {dept_id}"),
            ("⑰ 任务项 archive_annual_task_item", f"DELETE FROM archive_annual_task_item WHERE task_id IN {tk_in}"),
            ("⑱ 年度任务 archive_annual_task", f"DELETE FROM archive_annual_task WHERE department_id = {dept_id}"),
            ("⑲ 任务表单要求 task_required_form", f"DELETE FROM task_required_form WHERE task_id IN {tk_in}"),
        ]

        if not apply:
            for label, sql in steps:
                n = await _count(
                    session, sql.replace("DELETE FROM", "SELECT count(*) FROM", 1)
                    if sql.startswith("DELETE")
                    else "SELECT 0"
                )
                if sql.startswith("UPDATE"):
                    where = sql.split("WHERE", 1)[1]
                    table = sql.split()[1]
                    n = await _count(session, f"SELECT count(*) FROM {table} WHERE {where}")
                print(f"  [dry-run] 将执行 {label} → {n} 行")
            print("dry-run 结束（未写库）。--apply --dump-file <备份> 执行。")
            return 0

        # —— apply：逐条执行并报数 ——
        for label, sql in steps:
            if sql.startswith("UPDATE"):
                where = sql.split("WHERE", 1)[1]
                table = sql.split()[1]
                n = await _count(session, f"SELECT count(*) FROM {table} WHERE {where}")
                await session.execute(text(sql))
                report.append((label, n))
            else:
                report.append(await _delete(session, label, sql))
        await session.commit()
        for label, n in report:
            print(f"  已执行 {label} → {n} 行")
        left = await _count(
            session, f"SELECT count(*) FROM archive WHERE department_id = {dept_id}"
        )
        print(f"完成。本室 archive 残余 = {left}")
        return 0 if left == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="按教研室清空档案域（默认 dry-run）")
    parser.add_argument("--room", required=True, help="教研室 code，例如 R-JX-XS")
    parser.add_argument("--apply", action="store_true", help="真正执行删除")
    parser.add_argument("--dump-file", default="", help="pg_dump 备份文件（--apply 必带）")
    args = parser.parse_args()
    if args.apply and not (args.dump_file and Path(args.dump_file).exists() and Path(args.dump_file).stat().st_size > 0):
        print("--apply 必须带 --dump-file 且备份文件存在非空")
        return 2
    setup_logging()
    return asyncio.run(run(room_code=args.room, apply=args.apply, dump_file=args.dump_file or None))


if __name__ == "__main__":
    sys.exit(main())
