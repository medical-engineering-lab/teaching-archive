"""清理直插模拟数据，并全部改走系统正式服务生成。

维护档案：
    create_self_assignments
    → ensure_archive_entry_for_archive
    → save_archive_entry
    → submit_maintenance_archive（生成 PDF / 归档）

项目档案：
    create_project
    → open_manual_instance
    → save_archive_entry
    → mark_member_ready
    → owner_submit_project（生成 PDF / 提交）
    → review_archive（历史学年归档）

默认 dry-run；`--reset --apply` 才清库并写库。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select, text  # noqa: E402

from app.core.auth import build_principal  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.models.archive import Archive, ArchiveMember  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.models.review import ReviewGrant  # noqa: E402
from app.models.user import Role, User, UserRole  # noqa: E402
from app.repositories import identity_repository  # noqa: E402
from app.schemas.maintenance import ProjectCreate, ProjectSubmit, SelfAssignmentCreate  # noqa: E402
from app.services import (  # noqa: E402
    archive_entry_service,
    archive_service,
    form_service,
    maintenance_chain_service,
    review_grant_service,
)
from scripts.seed_full_demo_test_data import (  # noqa: E402
    DEMO_ORGS,
    build_content,
    load_seed_context,
    reset_archive_chain,
    years_for,
)

BASE_YEAR = 2027


async def principal_for(session: Any, user_id: int):
    user = await identity_repository.get_user_with_roles_permissions(session, int(user_id))
    if user is None:
        raise RuntimeError(f"用户 {user_id} 不存在或没有有效角色")
    return build_principal(user)


async def find_college_admin(session: Any, college_id: int) -> User:
    user = await session.scalar(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            User.college_id == int(college_id),
            User.department_id.is_(None),
            Role.code == "COLLEGE_ADMIN",
            User.deleted_at.is_(None),
            User.status == 1,
        )
        .order_by(User.id)
    )
    if user is None:
        raise RuntimeError(f"学院 {college_id} 没有可用学院管理员")
    return user


async def find_super_admin(session: Any) -> User:
    user = await session.scalar(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            Role.code == "SUPER_ADMIN",
            User.deleted_at.is_(None),
            User.status == 1,
        )
        .order_by(User.id)
    )
    if user is None:
        raise RuntimeError("没有可用超级管理员")
    return user


async def ensure_review_grant(
    session: Any, *, college_id: int, reviewer_id: int, super_principal: Any
) -> None:
    existing = await session.scalar(
        select(ReviewGrant.id).where(
            ReviewGrant.grantee_user_id == int(reviewer_id),
            ReviewGrant.org_id == int(college_id),
            ReviewGrant.target_type == "ARCHIVE",
            ReviewGrant.status == 1,
        )
    )
    if existing is not None:
        return
    await review_grant_service.create_grant(
        session,
        principal=super_principal,
        grantee_user_id=int(reviewer_id),
        org_id=int(college_id),
        target_type="ARCHIVE",
        also_handles_lower=True,
        remark="正常流程测试数据",
        meta={},
    )


async def make_maintenance(
    session: Any,
    *,
    ctx: Any,
    org: dict[str, Any],
    year: int,
    sequence: int,
) -> int:
    form, version = ctx.forms[sequence % len(ctx.forms)]
    owner = org["teachers"][0]
    principal = await principal_for(session, int(owner.id))
    result = await maintenance_chain_service.create_self_assignments(
        session,
        principal=principal,
        payload=SelfAssignmentCreate(
            year=int(year),
            term=0,
            form_ids=[int(form.id)],
            deadline=dt.date(int(year), 6, 30),
            required=True,
            remark="正常流程测试数据",
        ),
        meta={},
    )
    item_id = int(result["items"][0])
    item = await session.get(MaintenanceItem, item_id)
    if item is None or item.archive_id is None:
        raise RuntimeError(f"维护材料 {item_id} 未挂档案")
    archive_id = int(item.archive_id)
    await archive_entry_service.ensure_archive_entry_for_archive(
        session,
        principal=principal,
        archive_id=archive_id,
        year=int(year),
        meta={},
    )
    content = build_content(form, ctx.fields_by_version[int(version.id)], int(year))
    await archive_entry_service.save_archive_entry(
        session,
        principal=principal,
        entry_id=item_id,
        content=content,
        note="正常流程生成",
        meta={},
    )
    if int(year) < BASE_YEAR:
        await archive_entry_service.submit_maintenance_archive(
            session,
            principal=principal,
            archive_id=archive_id,
            note="正常流程生成",
            meta={},
        )
    await session.commit()
    return archive_id


async def make_project(
    session: Any,
    *,
    ctx: Any,
    org: dict[str, Any],
    year: int,
    sequence: int,
) -> int:
    # 项目批号按秒生成；同秒连续创建会撞 uq_task_batch_no。
    await asyncio.sleep(1.05)
    form, version = ctx.forms[sequence % len(ctx.forms)]
    owner = org["teachers"][0]
    contributors = org["teachers"][1:3]
    college = org["college"]
    room = org["room"]
    college_admin = await find_college_admin(session, int(college.id))
    admin_principal = await principal_for(session, int(college_admin.id))
    created = await maintenance_chain_service.create_project(
        session,
        principal=admin_principal,
        payload=ProjectCreate(
            title=f"正常流程项目档案 {year} {room.name}",
            year=int(year),
            term=0,
            college_id=int(college.id),
            category_id=int(form.category_id or 0) or None,
            department_ids=[int(room.id)],
            owner_user_id=int(owner.id),
            contributor_ids=[int(u.id) for u in contributors],
            archive_mode="FORM_ONLY",
            form_ids=[int(form.id)],
            deadline=dt.date(int(year), 6, 30),
            description="正常流程测试数据",
        ),
        meta={},
    )
    archive_id = int(created["archive_id"])
    items = list(
        (
            await session.scalars(
                select(MaintenanceItem).where(
                    MaintenanceItem.archive_id == archive_id,
                    MaintenanceItem.form_id == int(form.id),
                    MaintenanceItem.status != "cancelled",
                )
            )
        ).all()
    )
    for item in items:
        if item.form_instance_id is None:
            instance = await form_service.open_manual_instance(
                session,
                archive_id=archive_id,
                form_id=int(form.id),
                year=int(year),
                term=0,
                college_id=int(college.id),
                department_id=int(room.id),
                created_by=int(item.user_id),
                member_user_id=int(item.user_id),
            )
            item.form_instance_id = int(instance.id)
            item.form_version_id = int(instance.version_id)
            item.status = "draft"
            await session.flush()
        principal = await principal_for(session, int(item.user_id))
        await archive_entry_service.save_archive_entry(
            session,
            principal=principal,
            entry_id=int(item.id),
            content=build_content(form, ctx.fields_by_version[int(version.id)], int(year)),
            note="正常流程生成",
            meta={},
        )

    for contributor in contributors:
        member = await session.scalar(
            select(ArchiveMember).where(
                ArchiveMember.archive_id == archive_id,
                ArchiveMember.user_id == int(contributor.id),
            )
        )
        if member is None:
            raise RuntimeError(f"项目协作人 {contributor.id} 未找到成员行")
        contributor_principal = await principal_for(session, int(contributor.id))
        await maintenance_chain_service.mark_member_ready(
            session,
            principal=contributor_principal,
            archive_id=archive_id,
            member_id=int(member.id),
            meta={},
        )

    super_admin = await find_super_admin(session)
    super_principal = await principal_for(session, int(super_admin.id))
    await ensure_review_grant(
        session,
        college_id=int(college.id),
        reviewer_id=int(college_admin.id),
        super_principal=super_principal,
    )
    owner_principal = await principal_for(session, int(owner.id))
    await maintenance_chain_service.owner_submit_project(
        session,
        principal=owner_principal,
        archive_id=archive_id,
        payload=ProjectSubmit(action="submit"),
        meta={},
    )
    archive_for_pdf = await session.get(Archive, archive_id)
    if archive_for_pdf is None:
        raise RuntimeError(f"项目档案 {archive_id} 不存在")
    await archive_service.sync_form_pdf_versions(
        session,
        archive=archive_for_pdf,
        principal=owner_principal,
    )
    await session.flush()
    if int(year) < BASE_YEAR:
        archive = await session.get(Archive, archive_id)
        if archive is None:
            raise RuntimeError(f"项目档案 {archive_id} 不存在")
        reviewers = await archive_service._archive_reviewers(session, archive)
        reviewer_id = next(
            (int(uid) for uid in reviewers if int(uid) != int(owner.id)),
            None,
        )
        if reviewer_id is None:
            raise RuntimeError(f"项目档案 {archive_id} 没有可用审核人")
        reviewer_principal = await principal_for(session, reviewer_id)
        await archive_service.review_archive(
            session,
            principal=reviewer_principal,
            archive_id=archive_id,
            action="approve",
            reject_reason=None,
            meta={},
        )
    await session.commit()
    return archive_id


async def run(*, apply: bool, reset: bool, limit: int | None) -> int:
    factory = get_session_factory()
    async with factory() as session:
        print(f"当前档案：{await session.scalar(text('SELECT count(*) FROM archive')) or 0} 条")
        print(f"计划组织：{len(DEMO_ORGS)} 个教研室 × {len(years_for(BASE_YEAR))} 学年")
        if not apply:
            print("dry-run 结束（未写库）。确认后加 --apply。")
            return 0
        if reset:
            print("清理直插档案链 …")
            stats = await reset_archive_chain(session)
            await session.execute(text("DELETE FROM maintenance_assignment"))
            await session.commit()
            print(f"已清理：{stats}")
        ctx = await load_seed_context(session, base_year=BASE_YEAR)

        created = 0
        sequence = 0
        for year in years_for(BASE_YEAR):
            for org in ctx.orgs:
                for maker in (make_maintenance, make_project):
                    if limit is not None and created >= limit:
                        print(f"完成：正常流程生成 {created} 条档案（limit={limit}）")
                        return 0
                    sequence += 1
                    archive_id = await maker(
                        session,
                        ctx=ctx,
                        org=org,
                        year=year,
                        sequence=sequence,
                    )
                    created += 1
                    print(f"  + archive_id={archive_id} year={year} kind={maker.__name__}")
        print(f"完成：正常流程生成 {created} 条档案")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="清理直插数据并用系统正式服务重建三年档案")
    parser.add_argument("--apply", action="store_true", help="写库；缺省 dry-run")
    parser.add_argument("--reset", action="store_true", help="先硬清全部档案链")
    parser.add_argument("--limit", type=int, default=None, help="最多生成多少条，便于冒烟")
    args = parser.parse_args()
    return asyncio.run(run(apply=args.apply, reset=args.reset, limit=args.limit))


if __name__ == "__main__":
    raise SystemExit(main())