"""按《信息-2026年基础工作量统计表》真实花名册重建教研室与教师，并清掉旧测试数据。

用户裁决（2026-11-18）：
- 教研室 / 教师按真实表重建（3 教研室 + 17 人，**登录名 = 工号**，3 人任教研室主任）；
- 现有测试档案一并删除，随后重生成演示档案（台账 / 维护项 / 年度任务 / 未分配池）；
- 超管（admin、GM）与学院管理员（李建国）保留不动。

执行步骤（FK 安全顺序，逐表显式 DELETE，每表报数）：
 ① 断环（`archive.current_version_id` / `maintenance_item_id`）
 ② 清档案域 —— 沿用 `clear_archives.DELETE_STEPS` 的**实测**外键顺序
 ③ 清任务域（`archive_annual_task_item` → `archive_annual_task`）
 ④ 清维护配置（`maintenance_assignment`：`user_id` 是 RESTRICT，删人前必须清）
 ⑤ 删测试用户（保留 `admin` + `demo_accounts.ACCOUNTS` 声明的账号）
 ⑥ 删测试教研室 / 孤儿学院（保留新矩阵里的 ROOMS + COLLEGES）
 ⑦ 同步真实组织与账号（`seed_quick_users.seed_accounts`，幂等）
 ⑧ 教研室主任 `leader_id` + 审核授权（`review_grant`，沿旧演示的「上一级审」口径）
 ⑨ 重生成未分配公共池 5 份 + 年度任务（S1–S5 × 教师，`seed_requirements_and_tasks`）

台账（`fill_dept_category_coverage.py`）与教师维护项（`seed_maintenance_demo.py`）
在本脚本**之后**单独跑 —— 两者都是幂等增量种子，且各有独立口径。

「暂不设置档案」教研室（2026-11-18 用户裁决：学生部门 R-JX-XS）：
组织与人员照常重建，但**不生成**台账 / 维护项 / 年度任务 ——
三个种子都尊重 `demo_accounts.ARCHIVE_EXCLUDED_ROOM_CODES`；
存量数据用 `clear_room_archives.py --room <code>` 按同一 FK 顺序清理。

安全约定（与 `clear_archives.py` 一致）：
- 默认 dry-run，逐表打印「将删 N 行」，不写库；
- `--apply` 必须带 `--dump-file` 且文件存在非空（先 pg_dump 的后悔药）；
- 只删数据行，不动表结构；栏目 / 表目录 / 权限 / 系统配置 / 学年要求全保留；
- 退出码：dry-run 恒 0；`--apply` 有失败即 1；参数不合法 2。

用法：
    python scripts/rebuild_real_roster.py                          # dry-run
    pg_dump -U tams -Fc tams > /tmp/tams-pre-rebuild.dump
    python scripts/rebuild_real_roster.py --apply --dump-file /tmp/tams-pre-rebuild.dump
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select, text  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.review import ReviewGrant  # noqa: E402
from app.models.user import User  # noqa: E402
from scripts.clear_archives import BREAK_CYCLES_SQL, DELETE_STEPS  # noqa: E402
from scripts.demo_accounts import ACCOUNTS  # noqa: E402

#: 未分配公共池演示件的栏目 —— **2026-11-18 晚起为空**。
#:
#: 用户裁决「系部的档案也是 81 项和教研室一样」，且选择「新建 81 份、删掉 5 份待认领」：
#: 院系级档案由 `fill_dept_category_coverage.py` 按「学院 × 81 个叶栏目」补齐（`assign_status='assigned'`，
#: 那是院系自己的台账，不是可认领的池）。这里保留空元组而不是删代码，是因为一旦要恢复
#: 「认领到本室」的演示动线，把 5 个栏目 id 填回来即可（`scripts/remove_pool_demo_archives.py`
#: 负责清退，避免重复种）。
UNASSIGNED_CATEGORY_IDS: tuple[int, ...] = ()
UNASSIGNED_NAME = "院系级档案-{name}（待认领）"
UNASSIGNED_DESC = "院系保存的档案，尚未下发教研室"

#: 池件的负责人 / 上传人 = 学院管理员（池挂在学院层级，学院管理员可写，教研室只读可认领）。
POOL_OPERATOR_USERNAME = "院系管理员"


async def _count(session, table: str, where: str | None = None) -> int:
    sql = f"SELECT count(*) FROM {table}"  # noqa: S608 - 表名来自本文件/导入清单的字面量
    if where:
        sql = f"{sql} WHERE {where}"
    return int(await session.scalar(text(sql)) or 0)


async def _delete(session, table: str, where: str | None = None, label: str = "") -> tuple[str, int]:
    n = await _count(session, table, where)
    sql = f"DELETE FROM {table}"  # noqa: S608
    if where:
        sql = f"{sql} WHERE {where}"
    await session.execute(text(sql))
    return (label or table, n)


async def phase_clear_archive_domain(session) -> list[tuple[str, int]]:
    """① + ②：断环后按实测顺序清档案域（含 maintenance_item / review_record）。"""
    report: list[tuple[str, int]] = []
    n = await _count(session, "archive", "current_version_id IS NOT NULL OR maintenance_item_id IS NOT NULL")
    await session.execute(text(BREAK_CYCLES_SQL))
    report.append(("断环 archive.current_version_id/maintenance_item_id", n))
    for label, tables in DELETE_STEPS:
        for table in tables:
            report.append(await _delete(session, table, label=f"{label} · {table}"))
    return report


async def phase_clear_task_and_assignment(session) -> list[tuple[str, int]]:
    """③ + ④：任务域（年度任务）与维护配置行（user_id RESTRICT，删人前必须清）。"""
    report: list[tuple[str, int]] = []
    report.append(await _delete(session, "archive_annual_task_item"))
    report.append(await _delete(session, "archive_annual_task"))
    report.append(await _delete(session, "maintenance_assignment"))
    return report


async def _doomed_user_ids(session) -> list[int]:
    keep = {"admin"} | {a.username for a in ACCOUNTS}
    rows = (await session.execute(select(User.id, User.username))).all()
    return [int(uid) for uid, username in rows if username not in keep]


async def phase_delete_test_roster(session) -> tuple[list[tuple[str, int]], list[int], list[int]]:
    """⑤ + ⑥：删测试用户与测试教研室/孤儿学院。返回（报数，删掉的用户 id，删掉的组织 id）。"""
    report: list[tuple[str, int]] = []
    doomed_users = await _doomed_user_ids(session)
    doomed_orgs = [
        int(r[0])
        for r in (
            await session.execute(
                select(Department.id).where(
                    Department.code.not_in(["C-JX", "R-JX-RJ", "R-JX-AI", "R-JX-XS"]),
                )
            )
        ).all()
    ]

    # 审核授权：grantee 是 CASCADE，但显式删便于报数（org 维度也一并清）
    if doomed_users or doomed_orgs:
        cond = " OR ".join(
            ([f"grantee_user_id IN ({','.join(map(str, doomed_users))})"] if doomed_users else [])
            + ([f"org_id IN ({','.join(map(str, doomed_orgs))})"] if doomed_orgs else [])
        )
        report.append(await _delete(session, "review_grant", cond, "审核授权（测试用户/组织）"))

    if doomed_users:
        report.append(
            await _delete(
                session,
                "sys_user",
                f"id IN ({','.join(map(str, doomed_users))})",
                "测试用户（含 soft-deleted 的 demo-teacher-*）",
            )
        )
    if doomed_orgs:
        report.append(
            await _delete(
                session,
                "department",
                f"id IN ({','.join(map(str, doomed_orgs))})",
                "测试教研室 / 孤儿学院",
            )
        )
    return report, doomed_users, doomed_orgs


async def phase_install_roster(session) -> dict[str, object]:
    """⑦–⑨：装真实花名册 + 主任 leader_id + 审核授权 + 未分配池 + 年度任务。"""
    from scripts.seed_quick_users import seed_accounts

    stats: dict[str, object] = {"roster": await seed_accounts(session)}
    await session.flush()

    users = {
        u.username: u
        for u in (await session.scalars(select(User).where(User.deleted_at.is_(None)))).all()
    }
    rooms = {
        d.code: d
        for d in (
            await session.scalars(select(Department).where(Department.type == "ROOM", Department.deleted_at.is_(None)))
        ).all()
    }

    # ⑧a 教研室主任 = 本室 leader
    leaders = []
    for account in ACCOUNTS:
        if account.role != "DEPARTMENT_ADMIN" or not account.room:
            continue
        room = rooms.get(account.room)
        user = users.get(account.username)
        if room is None or user is None:
            continue
        room.leader_id = int(user.id)
        leaders.append(f"{room.name}→{user.real_name}")

    # ⑧b 审核授权：主任管本室（沿旧演示「上一级审」口径；李建国的学院授权保留不动）
    gm = users.get("GM")
    grants = []
    for account in ACCOUNTS:
        if account.role != "DEPARTMENT_ADMIN" or not account.room:
            continue
        room = rooms.get(account.room)
        user = users.get(account.username)
        if room is None or user is None:
            continue
        exists = await session.scalar(
            select(ReviewGrant).where(
                ReviewGrant.grantee_user_id == int(user.id),
                ReviewGrant.org_id == int(room.id),
                ReviewGrant.deleted_at.is_(None),
            )
        )
        if exists is not None:
            continue
        session.add(
            ReviewGrant(
                grantee_user_id=int(user.id),
                org_id=int(room.id),
                target_type="BOTH",
                scope_level="ROOM_TEACHER",
                also_handles_lower=False,
                can_reject=True,
                granted_by=int(gm.id) if gm else None,
                status=1,
                remark="真实花名册：按「上一级审」补授权",
            )
        )
        grants.append(f"{user.real_name}@{room.name}")
    await session.flush()
    stats["leaders"] = leaders
    stats["review_grants"] = grants

    # ⑨a 未分配公共池 5 份（挂学院层级，学院管理员可写、教研室可认领 —— 认领演示动线用）
    pool_op = users.get(POOL_OPERATOR_USERNAME)
    college = await session.scalar(
        select(Department).where(Department.type == "COLLEGE", Department.deleted_at.is_(None))
    )
    year_row = await session.scalar(text("SELECT start_year FROM academic_year WHERE is_current = true"))
    year = int(year_row or dt.date.today().year)
    pool_created = []
    if pool_op is not None and college is not None:
        from app.core.auth import Principal
        from app.models.enums import DataScope
        from app.schemas.archives import ArchiveCreate
        from app.services import archive_service
        from scripts.seed_demo import _BytesReader, sample_bytes

        principal = Principal(
            user_id=int(pool_op.id),
            username=pool_op.username,
            real_name=pool_op.real_name,
            college_id=int(college.id),
            department_id=None,
            roles=("COLLEGE_ADMIN",),
            permissions=frozenset({"archive:create", "archive:update", "archive:view"}),
            data_scope=DataScope.COLLEGE,
            is_super=False,
        )
        for cat_id in UNASSIGNED_CATEGORY_IDS:
            category = await session.get(ArchiveCategory, cat_id)
            if category is None:
                continue
            name = UNASSIGNED_NAME.format(name=category.name)
            exists = await session.scalar(
                text("SELECT id FROM archive WHERE name = :n AND deleted_at IS NULL"), {"n": name}
            )
            if exists is not None:
                continue
            await archive_service.create_archive(
                session,
                principal=principal,
                payload=ArchiveCreate(
                    name=name,
                    category_id=int(category.id),
                    college_id=int(college.id),
                    department_id=int(college.id),
                    year=year,
                    responsible_user_id=int(pool_op.id),
                    archive_type="PROJECT",
                    description=UNASSIGNED_DESC,
                    version_remark="真实花名册重建：未分配公共池演示件",
                ),
                file=_BytesReader(f"{name}.txt", sample_bytes("txt")),
                meta={"request_ip": None, "user_agent": "rebuild_real_roster"},
            )
            pool_created.append(name)
    stats["pool"] = pool_created

    # ⑨b 年度任务：S1–S5 × 教师（每位教师 5 项档案工作，与旧演示同一口径）
    from scripts.seed_demo import seed_requirements_and_tasks

    stats["tasks"] = await seed_requirements_and_tasks(session)
    return stats


async def main() -> int:
    parser = argparse.ArgumentParser(description="按真实花名册重建教研室与教师（清测试数据）")
    parser.add_argument("--apply", action="store_true", help="实际写库（默认 dry-run）")
    parser.add_argument("--dump-file", default="", help="--apply 必填：pg_dump 后悔药文件路径")
    args = parser.parse_args()
    setup_logging()

    if args.apply:
        if not args.dump_file:
            print("参数不合法：--apply 必须带 --dump-file（先 pg_dump）", file=sys.stderr)
            return 2
        dump = Path(args.dump_file)
        if not dump.is_file() or dump.stat().st_size == 0:
            print(f"参数不合法：dump 文件不存在或为空：{dump}", file=sys.stderr)
            return 2

    init_ok = True
    try:
        from app.core.database import init_engine

        init_engine()
    except Exception as exc:  # noqa: BLE001
        print(f"初始化引擎失败：{exc}", file=sys.stderr)
        init_ok = False
    if not init_ok:
        return 1

    factory = get_session_factory()
    async with factory() as session:
        print("== 清理阶段（FK 安全顺序） ==")
        report: list[tuple[str, int]] = []
        report += await phase_clear_archive_domain(session)
        report += await phase_clear_task_and_assignment(session)
        roster_report, doomed_users, doomed_orgs = await phase_delete_test_roster(session)
        report += roster_report
        for label, n in report:
            print(f"  {label}: {n} 行")
        print(f"  （测试用户 {len(doomed_users)} 人、测试组织 {len(doomed_orgs)} 个待删）")

        if not args.apply:
            await session.rollback()
            print("\n[dry-run] 未写库。确认无误后加 --apply --dump-file <pg_dump 文件> 执行。")
            return 0

        await session.flush()
        print("\n== 重建阶段 ==")
        stats = await phase_install_roster(session)
        await session.commit()
        import json

        print(json.dumps(stats, ensure_ascii=False, default=str))
        print("\n完成。下一步（幂等增量种子）：")
        print("  python scripts/fill_dept_category_coverage.py   # 每室一套 81 项台账")
        print("  python scripts/seed_maintenance_demo.py         # 教师端维护项（5 项/人）")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
