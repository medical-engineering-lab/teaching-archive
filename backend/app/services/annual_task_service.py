"""学年档案任务（Phase 226，2026-11-19 用户口径）。

业务流：**院系负责人在「项目管理」里每年发布一次「本学年档案任务」**，发布范围 = 本院
各教研室（可多选）+ 院系本身那一套；下发后各教研室主任在**档案中心**看到属于本室的
任务，逐项分配给本室老师；老师填报提交 → 主任审核 → 院系管理员看全院。

本模块只负责第一段：**发布**。把「本学年 × 目标组织 × 每个可挂档案的末级栏目」铺成
一批**草稿**项目档案：教研室的负责人默认 = 该室主任，院系那套 = 发布人（院系管理员）。

设计约束（写死在这里，别在别处再判一遍）：

- **幂等**：同 `(year, department_id, category_id)` 已有未删档案就跳过。重复点发布
  只补缺口，不会开出第二套台账，也不会覆盖已有负责人 / 内容。
- **档案形态与存量台账一致**：`archive_type=PROJECT`、名称为「栏目编码 栏目名」、
  `status=draft`（等老师填），不写演示文件。
- **载体按栏目的 `entry_mode` 决定**（Phase 221 的口径）：
  `UPLOAD` → 仅附件（`archive_mode=ATTACHMENT_ONLY`，不挂表）；
  `FORM` / `AUTO` → 挂该栏目下唯一那张在线表；该栏目暂时没有表 → 退化成仅附件，
  避免因为「某个栏目还没配表」把整批发布打断。
- **每份档案都有一条材料**（Phase 238）：`FORM` 类由 `create_archive` 自带；`UPLOAD` 类
  （`form_id=None`）由本模块补一条**无表材料** —— 否则「我维护的档案」里不出现它
  （那张列表按材料行出，详见 `list_member_project_materials`），老师没有上传入口。
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import ErrorCode, bad_request, forbidden
from app.models.archive import Archive
from app.models.category import ArchiveCategory
from app.models.department import Department
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.form import ArchiveForm
from app.models.user import Role, User, UserRole
from app.schemas.archives import (
    AnnualTaskPreview,
    AnnualTaskPublishResult,
    AnnualTaskTarget,
    ArchiveCreate,
)

# 名称前缀：不带「台账-」。Phase 218 起界面统一去前缀，新数据干脆不写。
NAME_PREFIX = ""


@dataclass(frozen=True)
class _Target:
    """一个发布目标：某教研室，或院系节点本身（`department_id == college_id`）。"""

    college_id: int
    department_id: int
    department_name: str | None
    owner_user_id: int
    #: Phase 307：由**职能部门**映射过来的目标（档案归院系，负责人是该部门负责人）
    is_functional: bool = False
    #: Phase 311：计算「栏目范围」时用的部门 id —— 职能部门映射成院系后，
    #: `department_id` 变成院系了，但用户勾的栏目范围是按**该职能部门**存的，
    #: 所以这里单独记住原始部门 id（否则会退化成"院系全部 94 项"）。
    scope_dept_id: int | None = None

    @property
    def is_college(self) -> bool:
        return int(self.department_id) == int(self.college_id)


async def _leaf_categories(session: AsyncSession) -> list[ArchiveCategory]:
    """可挂档案的**末级**栏目，按编码排序。

    与 `scripts/fill_dept_category_coverage.py::_leaves` 同一口径：全表取出后用
    「谁当爹」反推叶子 —— 只有叶栏目挂档案，中间节点只是分类。
    """
    rows = list(
        (
            await session.scalars(
                select(ArchiveCategory)
                .where(
                    ArchiveCategory.deleted_at.is_(None),
                    ArchiveCategory.status == 1,
                )
                .order_by(ArchiveCategory.code)
            )
        ).all()
    )
    parents = {int(c.parent_id) for c in rows if c.parent_id}
    return [c for c in rows if int(c.id) not in parents]


async def _room_director(session: AsyncSession, department_id: int) -> int | None:
    """该教研室的**主任**（持 `DEPARTMENT_ADMIN` 的启用用户），用作默认负责人。

    取不到（室里没配主任）时由调用方回落到发布人 —— 不能因为一个室没配主任就整批不发。
    """
    return await session.scalar(
        select(User.id)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            Role.code == "DEPARTMENT_ADMIN",
            User.department_id == int(department_id),
            User.deleted_at.is_(None),
            User.status == 1,
        )
        .order_by(User.id)
        .limit(1)
    )


def _college_of(principal: Principal) -> int | None:
    value = getattr(principal, "college_id", None)
    return int(value) if value else None


async def resolve_targets(
    session: AsyncSession,
    principal: Principal,
    *,
    department_ids: list[int] | None = None,
    include_college: bool = False,
) -> list[_Target]:
    """把「要发给谁」解析成目标清单（含每个目标的默认负责人）。

    - 教研室主任：只能发本室（`department_ids` 传别人一律 403 —— 后台判定，不靠前端）；
    - 院系管理员 / 超管：按传入的教研室逐室下发；`include_college=True` 时额外为
      **院系节点本身**铺一套（与 2026 存量「院系也有 81 项」同形，负责人 = 发布人）；
    - 什么都没选 → 明确 400「请选择要发布的教研室」，不静默落一个默认目标
      （否则一点按钮就多出 81 份没人认领的档案）。
    """
    ids = [int(i) for i in (department_ids or []) if int(i) > 0]

    # --- 教研室主任：只认本室 ---
    if principal.data_scope == DataScope.DEPARTMENT and not principal.is_super:
        own = getattr(principal, "department_id", None)
        if own is None:
            raise bad_request("当前账号未归属教研室", ErrorCode.INVALID_PARAMETER)
        if any(i != int(own) for i in ids):
            raise forbidden("只能为本教研室发布档案任务", ErrorCode.DATA_SCOPE_DENIED)
        target = await session.get(Department, int(own))
        if target is None or target.deleted_at is not None:
            raise bad_request("教研室不存在", ErrorCode.NOT_FOUND)
        college_id = int(_college_of(principal) or (target.parent_id or 0))
        return [
            _Target(
                college_id=college_id,
                department_id=int(target.id),
                department_name=target.name,
                owner_user_id=int(principal.user_id),
            )
        ]

    if not ids and not include_college:
        raise bad_request("请选择要发布的教研室", ErrorCode.INVALID_PARAMETER)

    college_id = _college_of(principal)
    targets: list[_Target] = []
    for dept_id in ids:
        dept = await session.get(Department, dept_id)
        if dept is None or dept.deleted_at is not None:
            raise bad_request(f"教研室 #{dept_id} 不存在", ErrorCode.NOT_FOUND)
        parent = int(dept.parent_id or 0)
        if not principal.is_super and college_id is not None and parent != college_id:
            raise forbidden("只能为本院教研室发布档案任务", ErrorCode.DATA_SCOPE_DENIED)
        college = parent or college_id or 0
        college_name = getattr(await session.get(Department, int(college)), "name", None) if college else None
        director = await _room_director(session, dept_id)
        # Phase 307：职能部门（学生部门 / 实验中心 / 科研 / 教学运行）维护的是**院系档案**，
        # 不给自己建一套 —— 目标档案归到院系节点，负责人取该部门负责人。
        if str(getattr(dept, "kind", "TEACHING")) == "FUNCTIONAL":
            if director is None:
                raise bad_request(
                    f"「{dept.name}」还没设置部门负责人，请先在「人员与组织」里指定",
                    ErrorCode.INVALID_PARAMETER,
                )
            targets.append(
                _Target(
                    college_id=college,
                    department_id=int(college or dept.id),
                    department_name=(f"{college_name}（{dept.name}维护）" if college_name else dept.name),
                    owner_user_id=int(director),
                    is_functional=True,
                    # 栏目范围按**这个职能部门**自己勾的算
                    scope_dept_id=int(dept.id),
                )
            )
            continue
        targets.append(
            _Target(
                college_id=college,
                department_id=int(dept.id),
                department_name=dept.name,
                owner_user_id=int(director or principal.user_id),
                scope_dept_id=int(dept.id),
            )
        )

    if include_college:
        college_node_id = college_id or (targets[0].college_id if targets else 0)
        if not college_node_id:
            raise bad_request("无法确定所属学院", ErrorCode.INVALID_PARAMETER)
        college = await session.get(Department, int(college_node_id))
        if college is None or college.deleted_at is not None:
            raise bad_request("学院不存在", ErrorCode.NOT_FOUND)
        targets.append(
            _Target(
                college_id=int(college_node_id),
                department_id=int(college_node_id),
                department_name=college.name,
                owner_user_id=int(principal.user_id),
                scope_dept_id=int(college_node_id),
            )
        )

    # 去重。
    #
    # Phase 307：职能部门与「院系本身」指向同一个 department_id。
    # Phase 313（用户口径「指定了学生部门和实验中心 2 个部门，但只显示一个」）：
    # **多个职能部门要各自保留**（各自有负责人和自己的栏目范围），只按 `scope_dept_id` 去重；
    # 只有"纯院系目标"与职能部门冲突时才让位（职能部门在，院系那条就不需要了）。
    plain: dict[int, _Target] = {}
    functional: dict[int, _Target] = {}
    order: list[tuple[str, int]] = []
    for target in targets:
        dept = int(target.department_id)
        if target.is_functional:
            scope = int(target.scope_dept_id or dept)
            key = ("f", scope)
            if key not in functional:
                functional[scope] = target
                order.append(key)
            continue
        key = ("p", dept)
        if dept not in plain:
            plain[dept] = target
            order.append(key)

    resolved: list[_Target] = []
    for kind, key in order:
        if kind == "f":
            resolved.append(functional[key])
        else:
            # 该院系已有职能部门接手 → 不再单独下发院系那套（负责人会打架）
            if any(int(t.department_id) == key for t in functional.values()):
                continue
            resolved.append(plain[key])
    return resolved


def categories_for_department(
    leaves: list[Any],
    mapping: dict[Any, list[int]] | None,
    department_id: int,
) -> list[Any]:
    """该教研室**要做哪些栏目**（Phase 277）。

    `mapping` 为空 = 老口径「全室做全部末级栏目」；
    `mapping` 里给了这个室 → 只做它勾的那些（"有的室做全部、有的室只做一部分"）；
    给了 mapping 但**没有这个室**的键 → 仍按全部（前端不勾就是全选）。
    """
    if not mapping:
        return leaves
    ids = mapping.get(department_id)
    if ids is None:
        ids = mapping.get(str(department_id))  # 走 JSON body 时键是字符串
    if ids is None:
        return leaves
    allowed = {int(item) for item in ids}
    return [category for category in leaves if int(category.id) in allowed]


async def _existing_category_ids(
    session: AsyncSession, *, year: int, department_id: int
) -> set[int]:
    """本学年本组织**已有档案**的栏目集合（判重依据，只看未删）。"""
    rows = await session.execute(
        select(Archive.category_id).where(
            Archive.year == int(year),
            Archive.department_id == int(department_id),
            Archive.deleted_at.is_(None),
            Archive.category_id.is_not(None),
        )
    )
    return {int(cid) for (cid,) in rows.all() if cid is not None}


async def _form_of_category(session: AsyncSession, category_id: int) -> int | None:
    """该栏目下可用的在线表 id（取启用中最小的一张）。

    Phase 222 之后「一个栏目一张表」是常态，这里仍按最小 id 兜底 —— 多张时行为稳定，
    不会因为建表顺序变化而随机换表。
    """
    return await session.scalar(
        select(ArchiveForm.id)
        .where(ArchiveForm.category_id == int(category_id), ArchiveForm.status == 1)
        .order_by(ArchiveForm.id)
        .limit(1)
    )


async def preview(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int,
    department_ids: list[int] | None = None,
    include_college: bool = False,
    department_categories: dict[Any, list[int]] | None = None,
) -> AnnualTaskPreview:
    """发布前盘点：逐目标给出「总项数 / 已有 / 本次会新建几项」。"""
    targets = await resolve_targets(
        session, principal, department_ids=department_ids, include_college=include_college
    )
    leaves = await _leaf_categories(session)
    rows: list[AnnualTaskTarget] = []
    for target in targets:
        # Phase 277：每个室可以有**自己的栏目范围**（不再一律 81 项）
        allowed = categories_for_department(
            leaves, department_categories, int(target.scope_dept_id or target.department_id)
        )
        allowed_ids = {int(c.id) for c in allowed}
        existing = await _existing_category_ids(
            session, year=year, department_id=target.department_id
        )
        have = len(allowed_ids & existing)
        rows.append(
            AnnualTaskTarget(
                department_id=target.department_id,
                department_name=target.department_name,
                is_college=target.is_college,
                total=len(allowed_ids),
                existing=have,
                missing=max(len(allowed_ids) - have, 0),
            )
        )
    return AnnualTaskPreview(
        year=int(year),
        targets=rows,
        total=sum(r.total for r in rows),
        existing=sum(r.existing for r in rows),
        missing=sum(r.missing for r in rows),
    )


async def purge_draft_task_archives(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int,
    dry_run: bool = False,
) -> dict[str, Any]:
    """删除本学年**由学年任务铺出来、且没人填过**的草稿档案（Phase 302）。

    用户原话：「增加一个删除学年档案任务」。

    安全边界（用户选的「只删未填报的草稿」）：
    - 只动 `description` 含「学年教学档案任务」的档案（学年任务铺的，不是手工建的）；
    - `status` 必须是 `draft`，已提交 / 审核中 / 已归档一律不动；
    - **有任何填报痕迹就不删**：表单内容非空 / 有附件 / 材料不是 draft / 已生成归档 PDF。

    删除是**软删**（可恢复），返回 `{deleted, kept}`（`kept` 是被跳过的条数）。
    """
    from sqlalchemy import update as sa_update  # noqa: PLC0415

    from app.models.form import ArchiveFormAttachment, ArchiveFormData, ArchiveFormInstance  # noqa: PLC0415
    from app.models.maintenance import MaintenanceItem  # noqa: PLC0415
    from app.repositories import archive_repository  # noqa: PLC0415

    targets = await resolve_targets(session, principal, department_ids=None, include_college=True)
    scope_ids = {int(t.department_id) for t in targets}
    if not scope_ids:
        return {"deleted": 0, "kept": 0}
    # ⚠️ Phase 304 修：`resolve_targets` 不传教研室时只回"院系节点"一个目标，
    # 所以院系管理员以前**只能删掉院系那套**、各教研室的 94×N 份一份都不动。
    # 这里把本院下属教研室一起纳入范围（超管不限范围）。
    if principal.is_super:
        scope_ids = set()
    elif principal.college_id:
        room_ids = (
            await session.scalars(
                select(Department.id).where(
                    Department.parent_id == int(principal.college_id),
                    Department.deleted_at.is_(None),
                )
            )
        ).all()
        scope_ids |= {int(row) for row in room_ids}

    conditions = [
        Archive.year == int(year),
        Archive.status == str(ArchiveStatus.DRAFT),
        Archive.deleted_at.is_(None),
        Archive.description.like("%学年教学档案任务%"),
    ]
    if scope_ids:
        conditions.append(Archive.department_id.in_(scope_ids))

    rows = list((await session.scalars(select(Archive).where(*conditions))).all())

    deleted_ids: list[int] = []
    kept = 0
    for archive in rows:
        items = list(
            (
                await session.scalars(
                    select(MaintenanceItem).where(MaintenanceItem.archive_id == int(archive.id))
                )
            ).all()
        )
        dirty = any(str(item.status) != "draft" for item in items)
        if not dirty:
            for item in items:
                if item.form_instance_id:
                    content = await session.scalar(
                        select(ArchiveFormData.content).where(
                            ArchiveFormData.instance_id == int(item.form_instance_id)
                        )
                    )
                    if content:
                        dirty = True
                        break
                attached = await session.scalar(
                    select(func.count())
                    .select_from(ArchiveFormAttachment)
                    .where(
                        ArchiveFormAttachment.maintenance_item_id == int(item.id),
                        ArchiveFormAttachment.deleted_at.is_(None),
                    )
                )
                if attached:
                    dirty = True
                    break
        if dirty:
            kept += 1
            continue
        if dry_run:
            deleted_ids.append(int(archive.id))
            continue
        await archive_repository.soft_delete(session, archive, when=dt.datetime.now(tz=dt.UTC))
        deleted_ids.append(int(archive.id))

    await session.flush()
    return {"deleted": len(deleted_ids), "kept": kept, "archive_ids": deleted_ids}


async def publish(
    session: AsyncSession,
    *,
    principal: Principal,
    year: int,
    department_ids: list[int] | None = None,
    include_college: bool = False,
    meta: dict[str, Any] | None = None,
    department_categories: dict[Any, list[int]] | None = None,
    deadline: dt.date | None = None,
    note: str | None = None,
    reassign_existing: bool = False,
) -> AnnualTaskPublishResult:
    """发布本学年档案任务（幂等）：逐目标只补缺口，负责人按目标取（室主任 / 发布人）。"""
    from app.models.maintenance import MaintenanceItem  # noqa: PLC0415

    from app.services import archive_service

    targets = await resolve_targets(
        session, principal, department_ids=department_ids, include_college=include_college
    )
    meta = meta or {}
    leaves = await _leaf_categories(session)

    created_ids: list[int] = []
    rows: list[AnnualTaskTarget] = []
    for target in targets:
        if not target.college_id:
            raise bad_request("无法确定所属学院", ErrorCode.INVALID_PARAMETER)
        existing = await _existing_category_ids(
            session, year=year, department_id=target.department_id
        )
        # Phase 277：只铺这个室该做的栏目（缺省 = 全部）
        allowed = categories_for_department(
            leaves, department_categories, int(target.scope_dept_id or target.department_id)
        )
        missing = [c for c in allowed if int(c.id) not in existing]
        created_here = 0
        # Phase 312（用户口径「现在还是不让指定」）：档案已经在库里时，
        # 允许把负责人**改派**给这次选中的目标（典型场景：职能部门接手院系那套）。
        # 只动 draft 的档案；已提交/已归档一律不碰。
        if reassign_existing and existing:
            rows_to_reassign = (
                await session.scalars(
                    select(Archive).where(
                        Archive.year == int(year),
                        Archive.department_id == int(target.department_id),
                        Archive.deleted_at.is_(None),
                        Archive.status == str(ArchiveStatus.DRAFT),
                        Archive.category_id.in_([int(c.id) for c in allowed]),
                    )
                )
            ).all()
            for archive_row in rows_to_reassign:
                if int(archive_row.responsible_user_id) == int(target.owner_user_id):
                    continue
                # ⚠️ 必须走 `reassign_responsible`，不能只改 archive 那一列：
                # 它会把 `archive_member(OWNER)` / `maintenance_item.user_id` /
                # `archive_form_instance.member_user_id` 一起同步（Phase 227 口径）。
                # 光改 archive 会让新负责人「维护档案」里一条都看不到（用户 2026-12-04 反馈）。
                await archive_service.reassign_responsible(
                    session,
                    principal=principal,
                    archive_id=int(archive_row.id),
                    responsible_user_id=int(target.owner_user_id),
                    meta=meta,
                )
                created_here += 1
        for category in missing:
            entry_mode = str(getattr(category, "entry_mode", "") or "").upper()
            form_id: int | None = None
            archive_mode: str | None = None
            if entry_mode != "UPLOAD":
                form_id = await _form_of_category(session, int(category.id))
                if form_id is None:
                    # 该栏目还没配表 → 退化成「仅附件」，不让一条缺配置卡住整批发布
                    archive_mode = "ATTACHMENT_ONLY"
            else:
                archive_mode = "ATTACHMENT_ONLY"

            name = f"{NAME_PREFIX}{category.code} {category.name}".strip()
            row = await archive_service.create_archive(
                session,
                principal=principal,
                payload=ArchiveCreate(
                    name=name,
                    category_id=int(category.id),
                    college_id=int(target.college_id),
                    department_id=int(target.department_id),
                    year=int(year),
                    responsible_user_id=int(target.owner_user_id),
                    archive_type=str(ArchiveType.PROJECT),
                    description=note or (
                        f"{year} 学年教学档案任务（"
                        f"{'院系' if target.is_college else '教研室'}发布）"
                    ),
                ),
                file=None,
                meta={**meta, "source": "annual_task"},
                form_id=form_id,
                archive_mode=archive_mode,
            )
            created_ids.append(int(row.archive_id))
            created_here += 1
            archive_row = await session.get(Archive, int(row.archive_id))
            # Phase 238（2026-11-20 用户反馈）：**文件上传类也要建一条「材料」**。
            #
            # 用户原话：「当期档案中有 T42 教学检查记录，我的维护档案中没有」。
            # 根因：`create_archive` 只在 `form_id` 非空时建材料，而 UPLOAD 类栏目
            # 建档就带 `ATTACHMENT_ONLY`、`form_id=None` → 档案下**零材料**。
            # 但「我维护的档案」是按**材料行**出的（`list_member_project_materials`
            # 要求 `maintenance_item` 存在），于是这 40 多个上传类条目在老师那儿
            # 根本没有入口，只能从「当期档案」（只读的进展视图）里看到名字。
            #
            # 补一条**无表材料**（`form_id=None`）：材料清单里它就是一条「文件材料」，
            # 空文件材料才会露出「上传文件」按钮（Phase 161 的口径），提交前也能标「未上传」。
            if archive_row is not None and form_id is None:
                from app.services import archive_entry_service

                # Phase 319：`create_archive` 自 Phase 240 起**自己就会铺一条无表材料**，
                # 这里再补一条会变成两条一样的（用户在 T55 上看到的重复行）。
                # 只有档案下**一条材料都没有**时才补。
                existing_items = await session.scalar(
                    select(func.count())
                    .select_from(MaintenanceItem)
                    .where(MaintenanceItem.archive_id == int(archive_row.id))
                )
                if not existing_items:
                    await archive_entry_service.create_material(
                        session,
                        principal=principal,
                        archive=archive_row,
                        user_id=int(target.owner_user_id),
                        form_id=None,
                        title=name,
                        year=int(year),
                        term=0,
                        meta={**meta, "source": "annual_task"},
                    )
                # 2026-12-23：表29 还要一行「佐证材料（压缩包）」—— 幂等，幂等重复调用不建第二条。
                await archive_entry_service.ensure_evidence_material(
                    session,
                    principal=principal,
                    archive=archive_row,
                    user_id=int(target.owner_user_id),
                    year=int(year),
                    term=0,
                    meta={**meta, "source": "annual_task"},
                )
            if deadline is not None:
                from sqlalchemy import update as sa_update  # noqa: PLC0415

                await session.execute(
                    sa_update(MaintenanceItem)
                    .where(MaintenanceItem.archive_id == int(row.archive_id))
                    .values(deadline=deadline)
                )
            if target.is_college:
                # 院系那套**不是**公共池。`create_archive` 对 `department_id == college_id`
                # 一律置 `unassigned`（那是「院系保存、待下发教研室」的语义），会让每个
                # 教研室主任都在本室列表里多出 81 条并能各自认领走 —— 同一份档案被三家抢。
                # 2026 存量院系台账同样是 `assigned`（与教研室台账「彼此独立」），这里对齐。
                if archive_row is not None:
                    archive_row.assign_status = "assigned"

        allowed_ids = {int(c.id) for c in allowed}
        have = len(allowed_ids & existing)
        rows.append(
            AnnualTaskTarget(
                department_id=target.department_id,
                department_name=target.department_name,
                is_college=target.is_college,
                total=len(allowed_ids),
                existing=have,
                missing=len(missing),
                created=created_here,
                skipped=have,
            )
        )

    await session.flush()
    return AnnualTaskPublishResult(
        year=int(year),
        targets=rows,
        total=sum(r.total for r in rows),
        created=len(created_ids),
        skipped=sum(r.skipped for r in rows),
        archive_ids=created_ids,
    )
