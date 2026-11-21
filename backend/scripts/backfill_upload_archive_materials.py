# -*- coding: utf-8 -*-
"""Phase 238 存量回填：给「文件上传类」项目档案补一条**无表材料**。

用户反馈（2026-11-20）：

> 当期档案中有 T42 教学检查记录，我的维护档案中没有 T42 教学检查记录

根因：`create_archive` 只在 `form_id` 非空时建材料；`entry_mode=UPLOAD` 的栏目建档即
`ATTACHMENT_ONLY` + `form_id=None` → 档案下**零材料**。而「我维护的档案」是按材料行出的
（`list_member_project_materials` 要求 `maintenance_item` 存在），所以这批档案在老师那边
既看不见也传不了，只能从「当期档案」（只读进展视图）里看到名字。

本脚本按「零材料的 UPLOAD 项目档案」扫，逐条补一条 `form_id=None` 的材料：

- 默认 **dry-run**（只打印将要创建的条数 / 组织分布）；
- `--apply` 才真的写入；
- 幂等：已有材料（任意 form_id）的档案一律跳过，重跑安全。

用法：
    bash scripts/_run_with_env.sh backend/scripts/backfill_upload_archive_materials.py
    bash scripts/_run_with_env.sh backend/scripts/backfill_upload_archive_materials.py --apply
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections import Counter

from sqlalchemy import select, text

sys.path.insert(0, "/mnt/h/档案/backend")

from app.core.auth import Principal  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.enums import ArchiveType  # noqa: E402
from app.services import archive_entry_service  # noqa: E402

# 回填时的「操作人」：写进审计（`maintenance_item` 的 create 审计）。用系统管理员。
OPERATOR_USERNAME = "admin"


async def _operator(session) -> Principal:
    row = (
        await session.execute(
            text(
                """
                select u.id, u.username, u.real_name, u.college_id, u.department_id
                from sys_user u where u.username = :name limit 1
                """
            ),
            {"name": OPERATOR_USERNAME},
        )
    ).first()
    if row is None:
        raise SystemExit(f"找不到操作人 {OPERATOR_USERNAME}")
    return Principal(
        user_id=int(row.id),
        username=str(row.username),
        real_name=str(row.real_name or row.username),
        college_id=row.college_id,
        department_id=row.department_id,
        roles=("SUPER_ADMIN",),
        permissions=frozenset(),
        scope_exception_org_ids=(),
        is_super=True,
    )


async def _targets(session) -> list[dict]:
    """零材料 + UPLOAD 栏目 + 未归档未作废未删除的项目档案。"""
    rows = (
        await session.execute(
            text(
                """
                select a.id, a.name, a.year, a.department_id, a.responsible_user_id,
                       a.uploader_id, c.code as cat_code, c.entry_mode
                from archive a
                join archive_category c on c.id = a.category_id
                where a.archive_type = 'PROJECT'
                  and a.deleted_at is null
                  and a.status not in ('archived', 'void')
                  and c.entry_mode = 'UPLOAD'
                  and not exists (
                      select 1 from maintenance_item mi where mi.archive_id = a.id
                  )
                order by a.department_id, a.year, a.id
                """
            )
        )
    ).all()
    return [dict(r._mapping) for r in rows]


async def main(apply: bool) -> int:
    factory = get_session_factory()
    async with factory() as session:
        targets = await _targets(session)
        print(f"待回填档案：{len(targets)} 条")
        if targets:
            by_dept = Counter((t["department_id"], t["year"]) for t in targets)
            for (dept, year), cnt in sorted(by_dept.items()):
                print(f"  组织 {dept} / 学年 {year}: {cnt} 条")
            print("  样例：" + "、".join(f"#{t['id']} {t['name']}" for t in targets[:5]))

        if not apply:
            print("\n[DRY-RUN] 未写入。确认无误后加 --apply。")
            return 0

        if not targets:
            print("没有需要回填的档案")
            return 0

        principal = await _operator(session)
        created = 0
        failed: list[tuple[int, str]] = []
        for t in targets:
            archive = await session.get(Archive, int(t["id"]))
            if archive is None:
                continue
            owner_id = int(t["responsible_user_id"] or t["uploader_id"] or 0)
            if not owner_id:
                failed.append((int(t["id"]), "没有负责人，无法归属"))
                continue
            try:
                await archive_entry_service.create_material(
                    session,
                    principal=principal,
                    archive=archive,
                    user_id=owner_id,
                    form_id=None,
                    title=str(t["name"]),
                    year=int(t["year"]),
                    term=0,
                    meta={"source": "phase238_backfill"},
                )
                created += 1
            except Exception as exc:  # noqa: BLE001 - 逐条尽力而为，失败清单最后汇总
                failed.append((int(t["id"]), f"{type(exc).__name__}: {exc}"[:160]))
        await session.commit()
        print(f"\n已补材料 {created} 条；失败 {len(failed)} 条")
        for aid, reason in failed[:20]:
            print(f"  #{aid} {reason}")
        return 0 if not failed else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="真的写入（默认 dry-run）")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.apply)))
