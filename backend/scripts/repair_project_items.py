"""修复项目档案维护项的历史脏数据（缺配置行 / 丢表格）。

背景（2026-10-05 线上实测发现）：
- `create_project` 旧实现按 (user_id, form_id) 复用历史配置行，`item_create`
  的「一个配置行只能有一条维护项」会直接返回**别的项目**的维护项，
  导致新项目拿不到带表维护项，退化成一条 assignment_id/form_id 都为空的
  「仅附件」可见性项；
- 而「我维护的档案」按 maintenance_assignment 查询 → 这些项目永远不显示。

本脚本做三件事（幂等，可重复执行）：
1. 按 `archive_member.assigned_scope` 把 form_id 为空的项目维护项补回表格；
2. 给 assignment_id 为空的项目维护项补一条**自己**的配置行；
3. scope 里有表但没有维护项的，补建维护项 + 配置行；完全没有维护项的成员补可见性项 + 配置行。

用法（容器内，先 dry-run 看统计，再 --apply）：
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
      python scripts/repair_project_items.py
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \
      python scripts/repair_project_items.py --apply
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
from app.models.archive import Archive, ArchiveMember  # noqa: E402
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem  # noqa: E402
from app.models.user import User as SysUser  # noqa: E402
from app.repositories import maintenance_repository as repo  # noqa: E402

SOURCE_REASON = "项目档案维护项修复（配置行/表格回填）"


def _scope_forms(member: ArchiveMember) -> list[tuple[int, int | None]]:
    """从 assigned_scope 取 (form_id, entry_id) 去重列表。"""
    out: list[tuple[int, int | None]] = []
    seen: set[int] = set()
    for raw in member.assigned_scope or []:
        if not isinstance(raw, dict):
            continue
        fid = raw.get("form_id")
        if fid is None:
            continue
        fid = int(fid)
        if fid in seen:
            continue
        seen.add(fid)
        entry = raw.get("entry_id")
        out.append((fid, int(entry) if entry is not None else None))
    return out


async def _new_assignment(
    session: Any,
    *,
    user_id: int,
    form_id: int | None,
    entry_id: int | None,
    year: int,
    term: int,
    deadline: Any,
    remark: str | None,
) -> MaintenanceAssignment:
    assignment = await repo.assignment_create(
        session,
        department_task_id=None,
        source_type="DEPARTMENT_CONFIG",
        source_reason=SOURCE_REASON,
        user_id=int(user_id),
        form_id=form_id,
        form_version_id=None,
        entry_id=entry_id,
        year=int(year),
        term=int(term),
        copies=1,
        required=False,
        deadline=deadline,
        effective_from=None,
        effective_to=None,
        status="active",
        created_by=None,
        remark=remark,
    )
    await session.flush()
    return assignment


async def repair(apply: bool) -> dict[str, int]:
    stats = {
        "archives": 0,
        "members": 0,
        "form_filled": 0,
        "assignment_fixed": 0,
        "items_created": 0,
        "visibility_created": 0,
    }
    factory = get_session_factory()
    async with factory() as session:
        archives = (
            await session.scalars(
                select(Archive).where(
                    Archive.archive_type == "PROJECT",
                    Archive.deleted_at.is_(None),
                )
            )
        ).all()
        for archive in archives:
            stats["archives"] += 1
            members = (
                await session.scalars(
                    select(ArchiveMember).where(ArchiveMember.archive_id == int(archive.id))
                )
            ).all()
            for member in members:
                stats["members"] += 1
                items = (
                    await session.scalars(
                        select(MaintenanceItem).where(
                            MaintenanceItem.archive_id == int(archive.id),
                            MaintenanceItem.user_id == int(member.user_id),
                            MaintenanceItem.status != "cancelled",
                        )
                    )
                ).all()
                items = list(items)
                scope = _scope_forms(member)
                claimed: set[int] = set()

                # 1) scope 里有表：优先把「无表项」补成对应表格
                for form_id, entry_id in scope:
                    hit = next(
                        (i for i in items if i.form_id is not None and int(i.form_id) == form_id),
                        None,
                    )
                    if hit is not None:
                        claimed.add(int(hit.id))
                        continue
                    blank = next(
                        (
                            i
                            for i in items
                            if i.form_id is None and int(i.id) not in claimed
                        ),
                        None,
                    )
                    if blank is not None:
                        blank.form_id = form_id
                        blank.entry_id = entry_id
                        claimed.add(int(blank.id))
                        stats["form_filled"] += 1

                # 2) 每条 item 必须有配置行
                for item in items:
                    if item.assignment_id is None:
                        assignment = await _new_assignment(
                            session,
                            user_id=int(item.user_id),
                            form_id=item.form_id,
                            entry_id=item.entry_id,
                            year=int(item.year),
                            term=int(item.term),
                            deadline=item.deadline,
                            remark=item.remark,
                        )
                        item.assignment_id = int(assignment.id)
                        stats["assignment_fixed"] += 1

                # 3) scope 里有表但还没维护项 → 补建
                #    已归档/已撤销的项目只回填既有项，不凭空补新维护项。
                archive_status = str(getattr(archive.status, "value", archive.status))
                if archive_status not in ("archived", "void"):
                    for form_id, entry_id in scope:
                        exists = any(
                            i.form_id is not None and int(i.form_id) == form_id for i in items
                        )
                        if exists:
                            continue
                        user = await session.get(SysUser, int(member.user_id))
                        assignment = await _new_assignment(
                            session,
                            user_id=int(member.user_id),
                            form_id=form_id,
                            entry_id=entry_id,
                            year=int(archive.year),
                            term=0,
                            deadline=None,
                            remark=None,
                        )
                        await repo.item_create(
                            session,
                            assignment_id=int(assignment.id),
                            form_id=form_id,
                            form_version_id=None,
                            entry_id=entry_id,
                            user_id=int(member.user_id),
                            college_id=int(
                                (user.college_id if user else None)
                                or archive.college_id
                                or archive.department_id
                                or 1
                            ),
                            department_id=int(
                                (user.department_id if user else None)
                                or archive.department_id
                                or archive.college_id
                                or 1
                            ),
                            year=int(archive.year),
                            term=0,
                            status="pending",
                            source_type="DEPARTMENT_CONFIG",
                            deadline=None,
                            archive_id=int(archive.id),
                        )
                        await session.flush()
                        stats["items_created"] += 1

                if archive_status not in ("archived", "void") and not items and not scope:
                    user = await session.get(SysUser, int(member.user_id))
                    assignment = await _new_assignment(
                        session,
                        user_id=int(member.user_id),
                        form_id=None,
                        entry_id=None,
                        year=int(archive.year),
                        term=0,
                        deadline=None,
                        remark=None,
                    )
                    await repo.item_create(
                        session,
                        assignment_id=int(assignment.id),
                        form_id=None,
                        form_version_id=None,
                        entry_id=None,
                        user_id=int(member.user_id),
                        college_id=int(
                            (user.college_id if user else None)
                            or archive.college_id
                            or archive.department_id
                            or 1
                        ),
                        department_id=int(
                            (user.department_id if user else None)
                            or archive.department_id
                            or archive.college_id
                            or 1
                        ),
                        year=int(archive.year),
                        term=0,
                        status="pending",
                        source_type="DEPARTMENT_CONFIG",
                        deadline=None,
                        archive_id=int(archive.id),
                    )
                    await session.flush()
                    stats["visibility_created"] += 1

        if apply:
            await session.commit()
        else:
            await session.rollback()
    return stats


async def main() -> None:
    parser = argparse.ArgumentParser(description="修复项目档案维护项历史脏数据")
    parser.add_argument("--apply", action="store_true", help="真正写库；缺省只 dry-run")
    args = parser.parse_args()
    stats = await repair(apply=bool(args.apply))
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] " + ", ".join(f"{k}={v}" for k, v in stats.items()))


if __name__ == "__main__":
    asyncio.run(main())
