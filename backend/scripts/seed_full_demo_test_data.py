"""重置档案链并生成三年完整模拟测试数据。

用途（面向演示 / 测试环境）：
- `--reset`：**硬删**所有档案及其材料、版本、实例、附件、成员、审核链；
  用户、组织、表格、栏目、任务配置**保留**。
- 默认种子：3 个学院 × 2 个教研室 × 3 学年 × 3 类档案 = **54 条档案**；
  额外创建学院管理员、教研室管理员、教师共 **27 个 demo 账号**。
- 档案链覆盖：维护档案（有表）、维护档案（仅附件）、项目档案（负责人 + 协作人）；
  材料覆盖 0~3 个内容版本，状态覆盖 draft / submitted / archived。

用法：
    python scripts/seed_full_demo_test_data.py --dry-run
    python scripts/seed_full_demo_test_data.py --reset --apply

安全约定：
- 默认 dry-run，只有显式 `--apply` 才写库；
- `--reset` 必须显式传入，且执行前必须先 pg_dump；
- 只删除 archive 链，不碰 sys_user / department / archive_form / archive_category；
- demo 编号统一 `DEMO-` 前缀，便于后续整体识别。
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select, text  # noqa: E402

from app.core.database import get_session_factory  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models.archive import Archive, ArchiveMember, ArchiveRevision  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.form import (  # noqa: E402
    ArchiveForm,
    ArchiveFormData,
    ArchiveFormField,
    ArchiveFormInstance,
    ArchiveFormVersion,
)
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.models.review import ReviewRecord  # noqa: E402
from app.models.user import Role, User, UserRole  # noqa: E402
from app.repositories import audit_repository  # noqa: E402

PREFIX = "DEMO-"
PASSWORD = "Demo@123456"
SEED_OPERATION = "seed_full_demo_archive"
DEMO_USERNAME = "system:demo-seed"
LOG_MODULE = "archive"
LOG_TARGET_TYPE = "archive"
YEAR_SPAN = 3


@dataclass(frozen=True)
class SeedOrg:
    college_code: str
    college_name: str
    room_code: str
    room_name: str
    existing_test_org: bool = False


DEMO_ORGS: tuple[SeedOrg, ...] = (
    SeedOrg("DEMO-COL-IOT", "智能制造学院", "DEMO-ROOM-ROBOT", "机器人工程教研室"),
    SeedOrg("DEMO-COL-IOT", "智能制造学院", "DEMO-ROOM-AUTO", "自动化教研室"),
    SeedOrg("DEMO-COL-LANG", "外国语学院", "DEMO-ROOM-EN", "英语教研室"),
    SeedOrg("DEMO-COL-LANG", "外国语学院", "DEMO-ROOM-JP", "日语教研室"),
    SeedOrg("DEMO-COL-ART", "艺术设计学院", "DEMO-ROOM-VISUAL", "视觉传达教研室"),
    SeedOrg("DEMO-COL-ART", "艺术设计学院", "DEMO-ROOM-ENV", "环境设计教研室"),
    # 现有四个测试账号所属组织：教师 `1` / 教研管理员 / 院系管理员 / admin。
    SeedOrg("C-JX", "计算机学院", "R-JX-RJ", "计算机应用教研室", True),
)


@dataclass
class SeedContext:
    base_year: int
    orgs: list[dict[str, Any]]
    categories: list[ArchiveCategory]
    forms: list[tuple[ArchiveForm, ArchiveFormVersion]]
    fields_by_version: dict[int, list[ArchiveFormField]]
    role_ids: dict[str, int]
    admin_user_id: int
    password_hash: str


def years_for(base_year: int) -> list[int]:
    return [base_year - (YEAR_SPAN - 1 - offset) for offset in range(YEAR_SPAN)]


def value_for_field(field: ArchiveFormField, year: int) -> Any:
    if field.field_type in {"text", "textarea", "rich"}:
        return f"{year} 年模拟内容"
    if field.field_type == "date":
        return f"{year}-05-15"
    if field.field_type == "number":
        return 10
    if field.field_type in {"select", "radio"}:
        options = field.options or {}
        values = options.get("options") if isinstance(options, dict) else None
        if isinstance(values, list) and values:
            first = values[0]
            return first.get("value") if isinstance(first, dict) else first
        return "模拟选项"
    if field.field_type == "checkbox":
        return ["模拟勾选"]
    return None


def build_content(
    form: ArchiveForm,
    fields: list[ArchiveFormField],
    year: int,
) -> dict[str, Any]:
    # Phase 154：attachment 字段已退役；历史 fixtures 仍按「不进 content」处理。
    usable = [field for field in fields if field.field_type != "attachment"]
    if form.form_type == "matrix":
        cells: dict[str, str] = {}
        for field in usable:
            options = field.options or {}
            rows = options.get("rows") if isinstance(options, dict) else None
            cols = options.get("columns") if isinstance(options, dict) else None
            if not isinstance(rows, list) or not isinstance(cols, list):
                continue
            for row in rows[:2]:
                for col in cols[:2]:
                    cells[f"{row}__{col}"] = str(10 + len(cells))
        return {"cells": cells}
    if form.form_type in {"repeating", "semester_table", "composite"}:
        row = {field.key: value_for_field(field, year) for field in usable}
        return {"rows": [row]}
    if usable:
        return {usable[0].key: value_for_field(usable[0], year) or f"{year} 年模拟内容"}
    return {"demo": f"{year} 年模拟内容"}


async def ensure_orgs_and_users(
    session: Any, *, base_year: int
) -> tuple[list[dict[str, Any]], dict[str, int], int, str]:
    admin = await session.scalar(select(User).where(User.username == "admin"))
    if admin is None:
        admin = await session.scalar(select(User).order_by(User.id))
    if admin is None:
        raise RuntimeError("库中没有可用管理员，无法创建 demo 用户")

    roles = {
        str(row.code): int(row.id)
        for row in (await session.scalars(select(Role))).all()
        if row.deleted_at is None and int(row.status) == 1
    }
    required_roles = {"SUPER_ADMIN", "COLLEGE_ADMIN", "DEPARTMENT_ADMIN", "TEACHER"}
    missing_roles = required_roles - set(roles)
    if missing_roles:
        raise RuntimeError(f"缺少系统角色：{', '.join(sorted(missing_roles))}")

    password_hash = hash_password(PASSWORD)
    orgs: list[dict[str, Any]] = []
    college_cache: dict[str, Department] = {}

    async def ensure_department(
        *, code: str, name: str, parent_id: int | None, dtype: str
    ) -> Department:
        row = await session.scalar(
            select(Department).where(Department.code == code, Department.deleted_at.is_(None))
        )
        if row is None:
            row = Department(
                parent_id=parent_id,
                type=dtype,
                name=name,
                code=code,
                status=1,
                sort_order=0,
            )
            session.add(row)
            await session.flush()
        return row

    async def ensure_user(
        *,
        username: str,
        real_name: str,
        employee_no: str,
        college_id: int,
        department_id: int | None,
        role_code: str,
    ) -> User:
        user = await session.scalar(
            select(User).where(User.username == username, User.deleted_at.is_(None))
        )
        if user is None:
            user = User(
                username=username,
                password_hash=password_hash,
                employee_no=employee_no,
                real_name=real_name,
                gender="UNKNOWN",
                status=1,
                college_id=college_id,
                department_id=department_id,
                must_change_password=False,
            )
            session.add(user)
            await session.flush()
        else:
            user.real_name = real_name
            user.employee_no = employee_no
            user.college_id = college_id
            user.department_id = department_id

        link = await session.scalar(
            select(UserRole).where(
                UserRole.user_id == int(user.id),
                UserRole.role_id == roles[role_code],
            )
        )
        if link is None:
            session.add(
                UserRole(
                    user_id=int(user.id),
                    role_id=roles[role_code],
                    created_by=int(admin.id),
                )
            )
        return user

    seen_colleges: set[str] = set()
    for org in DEMO_ORGS:
        if org.existing_test_org:
            college = await session.scalar(
                select(Department).where(
                    Department.code == org.college_code,
                    Department.deleted_at.is_(None),
                )
            )
            room = await session.scalar(
                select(Department).where(
                    Department.code == org.room_code,
                    Department.deleted_at.is_(None),
                )
            )
            dept_admin = await session.scalar(
                select(User).where(
                    User.username == "教研管理员",
                    User.deleted_at.is_(None),
                )
            )
            usernames = ("1", "wangxm", "lixh")
            teachers = list(
                (
                    await session.scalars(
                        select(User).where(
                            User.username.in_(usernames),
                            User.deleted_at.is_(None),
                        )
                    )
                ).all()
            )
            teachers.sort(key=lambda user: usernames.index(str(user.username)))
            if college is None or room is None or dept_admin is None or len(teachers) < 2:
                raise RuntimeError("现有测试账号组织信息不完整，无法纳入三年种子")
            orgs.append(
                {
                    "college": college,
                    "room": room,
                    "dept_admin": dept_admin,
                    "teachers": teachers,
                }
            )
            continue

        if org.college_code not in seen_colleges:
            college = await ensure_department(
                code=org.college_code,
                name=org.college_name,
                parent_id=None,
                dtype="COLLEGE",
            )
            college_cache[org.college_code] = college
            seen_colleges.add(org.college_code)
            admin_user = await ensure_user(
                username=f"{org.college_code.lower()}-admin",
                real_name=f"{org.college_name}管理员",
                employee_no=f"{org.college_code}-ADMIN",
                college_id=int(college.id),
                department_id=None,
                role_code="COLLEGE_ADMIN",
            )
            college.leader_id = int(admin_user.id)

        room = await ensure_department(
            code=org.room_code,
            name=org.room_name,
            parent_id=int(college_cache[org.college_code].id),
            dtype="ROOM",
        )
        dept_admin = await ensure_user(
            username=f"{org.room_code.lower()}-admin",
            real_name=f"{org.room_name}管理员",
            employee_no=f"{org.room_code}-ADMIN",
            college_id=int(college_cache[org.college_code].id),
            department_id=int(room.id),
            role_code="DEPARTMENT_ADMIN",
        )
        room.leader_id = int(dept_admin.id)

        teachers: list[User] = []
        for idx in range(1, 4):
            teacher = await ensure_user(
                username=f"{org.room_code.lower()}-t{idx:02d}",
                real_name=f"{org.room_name}教师{idx:02d}",
                employee_no=f"{org.room_code}-T{idx:02d}",
                college_id=int(college_cache[org.college_code].id),
                department_id=int(room.id),
                role_code="TEACHER",
            )
            teachers.append(teacher)

        orgs.append(
            {
                "college": college_cache[org.college_code],
                "room": room,
                "dept_admin": dept_admin,
                "teachers": teachers,
            }
        )

    await session.commit()
    return orgs, roles, int(admin.id), password_hash


async def reset_archive_chain(session: Any) -> dict[str, int]:
    """硬删档案链；只按 archive_id / 其材料、实例归属删除，不碰任务表单实例。"""
    archive_ids = [int(v) for v in (await session.scalars(select(Archive.id))).all()]
    if not archive_ids:
        return {"archives": 0, "materials": 0, "instances": 0, "files": 0}

    item_ids = [
        int(v)
        for v in (
            await session.scalars(
                select(MaintenanceItem.id).where(MaintenanceItem.archive_id.in_(archive_ids))
            )
        ).all()
    ]
    instance_ids = [
        int(v)
        for v in (
            await session.scalars(
                select(ArchiveFormInstance.id).where(
                    ArchiveFormInstance.archive_id.in_(archive_ids)
                )
            )
        ).all()
    ]
    file_rows = (
        await session.execute(
            text(
                """
                SELECT file_id AS id FROM archive_version WHERE archive_id = ANY(:ids)
                UNION
                SELECT pdf_file_id AS id FROM archive_version
                  WHERE archive_id = ANY(:ids) AND pdf_file_id IS NOT NULL
                UNION
                SELECT file_id AS id FROM archive_member_attachment
                  WHERE archive_id = ANY(:ids)
                """
            ),
            {"ids": archive_ids},
        )
    ).scalars().all()
    file_ids = [int(v) for v in file_rows]

    async def delete_where(sql: str, ids: list[int]) -> None:
        if ids:
            await session.execute(text(sql), {"ids": ids})

    await delete_where(
        "DELETE FROM archive_form_pdf WHERE instance_id = ANY(:ids)", instance_ids
    )
    await delete_where(
        "DELETE FROM archive_form_attachment WHERE instance_id = ANY(:ids)", instance_ids
    )
    await delete_where(
        "DELETE FROM archive_form_attachment WHERE maintenance_item_id = ANY(:ids)", item_ids
    )
    await delete_where(
        "DELETE FROM archive_form_data WHERE instance_id = ANY(:ids)", instance_ids
    )
    await delete_where(
        "DELETE FROM archive_revision WHERE archive_id = ANY(:ids)", archive_ids
    )
    await delete_where(
        "DELETE FROM archive_revision WHERE maintenance_item_id = ANY(:ids)", item_ids
    )
    await delete_where(
        "DELETE FROM archive_member_attachment WHERE archive_id = ANY(:ids)", archive_ids
    )
    await delete_where("DELETE FROM archive_member WHERE archive_id = ANY(:ids)", archive_ids)
    await delete_where(
        "DELETE FROM archive_view_grant WHERE archive_id = ANY(:ids)", archive_ids
    )
    await delete_where("DELETE FROM review_record WHERE archive_id = ANY(:ids)", archive_ids)
    await delete_where(
        "DELETE FROM archive_form_instance WHERE archive_id = ANY(:ids)", archive_ids
    )
    await delete_where(
        "DELETE FROM archive_version WHERE archive_id = ANY(:ids)", archive_ids
    )
    await delete_where(
        "DELETE FROM maintenance_item WHERE archive_id = ANY(:ids)", archive_ids
    )
    await delete_where(
        """
        DELETE FROM archive_file af
        WHERE af.id = ANY(:ids)
          AND NOT EXISTS (
              SELECT 1 FROM archive_version av
              WHERE av.file_id = af.id OR av.pdf_file_id = af.id
          )
          AND NOT EXISTS (
              SELECT 1 FROM archive_member_attachment ama WHERE ama.file_id = af.id
          )
        """,
        file_ids,
    )
    await delete_where("DELETE FROM archive WHERE id = ANY(:ids)", archive_ids)
    await session.commit()
    return {
        "archives": len(archive_ids),
        "materials": len(item_ids),
        "instances": len(instance_ids),
        "files": len(file_ids),
    }


async def load_seed_context(session: Any, *, base_year: int) -> SeedContext:
    categories = list(
        (
            await session.scalars(
                select(ArchiveCategory)
                .where(
                    ArchiveCategory.level == 2,
                    ArchiveCategory.status == 1,
                    ArchiveCategory.deleted_at.is_(None),
                )
                .order_by(ArchiveCategory.id)
            )
        ).all()
    )
    if not categories:
        raise RuntimeError("没有可用二级栏目，无法生成档案")

    form_rows = (
        await session.execute(
            select(ArchiveForm, ArchiveFormVersion)
            .join(ArchiveFormVersion, ArchiveFormVersion.form_id == ArchiveForm.id)
            .where(ArchiveForm.status == 1, ArchiveFormVersion.status == 1)
            .order_by(ArchiveForm.id)
        )
    ).all()
    forms = [(row[0], row[1]) for row in form_rows]
    if not forms:
        raise RuntimeError("没有可用表格版本，无法生成档案")

    fields_by_version: dict[int, list[ArchiveFormField]] = defaultdict(list)
    version_ids = [int(version.id) for _, version in forms]
    for field in (
        await session.scalars(
            select(ArchiveFormField)
            .where(ArchiveFormField.version_id.in_(version_ids))
            .order_by(ArchiveFormField.sort_order)
        )
    ).all():
        fields_by_version[int(field.version_id)].append(field)

    orgs, role_ids, admin_user_id, password_hash = await ensure_orgs_and_users(
        session, base_year=base_year
    )
    return SeedContext(
        base_year=base_year,
        orgs=orgs,
        categories=categories,
        forms=forms,
        fields_by_version=fields_by_version,
        role_ids=role_ids,
        admin_user_id=admin_user_id,
        password_hash=password_hash,
    )


def archive_status(kind: str, year: int, base_year: int) -> str:
    if year == base_year:
        return "draft"
    if kind == "PROJECT" and year == base_year - 1:
        return "submitted"
    return "archived"


def item_status(archive_status_value: str) -> str:
    if archive_status_value == "archived":
        return "finalized"
    if archive_status_value == "submitted":
        return "submitted"
    return "draft"


def revision_count(archive_status_value: str) -> int:
    if archive_status_value == "archived":
        return 3
    if archive_status_value == "submitted":
        return 2
    return 1


async def seed_archive(
    factory: Any,
    *,
    ctx: SeedContext,
    org: dict[str, Any],
    kind: str,
    year: int,
    sequence: int,
) -> int:
    archive_no = f"{PREFIX}{year}-{org['room'].code.replace('DEMO-ROOM-', '')}-{sequence:02d}"
    form, version = ctx.forms[sequence % len(ctx.forms)]
    category = ctx.categories[sequence % len(ctx.categories)]
    owner = org["teachers"][sequence % len(org["teachers"])]
    contributors = [u for u in org["teachers"] if int(u.id) != int(owner.id)]
    status = archive_status(kind, year, ctx.base_year)
    is_attachment = kind == "MAINT_ATTACH"
    archive_type = "PROJECT" if kind == "PROJECT" else "MAINTENANCE"
    mode = (
        "ATTACHMENT_ONLY"
        if is_attachment
        else "FORM_AND_ATTACHMENT"
        if archive_type == "PROJECT"
        else "FORM_ONLY"
    )
    series_key = (
        None
        if archive_type == "PROJECT"
        else f"{PREFIX}{archive_no}:form={0 if is_attachment else int(form.id)}"
    )
    now = dt.datetime.now(tz=dt.UTC)
    archived_at = (
        dt.datetime(year, 6, 30, 9, 0, tzinfo=dt.UTC)
        if status == "archived"
        else None
    )

    async with factory() as session:
        existing = await session.scalar(
            select(Archive.id).where(
                Archive.archive_no == archive_no, Archive.deleted_at.is_(None)
            )
        )
        if existing is not None:
            return 0

        archive = Archive(
            name=(
                f"{year} 年{org['room'].name}模拟"
                f"{'项目' if archive_type == 'PROJECT' else '维护'}档案 {sequence:02d}"
            ),
            archive_no=archive_no,
            category_id=int(category.id),
            college_id=int(org["college"].id),
            department_id=int(org["room"].id),
            year=year,
            responsible_user_id=int(owner.id),
            uploader_id=int(owner.id),
            archive_type=archive_type,
            archive_mode=mode,
            status=status,
            review_kind="ARCHIVE_SUBMIT" if status == "submitted" else None,
            series_key=series_key,
            lifecycle_status="active",
            archived_at=archived_at,
            description="三年完整模拟测试数据（可整体清理）",
        )
        session.add(archive)
        await session.flush()
        archive_id = int(archive.id)

        members: list[User] = []
        if archive_type == "PROJECT":
            member_specs = [("OWNER", owner), *[("CONTRIBUTOR", u) for u in contributors[:2]]]
            for role, user in member_specs:
                member = ArchiveMember(
                    archive_id=archive_id,
                    user_id=int(user.id),
                    role=role,
                    status="ready" if status == "archived" else "draft",
                    assigned_scope={"form_ids": [int(form.id)]},
                    joined_at=now,
                )
                session.add(member)
                members.append(user)
        else:
            members = [owner]

        fields = ctx.fields_by_version.get(int(version.id), [])
        content = build_content(form, fields, year)
        material_count = 3 if archive_type == "PROJECT" else 2 if not is_attachment else 1
        for material_index in range(1, material_count + 1):
            material_user = members[(material_index - 1) % len(members)]
            instance_id: int | None = None
            if not is_attachment:
                instance = ArchiveFormInstance(
                    form_id=int(form.id),
                    version_id=int(version.id),
                    archive_id=archive_id,
                    task_item_id=None,
                    year=year,
                    term=(material_index - 1) % 3,
                    college_id=int(org["college"].id),
                    department_id=int(org["room"].id),
                    created_by=int(material_user.id),
                    member_user_id=int(material_user.id),
                    seq=material_index,
                )
                session.add(instance)
                await session.flush()
                instance_id = int(instance.id)
                session.add(
                    ArchiveFormData(
                        instance_id=instance_id,
                        content=content,
                        updated_by=int(material_user.id),
                    )
                )

            material = MaintenanceItem(
                assignment_id=None,
                form_id=None if is_attachment else int(form.id),
                form_version_id=None if is_attachment else int(version.id),
                entry_id=None,
                user_id=int(material_user.id),
                college_id=int(org["college"].id),
                department_id=int(org["room"].id),
                year=year,
                term=(material_index - 1) % 3,
                status=item_status(status),
                source_type="SYSTEM_FALLBACK",
                deadline=dt.date(year, 6, 30),
                late_allowed=False,
                submitted_at=now if status in {"submitted", "archived"} else None,
                reviewed_at=now if status == "archived" else None,
                remark="三年模拟材料",
                archive_id=archive_id,
                form_instance_id=instance_id,
                title=f"{'附件材料' if is_attachment else form.name}-{year}-{material_index:02d}",
                entry_no=f"{PREFIX}{archive_no}-M{material_index:02d}",
                prev_status=None,
            )
            session.add(material)
            await session.flush()
            material_id = int(material.id)
            revisions = revision_count(status)
            for revision_no in range(1, revisions + 1):
                is_submit = revision_no == revisions and status in {"submitted", "archived"}
                session.add(
                    ArchiveRevision(
                        archive_id=archive_id,
                        maintenance_item_id=material_id,
                        revision_no=revision_no,
                        change_type="submit" if is_submit else "save",
                        title=material.title if is_submit else None,
                        entry_no=material.entry_no if is_submit else None,
                        content_json=content,
                        attachment_manifest_json=[],
                        created_by=int(material_user.id),
                        created_at=dt.datetime(
                            year,
                            min(5 + revision_no, 12),
                            10,
                            9,
                            0,
                            tzinfo=dt.UTC,
                        ),
                        note="模拟版本",
                    )
                )

        if status == "archived":
            session.add(
                ReviewRecord(
                    archive_id=archive_id,
                    reviewer_id=int(org["dept_admin"].id),
                    action="approve",
                    from_status="submitted",
                    to_status="archived",
                    reason=None,
                    version_no=1,
                )
            )

        await audit_repository.create_operation_log(
            session,
            user_id=None,
            username=DEMO_USERNAME,
            module=LOG_MODULE,
            operation_type=SEED_OPERATION,
            target_type=LOG_TARGET_TYPE,
            target_id=archive_id,
            target_name=archive_no,
            detail={
                "archive_type": archive_type,
                "mode": mode,
                "year": year,
                "college_id": int(org["college"].id),
                "department_id": int(org["room"].id),
                "owner_user_id": int(owner.id),
                "materials": material_count,
            },
        )
        await session.commit()
        return 1


async def run(*, apply: bool, reset: bool, base_year: int) -> int:
    factory = get_session_factory()
    async with factory() as session:
        existing_archives = int(
            await session.scalar(text("SELECT count(*) FROM archive")) or 0
        )
        existing_items = int(
            await session.scalar(text("SELECT count(*) FROM maintenance_item")) or 0
        )
        print(f"当前档案：{existing_archives} 条；材料：{existing_items} 条")
        if reset:
            print("--reset 将硬删全部档案链（用户 / 组织 / 表格 / 栏目保留）")
        print(
            f"计划生成：{len(DEMO_ORGS)} 个教研室 × {YEAR_SPAN} 学年 × 3 类 = "
            f"{len(DEMO_ORGS) * YEAR_SPAN * 3} 条档案"
        )
        print("计划账号：新增 demo 27 个；另复用现有测试组织账号")
        if not apply:
            print("dry-run 结束（未写库）。确认备份后加 --apply。")
            return 0

        if reset:
            stats = await reset_archive_chain(session)
            print(f"已清理：{stats}")
        ctx = await load_seed_context(session, base_year=base_year)

    written = 0
    seq = 0
    for year in years_for(base_year):
        for org in ctx.orgs:
            for kind in ("MAINT_FORM", "MAINT_ATTACH", "PROJECT"):
                seq += 1
                written += await seed_archive(
                    factory,
                    ctx=ctx,
                    org=org,
                    kind=kind,
                    year=year,
                    sequence=seq,
                )
    print(f"完成：新建档案 {written} 条")
    if written:
        from scripts import backfill_demo_pdf_versions

        await backfill_demo_pdf_versions.backfill(apply=True)
    print(f"Demo 账号密码：{PASSWORD}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="重置并生成三年完整模拟测试档案")
    parser.add_argument("--apply", action="store_true", help="写库；缺省 dry-run")
    parser.add_argument("--dry-run", action="store_true", help="显式声明只读（缺省行为）")
    parser.add_argument("--reset", action="store_true", help="先硬删全部档案链")
    parser.add_argument("--base-year", type=int, default=dt.date.today().year)
    args = parser.parse_args()
    return asyncio.run(run(apply=args.apply, reset=args.reset, base_year=args.base_year))


if __name__ == "__main__":
    raise SystemExit(main())