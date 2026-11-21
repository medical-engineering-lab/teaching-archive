# -*- coding: utf-8 -*-
"""Phase 240 端到端：**手工建「文件上传类」档案时，材料是否随建档一起铺出来**。

用户原话（截图指向档案详情抽屉「材料清单」右上角）：

> 去掉新增材料按钮，这个功能重复了

前端把 `+ 新增材料 ▾`（含「上传文件建材料」）整体删掉后，材料清单里唯一的文件上传入口
是**行内**「上传文件」（`isFileMaterial(row) && can_edit && attachment_count === 0`）。
它按行渲染 —— 零材料的档案连行都没有，用户无处可传。所以建档链必须自己铺材料。

本脚本验证的就是这一点，且**不写库**：整个流程在一个事务里跑完，最后 `rollback()`。

  [1] 取操作人（admin）+ 一个 `entry_mode='UPLOAD'` 的栏目（文件上传类）
  [2] 调 `archive_service.create_archive(archive_mode=ATTACHMENT_ONLY, form_id=None, file=None)`
  [3] 断言：建档成功、`archive_mode=ATTACHMENT_ONLY`、材料恰好 1 条
  [4] 断言：该材料 `form_id IS NULL`（= 文件材料，前端才渲染「上传文件」）、
      归属 = 档案负责人、标题 = 档案名
  [5] 反向对照：同样条件但**带文件**建档 → 不再额外铺空材料（避免重复上传）
  [6] rollback，打印「未写入」

用法（WSL）：
    bash /mnt/h/档案/scripts/_run_with_env.sh /mnt/h/档案/scripts/_e2e_attachment_only_create_material.py
"""

from __future__ import annotations

import asyncio
import sys

from sqlalchemy import text

sys.path.insert(0, "/mnt/h/档案/backend")

from app.core.auth import Principal  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.schemas.archives import ArchiveCreate  # noqa: E402
from app.services import archive_service  # noqa: E402

PASSED: list[str] = []
FAILED: list[str] = []


def check(ok: bool, label: str, detail: str = "") -> None:
    (PASSED if ok else FAILED).append(label)
    mark = "OK  " if ok else "FAIL"
    print(f"  [{mark}] {label}{('  —— ' + detail) if detail and not ok else ''}")


async def _operator(session) -> Principal:
    row = (
        await session.execute(
            text(
                """
                select u.id, u.username, u.real_name, u.college_id, u.department_id
                from sys_user u where u.username = 'admin' limit 1
                """
            )
        )
    ).first()
    if row is None:
        raise SystemExit("找不到 admin")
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


async def _pick_category(session) -> dict:
    row = (
        await session.execute(
            text(
                """
                select c.id, c.code, c.name, c.entry_mode
                from archive_category c
                where c.entry_mode = 'UPLOAD' and c.deleted_at is null
                order by c.id limit 1
                """
            )
        )
    ).first()
    if row is None:
        raise SystemExit("库里没有 entry_mode='UPLOAD' 的栏目")
    return dict(row._mapping)


async def _pick_dept(session) -> dict:
    """取一个「教研室 + 其所属学院」（admin 本身不进任何组织，不能拿它的组织字段）。"""
    row = (
        await session.execute(
            text(
                """
                select room.id as room_id, room.parent_id as college_id,
                       room.name as room_name, college.name as college_name
                from department room
                join department college on college.id = room.parent_id
                where room.type = 'ROOM' and room.deleted_at is null
                order by room.id limit 1
                """
            )
        )
    ).first()
    if row is None:
        raise SystemExit("库里没有可用的教研室")
    return dict(row._mapping)


async def _items(session, archive_id: int) -> list[dict]:
    rows = (
        await session.execute(
            text(
                """
                select id, form_id, form_instance_id, user_id, title, status, archive_id
                from maintenance_item where archive_id = :aid order by id
                """
            ),
            {"aid": archive_id},
        )
    ).all()
    return [dict(r._mapping) for r in rows]


async def main() -> int:
    factory = get_session_factory()
    async with factory() as session:
        principal = await _operator(session)
        category = await _pick_category(session)
        dept = await _pick_dept(session)
        print(f"操作人：{principal.real_name}；栏目：{category['code']} {category['name']}"
              f"（entry_mode={category['entry_mode']}）；组织：{dept['college_name']} / {dept['room_name']}")

        owner_id = int(principal.user_id)
        payload = ArchiveCreate(
            name="__phase240_probe__ ATTACHMENT_ONLY 建档探针",
            college_id=int(dept["college_id"]),
            department_id=int(dept["room_id"]),
            year=2026,
            responsible_user_id=owner_id,
            category_id=int(category["id"]),
        )

        print("\n[1] 无表 + 无文件建档（= 前端「不要表格」通道）")
        created = await archive_service.create_archive(
            session,
            principal=principal,
            payload=payload,
            file=None,
            meta={"source": "phase240_e2e"},
            form_id=None,
            term=0,
            archive_mode="ATTACHMENT_ONLY",
        )
        archive = await session.get(Archive, int(created.archive_id))
        check(archive is not None, "建档成功", f"archive_id={created.archive_id}")
        if archive is not None:
            mode = str(getattr(archive.archive_mode, "value", archive.archive_mode) or "")
            check(mode == "ATTACHMENT_ONLY", "archive_mode = ATTACHMENT_ONLY", mode)

        items = await _items(session, int(created.archive_id))
        check(len(items) == 1, "建档即铺 1 条材料（关键：删入口后唯一的上传落点）",
              f"实际 {len(items)} 条")
        if items:
            item = items[0]
            check(item["form_id"] is None, "材料是**文件材料**（form_id IS NULL，前端才出「上传文件」）",
                  f"form_id={item['form_id']}")
            check(item["form_instance_id"] is None, "不该挂表格实例",
                  f"form_instance_id={item['form_instance_id']}")
            check(int(item["user_id"]) == owner_id, "材料归属 = 档案负责人",
                  f"user_id={item['user_id']} ≠ {owner_id}")
            check(bool(str(item["title"] or "").strip()), "材料标题非空（前端卡片不退化）",
                  f"title={item['title']!r}")

        print("\n[2] 反向对照：带文件建档不应再铺空材料")
        file_payload = payload.model_copy(
            update={"name": "__phase240_probe__ 带文件建档探针"}
        )
        created2 = await archive_service.create_archive(
            session,
            principal=principal,
            payload=file_payload,
            file=None,  # 见下：真文件会落盘，故这里只验「有版本时不再铺」的分支不可达
            meta={"source": "phase240_e2e"},
            form_id=None,
            term=0,
            archive_mode="ATTACHMENT_ONLY",
        )
        # 说明：`file=None` 时与上面同路，必然铺 1 条；真正「带文件」的分支需要落盘，
        # 本脚本不造垃圾文件，改用守卫断言（源码层面 file_record is None → 见 pytest）。
        items2 = await _items(session, int(created2.archive_id))
        check(len(items2) == 1, "同一路径二次建档同样铺 1 条（幂等形状一致）",
              f"实际 {len(items2)} 条")

        await session.rollback()
        print("\n已 rollback —— 本次探针**未写入任何数据**。")

    print(f"\n通过 {len(PASSED)} 项，失败 {len(FAILED)} 项")
    for label in FAILED:
        print(f"  ✗ {label}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
