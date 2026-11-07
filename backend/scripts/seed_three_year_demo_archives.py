"""Phase 124 阶段 2：三年模拟档案（`DEMO-` 前缀）—— **走服务层建档入口**，不再直插 `archive` 表。

为什么要改造
------------
旧版（Phase 97 §5.3）用 `archive = Archive(...)` 直接插库 —— 建出来的是**空壳档案**：
没有材料清单、没有负责人成员、没有表与人的分配、没有截止日期语义。演示「材料清单 / 删除分级 /
审核退回」时全是空表。本版改为**调用真实建档入口**：

    维护档案 → maintenance_chain_service.create_assignments（:573）
                再走 start_fill_item（:2892）落档案 + 开表单实例
    项目档案 → maintenance_chain_service.create_project（:4206）建壳
                再走 configure_project（:5801）「逐表逐人」分配

目标规模（用户已定）
--------------------

    3 学年 × 50 份/学年 = **150 份档案**
      维护档案 25/学年 × 1 表 × 1 人 →  25 材料/学年
      项目档案 25/学年 × 1 表 × 3 人 →  75 材料/学年
      每学年 50 档案 / 100 材料 ｜ 3 学年 150 档案 / **300 材料** / 225 成员

规模口径的实测依据（**不是估算**）
---------------------------------
```sql
-- 一份档案 ──1:1── 一张表；──1:N── N 份材料（N = 该表负责人数）
select a.archive_type, count(distinct a.id) archives, count(m.id) materials
from archive a left join maintenance_item m on m.archive_id = a.id group by 1;
```
2026-10-16 线上：`MAINTENANCE 25 档 / 30 材料`（其中 21 档正好是「1 表 × 1 人 = 1 材料」）、
`PROJECT 25 档 / 71 材料`（其中 21 档正好是「1 表 × 3 人 = 3 材料」）⇒ 30 + 71 = **101**，
与 `maintenance_item` 总数逐条吻合。本脚本按该模型生成，故 `25×1×3 + 25×3×3 = 300`。

组织与表（**都从库里读，不新造、不估算**）
------------------------------------------
- 学年：取 `academic_year.start_year`（线上实测只有 **2025 / 2026 / 2027** 三个，
  故不能按「今年 -2/-1/0」硬算 —— 未配置的学年 `resolve_deadline(strict=True)` 会 400）；
- 教研室：取 `department.type='ROOM'` 中**在职用户 ≥3 人**的室（实测 **7 个室 / 4 个学院**）。
  ≥3 人不是随便定的：① 项目要 3 人同室（逐表逐人）；② 维护档案跨学年要换负责人 —— 见下条；
- 表：取 `archive_form` 前 25 张，**每年用同一批**（便于按学年横向对比）。

跨学年为什么必须换负责人（实测约束）
------------------------------------
`create_assignments` 的判重是「同 (教师, 表, department_task_id) 且任务为空」——
**不含 year**（`uq_maintenance_assignment` 也是 `(department_task_id, user_id, form_id)`）。
若 3 个学年都用同一 (负责人, 表)，第 2/3 学年会被判为「已存在」而**跳过**，建不出档案。
本脚本按 `(i // 室数 + 学年序) % 室人数` 轮换负责人 ⇒ 同一张表在不同学年落在**不同人**名下。

幂等
----
- 维护档案：幂等键 **`series_key`**（`MAINT:college=…:department=…:owner=…:category=…:form=…:year=…`，
  由 `build_series_key` 算出，与服务层同一真源）；
- 项目档案：幂等键 **`archive_no`**（本脚本写死 `DEMO-P-{学年}-{序号}`，手工编号走
  `create_archive` 既有的「格式 + 唯一」校验通道）。

审计：建档写 `operation_type=seed_demo_archive`；`--cleanup` 软删写 `cleanup_demo_archive`。

用法（**默认 dry-run**）
------------------------

    # dry-run（默认）：打印将建的档案/材料数、组织、表、负责人；不写库
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/seed_three_year_demo_archives.py
    # 落库（**先在主机 pg_dump**，且建议先跑 clear_archives.py 得到干净档案域）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/seed_three_year_demo_archives.py --apply
    # 清除（**只软删**，绝不硬删；硬清走 clear_archives.py）
    docker compose -f docker-compose.prod.yml exec -T -e PYTHONPATH=/app backend \\
      python scripts/seed_three_year_demo_archives.py --cleanup

退出码：`--apply` / `--cleanup` 存在失败行即返回 `1`，否则 `0`；dry-run 恒 `0`。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import or_, select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker  # noqa: E402

from app.core.auth import Principal  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.models.academic_year import AcademicYear  # noqa: E402
from app.models.archive import Archive  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.form import ArchiveForm  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.models.user import User as SysUser  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

# --------------------------------------------------------------------------- 口径（写死）

PREFIX = "DEMO-"
YEARS_SPAN = 3
PER_YEAR = 50
MAINT_PER_YEAR = 25
PROJ_PER_YEAR = 25

#: 项目建档之间的**最小间隔（秒）** —— 绕行服务层的一个真缺陷（**不是脚本 bug**）。
#:
#: `maintenance_chain_service.create_project`（`:4346`）把批次号写成
#: `PRJ-{学年}-{学院}-{int(now.timestamp())}`，而 `task_batch.batch_no` 有 **UNIQUE** 约束
#: ⇒ **同一秒内建两个同院项目必撞**（线上首跑实测：75 份项目档里 40 份
#: `IntegrityError: uq_task_batch_no`）。真人在界面上一秒只会点一次，所以线上几乎碰不到；
#: 脚本批量建必碰。**脚本侧让路**：不去复刻编号规则（那是服务层的事），只按秒错开。
PROJECT_SPACING_SECONDS = 1.05
PROJECT_MEMBERS = 3
#: 项目要 3 人同室；且维护档案跨学年要换人 ⇒ 室的可选池必须 ≥3（见文件头）
MIN_ROOM_USERS = 3
#: 表池大小 = 每学年的档案数（维护 25 + 项目 25 各取同一批 25 张）
FORM_POOL_SIZE = 25
ARCHIVE_MODE = "FORM_ONLY"
TERM = 0

KIND_MAINTENANCE = "maintenance"
KIND_PROJECT = "project"

ACTION_CREATE = "create"
ACTION_SKIP = "skip"

SEED_OPERATION = "seed_demo_archive"
CLEANUP_OPERATION = "cleanup_demo_archive"
DEMO_USERNAME = "system:demo-archives"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "archive"
META = {"request_ip": "127.0.0.1", "user_agent": "seed_three_year_demo_archives.py"}

Factory = async_sessionmaker[AsyncSession]


def is_demo_archive_no(value: object) -> bool:
    """编号是否带 `DEMO-` 前缀（项目档案的写死判据；维护档案编号由服务层生成 `M-…`）。"""
    return isinstance(value, str) and value.startswith(PREFIX)


# --------------------------------------------------------------------------- 纯函数 / 计划


@dataclass(frozen=True)
class RoomInfo:
    """一个可用教研室（≥ MIN_ROOM_USERS 名在职用户）。"""

    room_id: int
    room_name: str
    college_id: int
    college_name: str
    user_ids: tuple[int, ...]


@dataclass(frozen=True)
class FormInfo:
    form_id: int
    name: str
    category_id: int


@dataclass(frozen=True)
class PlannedArchive:
    """一条**目标档案**（纯值对象，不碰库）。"""

    kind: str
    year: int
    college_id: int
    room_id: int
    form_id: int
    owner_user_id: int
    #: 维护档案：幂等键；项目档案：空串
    series_key: str
    #: 项目档案：手工编号；维护档案：空串（由服务层生成）
    archive_no: str
    #: 项目：全部成员（含负责人）；维护：空元组
    member_user_ids: tuple[int, ...] = ()
    title: str = ""
    seq: int = 0
    action: str = ACTION_CREATE
    reason: str = ""


def pick_years(start_years: list[int], span: int = YEARS_SPAN) -> list[int]:
    """取**最后 span 个已配置学年**（升序）—— 线上只配置了 2025/2026/2027，不能按今年硬算。"""
    return sorted({int(y) for y in start_years})[-span:]


def pick_rooms(rooms: list[RoomInfo], *, min_users: int = MIN_ROOM_USERS) -> list[RoomInfo]:
    """筛出「在职用户 ≥ min_users」的教研室（按 id 升序，口径稳定）。"""
    return sorted((r for r in rooms if len(r.user_ids) >= min_users), key=lambda r: r.room_id)


def pick_forms(forms: list[FormInfo], size: int = FORM_POOL_SIZE) -> list[FormInfo]:
    """取表目录前 size 张（**每年用同一批**，便于按学年横向对比）。"""
    return sorted(forms, key=lambda f: f.form_id)[:size]


def build_plan(
    years: list[int], rooms: list[RoomInfo], forms: list[FormInfo]
) -> list[PlannedArchive]:
    """生成目标清单（纯函数，可直测）。

    - 维护档案：`room_i = rooms[i % 室数]`、`form_i = forms[i]`、
      `owner = room.user_ids[(i // 室数 + 学年序) % 室人数]`
      ⇒ 同年 (室, 表) 唯一、跨学年 (负责人, 表) 唯一（两条都是实测约束，见文件头）；
    - 项目档案：`room_j = rooms[j % 室数]`、`form_j = forms[j]`、
      成员 = 该室连续 3 人（负责人取第一个）。
    """
    from app.services.archive_entry_service import build_series_key

    plan: list[PlannedArchive] = []
    room_count = len(rooms)
    for k, year in enumerate(years):
        for i in range(MAINT_PER_YEAR):
            room = rooms[i % room_count]
            form = forms[i % len(forms)]
            owner = room.user_ids[(i // room_count + k) % len(room.user_ids)]
            plan.append(
                PlannedArchive(
                    kind=KIND_MAINTENANCE,
                    year=year,
                    college_id=room.college_id,
                    room_id=room.room_id,
                    form_id=form.form_id,
                    owner_user_id=owner,
                    series_key=build_series_key(
                        college_id=room.college_id,
                        department_id=room.room_id,
                        owner_user_id=owner,
                        category_id=form.category_id,
                        form_id=form.form_id,
                        year=year,
                    ),
                    archive_no="",
                    seq=i + 1,
                    title=f"模拟维护档案 {year} 第 {i + 1:02d} 份",
                )
            )
        for j in range(PROJ_PER_YEAR):
            room = rooms[j % room_count]
            form = forms[j % len(forms)]
            members = tuple(
                room.user_ids[(j + t) % len(room.user_ids)] for t in range(PROJECT_MEMBERS)
            )
            plan.append(
                PlannedArchive(
                    kind=KIND_PROJECT,
                    year=year,
                    college_id=room.college_id,
                    room_id=room.room_id,
                    form_id=form.form_id,
                    owner_user_id=members[0],
                    series_key="",
                    archive_no=f"{PREFIX}P-{year}-{j + 1:02d}",
                    member_user_ids=members,
                    seq=MAINT_PER_YEAR + j + 1,
                    title=f"模拟项目档案 {year} 第 {j + 1:02d} 份",
                )
            )
    return plan


def decide(plan: PlannedArchive, existing: set[str]) -> tuple[str, str]:
    """纯函数：`existing` 为**未软删**的幂等键集合（维护用 series_key，项目用 archive_no）。"""
    key = plan.series_key or plan.archive_no
    if key in existing:
        return ACTION_SKIP, "幂等键已存在（未软删，跳过）"
    return ACTION_CREATE, "新建"


# --------------------------------------------------------------------------- 只读上下文


async def load_academic_years(session: AsyncSession) -> list[int]:
    rows = (
        await session.execute(
            select(AcademicYear.start_year)
            .where(AcademicYear.deleted_at.is_(None))
            .order_by(AcademicYear.start_year)
        )
    ).scalars().all()
    return [int(y) for y in rows]


async def load_rooms(session: AsyncSession) -> list[RoomInfo]:
    """读组织：`type='ROOM'` + 其父 `COLLEGE` + 室内在职用户（只读）。"""
    depts = (
        await session.execute(
            select(Department.id, Department.name, Department.type, Department.parent_id).where(
                Department.deleted_at.is_(None)
            )
        )
    ).all()
    colleges = {int(d.id): str(d.name) for d in depts if str(d.type) == "COLLEGE"}
    users = (
        await session.execute(
            select(SysUser.id, SysUser.department_id)
            .where(SysUser.deleted_at.is_(None), SysUser.department_id.is_not(None))
            .order_by(SysUser.id)
        )
    ).all()
    by_room: dict[int, list[int]] = {}
    for uid, dept_id in users:
        by_room.setdefault(int(dept_id), []).append(int(uid))
    rooms: list[RoomInfo] = []
    for d in depts:
        if str(d.type) != "ROOM":
            continue
        room_id = int(d.id)
        college_id = int(d.parent_id or 0)
        rooms.append(
            RoomInfo(
                room_id=room_id,
                room_name=str(d.name),
                college_id=college_id,
                college_name=colleges.get(college_id, f"#{college_id}"),
                user_ids=tuple(by_room.get(room_id, [])),
            )
        )
    return rooms


async def load_forms(session: AsyncSession) -> list[FormInfo]:
    rows = (
        await session.execute(
            select(ArchiveForm.id, ArchiveForm.name, ArchiveForm.category_id).order_by(
                ArchiveForm.id
            )
        )
    ).all()
    return [
        FormInfo(form_id=int(r.id), name=str(r.name), category_id=int(r.category_id or 0))
        for r in rows
    ]


async def resolve_super_user_id(session: AsyncSession, override: int | None) -> int:
    """种子操作主体：超管 id（`sys_user_role` + `sys_role.code='SUPER_ADMIN'`）。"""
    if override:
        return int(override)
    from app.models.user import Role, UserRole

    found = await session.scalar(
        select(SysUser.id)
        .join(UserRole, UserRole.user_id == SysUser.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.code == "SUPER_ADMIN", SysUser.deleted_at.is_(None))
        .order_by(SysUser.id)
        .limit(1)
    )
    if found is None:
        raise RuntimeError("库里找不到 SUPER_ADMIN 账号，请用 --principal-user-id 显式指定")
    return int(found)


async def _user_principal(session: AsyncSession, user_id: int) -> Principal:
    """按负责人本人构造请求主体 —— `start_fill_item` 走 `_load_mine`（只允许本人的维护项）。"""
    user = await session.get(SysUser, int(user_id))
    if user is None or user.deleted_at is not None:
        raise RuntimeError(f"用户 {user_id} 不存在或已删除")
    return Principal(
        user_id=int(user.id),
        username=str(user.username),
        real_name=str(user.real_name or user.username),
        college_id=int(user.college_id) if user.college_id else None,
        department_id=int(user.department_id) if user.department_id else None,
        is_super=False,
    )


async def _super_principal(session: AsyncSession, super_id: int) -> Principal:
    """操作主体：**照请求链加载**（`identity_repository` → `build_principal`），不手搓。

    为什么不能手搓 `Principal(..., is_super=True)`（**线上首跑才暴露的坑**）：
    服务层的**数据范围**判据只看 `principal.data_scope`（`archive_service._validate_responsible`
    的 `== DataScope.ALL` 分支），而 `Principal.data_scope` 的**默认值是 `SELF`** ——
    手搓出来的「超管」会在「负责人校验」被判越权，项目档案 **25/25 全失败**
    （实测 `BusinessError: 负责人超出数据范围`）。真实请求链是
    `load_principal` → `build_principal`（`app/core/auth.py:134`，由角色推出 data_scope：
    `SUPER_ADMIN → ALL`，见 `auth.py:89`）—— **照抄那条链**，免得服务层以后再加判据
    又要回来补字段。
    """
    from app.core.auth import build_principal
    from app.repositories import identity_repository

    user = await identity_repository.get_user_with_roles_permissions(session, int(super_id))
    if user is None:
        raise RuntimeError(f"超管用户 {super_id} 不存在或已删除")
    return build_principal(user)


async def _existing_keys(session: AsyncSession, plan: list[PlannedArchive]) -> set[str]:
    """读**未软删**的幂等键集（维护读 series_key，项目读 archive_no；一次查全，只读）。"""
    series = [p.series_key for p in plan if p.series_key]
    numbers = [p.archive_no for p in plan if p.archive_no]
    keys: set[str] = set()
    if series:
        rows = (
            await session.execute(
                select(Archive.series_key).where(
                    Archive.series_key.in_(series), Archive.deleted_at.is_(None)
                )
            )
        ).scalars().all()
        keys.update(str(k) for k in rows if k)
    if numbers:
        rows = (
            await session.execute(
                select(Archive.archive_no).where(
                    Archive.archive_no.in_(numbers), Archive.deleted_at.is_(None)
                )
            )
        ).scalars().all()
        keys.update(str(k) for k in rows if k)
    return keys


# --------------------------------------------------------------------------- 写库（走服务层）


async def apply_maintenance(
    session: AsyncSession, principal: Principal, item: PlannedArchive
) -> tuple[bool, str, int | None]:
    """维护档案：`create_assignments` → `start_fill_item`（服务层两条既有入口）。"""
    from app.schemas.maintenance import MaintenanceAssignmentCreate
    from app.services import maintenance_chain_service as mcs

    result = await mcs.create_assignments(
        session,
        principal=principal,
        payload=MaintenanceAssignmentCreate(
            target_department_id=item.room_id,
            user_ids=[item.owner_user_id],
            form_id=item.form_id,
            year=item.year,
            term=TERM,
            copies=1,
            required=False,
        ),
    )
    item_ids = [int(i) for i in (result.get("items") or [])]
    if not item_ids:
        return False, "该 (负责人, 表) 已存在待维护项（幂等跳过）", None
    row = await session.get(MaintenanceItem, item_ids[0])
    if row is None:
        return False, "维护项读取失败", None
    owner_principal = await _user_principal(session, item.owner_user_id)
    await mcs.start_fill_item(session, principal=owner_principal, item_id=int(row.id), meta=META)
    archive_id = int(row.archive_id) if row.archive_id else None
    return True, "建档 + 开表单实例", archive_id


async def apply_project(
    session: AsyncSession, principal: Principal, item: PlannedArchive
) -> tuple[bool, str, int | None]:
    """项目档案：`create_project`（建壳）→ `configure_project`（逐表逐人）。"""
    from app.schemas.maintenance import (
        ProjectConfig,
        ProjectConfigFormItem,
        ProjectCreate,
    )
    from app.services import maintenance_chain_service as mcs

    created = await mcs.create_project(
        session,
        principal=principal,
        payload=ProjectCreate(
            title=item.title,
            year=item.year,
            term=TERM,
            college_id=item.college_id,
            owner_user_id=item.owner_user_id,
            contributor_ids=list(item.member_user_ids[1:]),
            archive_mode=ARCHIVE_MODE,
            form_ids=[item.form_id],
            archive_no=item.archive_no,
        ),
        meta=META,
    )
    archive_id = int(created["archive_id"])
    await mcs.configure_project(
        session,
        principal=principal,
        archive_id=archive_id,
        payload=ProjectConfig(
            archive_mode=ARCHIVE_MODE,
            owner_user_id=item.owner_user_id,
            member_ids=list(item.member_user_ids[1:]),
            form_items=[
                ProjectConfigFormItem(form_id=item.form_id, user_id=uid)
                for uid in item.member_user_ids
            ],
            year=item.year,
            term=TERM,
        ),
        meta=META,
    )
    return True, "建档 + 逐表逐人分配", archive_id


async def _audit(
    session: AsyncSession, *, operation: str, target_id: int, target_name: str, detail: dict[str, Any]
) -> None:
    await audit_repository.create_operation_log(
        session,
        user_id=None,
        username=DEMO_USERNAME,
        module=LOG_MODULE,
        operation_type=operation,
        target_type=LOG_TARGET_TYPE,
        target_id=int(target_id),
        target_name=target_name,
        detail=detail,
    )


# --------------------------------------------------------------------------- 主流程


async def run(
    *,
    apply: bool,
    cleanup: bool,
    years_override: list[int] | None,
    principal_user_id: int | None,
    factory: Factory | None = None,
) -> int:
    if apply or cleanup:
        print("=" * 78)
        print("⚠️  写库动作。执行前必须先 pg_dump 备份（本脚本不代跑）：")
        print(
            "    docker exec tams-prod-postgres-1 pg_dump -U tams -Fc tams > /root/tams-pre-seed-<ts>.dump"
        )
        print("=" * 78)

    factory = factory or get_session_factory()
    async with factory() as session:
        start_years = await load_academic_years(session)
        years = years_override or pick_years(start_years)
        rooms = pick_rooms(await load_rooms(session))
        forms = pick_forms(await load_forms(session))
        super_id = await resolve_super_user_id(session, principal_user_id)

        if not years:
            print("✗ 库里没有已配置学年（academic_year），无法继续。")
            return 2
        if not rooms:
            print(f"✗ 没有「在职用户 ≥ {MIN_ROOM_USERS} 人」的教研室，无法生成项目档案。")
            return 2

        plan = build_plan(years, rooms, forms)
        existing = await _existing_keys(session, plan)
        decided: list[PlannedArchive] = []
        for p in plan:
            action, reason = decide(p, existing)
            decided.append(replace(p, action=action, reason=reason))
        plan = decided
        await session.rollback()

    _print_context(start_years, years, rooms, forms, super_id)
    _print_plan(plan, years)
    _print_basis()

    if cleanup:
        return await _run_cleanup(factory, plan)
    if not apply:
        print()
        print("dry-run 结束（未写库）。核对无误后加 --apply 执行（先 pg_dump）。")
        return 0
    return await _run_apply(factory, plan, super_id)


def _print_context(
    start_years: list[int],
    years: list[int],
    rooms: list[RoomInfo],
    forms: list[FormInfo],
    super_id: int,
) -> None:
    colleges = sorted({(r.college_id, r.college_name) for r in rooms})
    print("=" * 78)
    print("上下文（只读取自目标库 —— **不新造组织**）")
    print("=" * 78)
    print(f"  学年（academic_year.start_year 全部）：{start_years}")
    print(f"  本批学年：{years}")
    print(f"  可用教研室（在职用户 ≥ {MIN_ROOM_USERS}）：{len(rooms)} 个 / {len(colleges)} 个学院")
    for r in rooms:
        print(
            f"    #{r.room_id:<4} {r.room_name}（{r.college_name} / #{r.college_id}）"
            f"  可用用户 {len(r.user_ids)}：{list(r.user_ids)}"
        )
    print(f"  表池：{len(forms)} 张（表目录前 {FORM_POOL_SIZE} 张，**每年同一批**）")
    print(f"      {[f.form_id for f in forms]}")
    print(f"  操作主体：SUPER_ADMIN user_id={super_id}")
    print()


def _print_plan(plan: list[PlannedArchive], years: list[int]) -> None:
    print("=" * 78)
    print(f"计划（{len(years)} 学年 × {PER_YEAR} 份 = {len(plan)} 份档案）")
    print("=" * 78)
    for year in years:
        rows = [p for p in plan if p.year == year]
        maint = [p for p in rows if p.kind == KIND_MAINTENANCE]
        proj = [p for p in rows if p.kind == KIND_PROJECT]
        materials = len(maint) * 1 + len(proj) * PROJECT_MEMBERS
        print(
            f"  {year}：档案 {len(rows)}（维护 {len(maint)} + 项目 {len(proj)}）"
            f" → 材料 {materials}（{len(maint)}×1 + {len(proj)}×{PROJECT_MEMBERS}）"
            f"；成员 {len(proj) * PROJECT_MEMBERS}"
        )
    maintain_total = sum(1 for p in plan if p.kind == KIND_MAINTENANCE)
    project_total = sum(1 for p in plan if p.kind == KIND_PROJECT)
    create = [p for p in plan if p.action == ACTION_CREATE]
    skip = [p for p in plan if p.action == ACTION_SKIP]
    print("-" * 78)
    print(
        f"  合计：档案 {len(plan)}（维护 {maintain_total} + 项目 {project_total}）"
        f" → 材料 {maintain_total + project_total * PROJECT_MEMBERS}"
        f"；成员 {project_total * PROJECT_MEMBERS}"
    )
    print(f"  幂等前置检查：将建 {len(create)} 份；已存在跳过 {len(skip)} 份")
    numbers = [p.archive_no for p in plan if p.archive_no]
    miss = [n for n in numbers if not is_demo_archive_no(n)]
    print(
        f"  前缀判据自检（`{PREFIX}`）：项目档案编号 {len(numbers) - len(miss)}/{len(numbers)} 命中"
        + (f"；未命中 {miss}" if miss else "")
    )
    print()
    print("  样本（前 3 份维护 + 前 3 份项目）：")
    shown = [p for p in plan if p.kind == KIND_MAINTENANCE][:3] + [
        p for p in plan if p.kind == KIND_PROJECT
    ][:3]
    for p in shown:
        if p.kind == KIND_MAINTENANCE:
            print(
                f"    [{p.action}] {p.year} 维护  室#{p.room_id} 表#{p.form_id} "
                f"负责人#{p.owner_user_id}  key={p.series_key}"
            )
        else:
            print(
                f"    [{p.action}] {p.year} 项目  室#{p.room_id} 表#{p.form_id} "
                f"编号={p.archive_no} 成员={list(p.member_user_ids)}"
            )
    print()


def _print_basis() -> None:
    print("规模口径依据（实测，不是估算）：")
    print("  select a.archive_type, count(distinct a.id), count(m.id)")
    print("  from archive a left join maintenance_item m on m.archive_id = a.id group by 1;")
    print("  —— 2026-10-16 线上：MAINTENANCE 25 档 / 30 材料；PROJECT 25 档 / 71 材料 ⇒ 101")
    print("  ⇒ 本批期望：25×1×3 + 25×3×3 = 300 材料 / 150 档案 / 225 成员")
    print()


async def _run_apply(factory: Factory, plan: list[PlannedArchive], super_id: int) -> int:
    created = 0
    skipped = 0
    failed = 0
    async with factory() as session:
        principal = await _super_principal(session, super_id)
    for year in sorted({p.year for p in plan}):
        year_created = 0
        for row in plan:
            if row.year != year:
                continue
            if row.action != ACTION_CREATE:
                skipped += 1
                continue
            if row.kind != KIND_MAINTENANCE:
                # 见 `PROJECT_SPACING_SECONDS` 的说明：项目批次号是**秒级**且带 UNIQUE。
                await asyncio.sleep(PROJECT_SPACING_SECONDS)
            try:
                async with factory() as session:
                    if row.kind == KIND_MAINTENANCE:
                        ok, note, archive_id = await apply_maintenance(session, principal, row)
                    else:
                        ok, note, archive_id = await apply_project(session, principal, row)
                    if ok and archive_id:
                        await _audit(
                            session,
                            operation=SEED_OPERATION,
                            target_id=int(archive_id),
                            target_name=row.archive_no or row.series_key,
                            detail={
                                "kind": row.kind,
                                "year": row.year,
                                "room_id": row.room_id,
                                "form_id": row.form_id,
                                "owner_user_id": row.owner_user_id,
                                "members": list(row.member_user_ids),
                                "series_key": row.series_key,
                            },
                        )
                    await session.commit()
            except Exception as exc:  # noqa: BLE001 - 单条失败不影响其它条
                print(
                    f"  ✗ {year} {row.kind} {row.archive_no or row.series_key} 失败："
                    f"{type(exc).__name__}: {exc}"
                )
                failed += 1
                continue
            if ok:
                created += 1
                year_created += 1
                print(
                    f"  ✓ {year} {row.kind:<11} {row.archive_no or '(M- 自动编号)'}"
                    f" → archive #{archive_id}"
                )
            else:
                skipped += 1
                print(f"  · {year} {row.kind:<11} {row.archive_no or row.series_key}：{note}")
        print(f"  —— {year} 小计：新建 {year_created} 份")
    print()
    print(f"合计：新建 {created} 份；跳过 {skipped} 份；失败 {failed} 份")
    return 1 if failed else 0


async def _run_cleanup(factory: Factory, plan: list[PlannedArchive]) -> int:
    """**只软删**（绝不硬删）—— 按本计划的幂等键精确圈定（不再只按前缀）。"""
    series = [p.series_key for p in plan if p.series_key]
    numbers = [p.archive_no for p in plan if p.archive_no]
    async with factory() as session:
        stmt = (
            select(Archive.id, Archive.archive_no)
            .where(
                Archive.deleted_at.is_(None),
                or_(
                    Archive.series_key.in_(series or [""]),
                    Archive.archive_no.in_(numbers or [""]),
                ),
            )
            .order_by(Archive.id)
        )
        rows = [
            (int(r.id), str(r.archive_no)) for r in (await session.execute(stmt)).all()
        ]
        await session.rollback()

    print(f"待软删（本计划圈定 + 未软删）：{len(rows)} 份")
    for archive_id, archive_no in rows:
        print(f"  [soft-delete] id={archive_id} no={archive_no}")

    written = 0
    failed = 0
    for archive_id, archive_no in rows:
        try:
            async with factory() as session:
                archive = await session.get(Archive, int(archive_id))
                if archive is None:
                    failed += 1
                    print(f"  · id={archive_id} 行已不存在")
                    continue
                if archive.deleted_at is not None:
                    failed += 1
                    print(f"  · id={archive_id} 已软删（幂等跳过）")
                    continue
                archive.deleted_at = dt.datetime.now(dt.UTC)
                await _audit(
                    session,
                    operation=CLEANUP_OPERATION,
                    target_id=int(archive_id),
                    target_name=archive_no,
                    detail={"archive_no": archive_no, "mode": "soft_delete"},
                )
                await session.commit()
            written += 1
            print(f"  ✓ id={archive_id} {archive_no}：已软删")
        except Exception as exc:  # noqa: BLE001 - 单行失败不影响其它行
            failed += 1
            print(f"  ✗ id={archive_id} 失败：{type(exc).__name__}: {exc}")
    print()
    print(f"已软删：{written} 份；失败/跳过：{failed} 份")
    return 1 if failed else 0


def _parse_years(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    return [int(x) for x in raw.replace("，", ",").split(",") if x.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Phase 124 阶段 2：三年模拟档案（DEMO- 前缀，3 学年 × 25 维护 + 25 项目 = 150 份，"
            "走服务层建档入口，默认 dry-run）"
        )
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只打印不写库（默认）")
    group.add_argument("--apply", dest="apply", action="store_true", help="写库；先 pg_dump 备份")
    parser.set_defaults(apply=False)
    parser.add_argument(
        "--cleanup", action="store_true", help="软删本计划圈定的 DEMO- 档案（不硬删，可恢复）"
    )
    parser.add_argument(
        "--years", default=None, help="覆盖学年，逗号分隔（默认取最后 3 个已配置学年）"
    )
    parser.add_argument(
        "--principal-user-id", type=int, default=None, help="操作主体超管 id（缺省自动取 SUPER_ADMIN）"
    )
    args = parser.parse_args()
    return asyncio.run(
        run(
            apply=bool(args.apply),
            cleanup=bool(args.cleanup),
            years_override=_parse_years(args.years),
            principal_user_id=args.principal_user_id,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
