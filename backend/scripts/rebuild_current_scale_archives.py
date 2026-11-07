"""按当前生产规模重建档案域（不走备份，默认 dry-run）。

目标（2026-10-23 生产基线）：
- 2024/2025/2026 三学年；
- 维护档案 81 份/学年，共 243；
- 项目档案 18/18/19，共 55；
- 档案合计 298、材料 407；
- 状态：已归档 199、草稿 98、审核中 1。

实现约束：
- 清空档案域时同时清掉仅服务于旧档案的 task_batch / department_task /
  maintenance_assignment；用户、组织、栏目、表格、权限、学年、审核授权保留。
- 新档案、新材料、内容版本、PDF 和审核结论全部通过现有服务入口生成；
- 维护档案使用 create_assignments -> start_fill_item；
- 项目档案使用 create_project -> configure_project；
- 表单内容通过 form_service.save_draft 保存（富文本字段为 Markdown）；
- 支持重复执行：维护档按 series_key、项目档按标题识别已建档案，已有内容不重复写。

用法：
    python scripts/rebuild_current_scale_archives.py --dry-run
    python scripts/rebuild_current_scale_archives.py --apply
    python scripts/rebuild_current_scale_archives.py --apply --limit 2
"""
from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select, text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.auth import build_principal  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.models.academic_year import AcademicYear  # noqa: E402
from app.models.archive import Archive, ArchiveMember, ArchiveRevision  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.form import ArchiveForm, ArchiveFormField, ArchiveFormVersion  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.models.user import Role, User, UserRole  # noqa: E402
from app.repositories import identity_repository  # noqa: E402
from app.schemas.forms import DraftSaveRequest  # noqa: E402
from app.schemas.maintenance import (  # noqa: E402
    MaintenanceAssignmentCreate,
    ProjectConfig,
    ProjectConfigFormItem,
    ProjectCreate,
    ProjectSubmit,
)
from app.services import (  # noqa: E402
    archive_entry_service,
    archive_service,
    form_service,
    maintenance_chain_service,
)

YEARS = (2024, 2025, 2026)
MAINT_PER_YEAR = 81
PROJECT_PER_YEAR = {2024: 18, 2025: 18, 2026: 19}
MAINT_ARCHIVED_2026 = 2
TARGET_ARCHIVED = 199
TARGET_DRAFT = 98
TARGET_SUBMITTED = 1
TARGET_ARCHIVES = 298
TARGET_MATERIALS = 407

KIND_MAINTENANCE = "MAINTENANCE"
KIND_PROJECT = "PROJECT"
ACTION_ARCHIVED = "archived"
ACTION_SUBMITTED = "submitted"
ACTION_DRAFT = "draft"

META = {"request_ip": "127.0.0.1", "user_agent": "rebuild_current_scale_archives.py"}

PROJECT_TITLE_TEMPLATES = (
    "{year}-{next_year}学年 {form_name}教学建设与质量提升项目（第{seq:02d}项）",
    "{year}-{next_year}学年 {form_name}规范化建设与实施项目（第{seq:02d}项）",
    "{year}-{next_year}学年 {form_name}专项改革与实践项目（第{seq:02d}项）",
)

COURSES = (
    "软件工程导论", "数据结构与算法", "操作系统", "数据库原理",
    "软件测试技术", "软件项目管理", "计算机网络", "面向对象程序设计",
)
JOURNALS = ("计算机教育", "软件导刊", "实验技术与管理", "中国大学教学", "计算机工程与科学")
PUBLISHERS = ("高等教育出版社", "清华大学出版社", "机械工业出版社", "电子工业出版社")
SCHOOLS = ("北京工业大学", "哈尔滨工业大学", "北京邮电大学", "大连理工大学", "东北大学")
DESTINATIONS = ("北京某软件企业", "深圳某互联网企业", "高校从事教学科研工作", "继续攻读博士学位")
RESEARCH_AREAS = ("智能软件工程", "软件测试与质量保障", "数据管理与分析", "人机交互与可视化")
STUDENT_NAMES = ("李明", "王悦", "陈晨", "刘洋", "赵欣", "周宁", "孙浩", "高洁")


@dataclass(frozen=True)
class FieldInfo:
    key: str
    label: str
    field_type: str
    required: bool
    options: dict[str, Any]


@dataclass(frozen=True)
class FormInfo:
    form_id: int
    name: str
    form_type: str
    category_id: int
    version_id: int
    fields: tuple[FieldInfo, ...]


@dataclass(frozen=True)
class PersonInfo:
    user_id: int
    name: str


@dataclass(frozen=True)
class PlannedArchive:
    kind: str
    year: int
    seq: int
    form: FormInfo
    owner: PersonInfo
    members: tuple[PersonInfo, ...]
    target_status: str
    title: str
    deadline: dt.date
    series_key: str = ""


@dataclass(frozen=True)
class RebuildContext:
    forms: tuple[FormInfo, ...]
    teachers: tuple[PersonInfo, ...]
    room_id: int
    college_id: int
    room_name: str
    college_name: str
    super_id: int
    reviewer_id: int
    reviewer_name: str
    academic_end: dict[int, dt.date]


def _project_title(year: int, form_name: str, seq: int) -> str:
    template = PROJECT_TITLE_TEMPLATES[(year + seq) % len(PROJECT_TITLE_TEMPLATES)]
    return template.format(year=year, next_year=year + 1, form_name=form_name, seq=seq)


def build_plan(ctx: RebuildContext) -> list[PlannedArchive]:
    """生成目标清单（纯函数）。"""
    plan: list[PlannedArchive] = []
    forms = list(ctx.forms)
    teachers = list(ctx.teachers)
    if len(forms) < MAINT_PER_YEAR:
        raise ValueError(f"可用表格只有 {len(forms)} 张，少于维护档案目标 {MAINT_PER_YEAR}")
    if not teachers:
        raise ValueError("没有可用教师")
    for year_offset, year in enumerate(YEARS):
        deadline = ctx.academic_end[year]
        for idx in range(MAINT_PER_YEAR):
            form = forms[idx]
            owner = teachers[(idx + year_offset) % len(teachers)]
            target = ACTION_ARCHIVED
            if year == 2026 and idx >= MAINT_ARCHIVED_2026:
                target = ACTION_DRAFT
            series_key = archive_entry_service.build_series_key(
                college_id=ctx.college_id,
                department_id=ctx.room_id,
                owner_user_id=owner.user_id,
                category_id=form.category_id,
                form_id=form.form_id,
                year=year,
            )
            plan.append(PlannedArchive(
                kind=KIND_MAINTENANCE, year=year, seq=idx + 1,
                form=form, owner=owner, members=(owner,),
                target_status=target, title=form.name,
                deadline=deadline, series_key=series_key,
            ))
        for seq in range(1, PROJECT_PER_YEAR[year] + 1):
            form = forms[(year_offset * 19 + seq - 1) % len(forms)]
            start = (year_offset * 3 + seq - 1) % len(teachers)
            member_count = 2 if year == 2026 and seq == PROJECT_PER_YEAR[year] else 3
            members = tuple(teachers[(start + i) % len(teachers)] for i in range(member_count))
            if year <= 2024:
                target = ACTION_ARCHIVED
            elif year == 2025:
                target = ACTION_ARCHIVED if seq <= 17 else ACTION_SUBMITTED
            else:
                target = ACTION_DRAFT
            plan.append(PlannedArchive(
                kind=KIND_PROJECT, year=year, seq=seq,
                form=form, owner=members[0], members=members,
                target_status=target, title=_project_title(year, form.name, seq),
                deadline=deadline,
            ))
    return plan


def summarize_plan(plan: list[PlannedArchive]) -> dict[str, Any]:
    status: dict[str, int] = {}
    materials = 0
    for row in plan:
        status[row.target_status] = status.get(row.target_status, 0) + 1
        materials += len(row.members)
    return {
        "archives": len(plan), "materials": materials,
        "maintenance": sum(1 for row in plan if row.kind == KIND_MAINTENANCE),
        "project": sum(1 for row in plan if row.kind == KIND_PROJECT),
        "status": status,
    }

def _pick_choice(field: Any) -> str:
    options = field.options if isinstance(field.options, dict) else {}
    raw = options.get("choices") or options.get("options") or []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, dict):
                value = item.get("value") or item.get("label")
                if value is not None:
                    return str(value)
            elif item is not None:
                return str(item)
    return "符合要求"


def _number_value(label: str, year: int, seq: int, row_index: int) -> int:
    rng = random.Random(f"{year}:{seq}:{row_index}:{label}")
    if any(token in label for token in ("经费", "金额", "投入")):
        return rng.choice((5000, 10000, 20000, 30000, 50000, 80000))
    if any(token in label for token in ("学时", "学分")):
        return rng.choice((16, 24, 32, 36, 48, 64))
    if "人数" in label:
        return rng.randint(6, 48)
    if any(token in label for token in ("面积", "平方米")):
        return rng.randint(60, 220)
    if "比例" in label or "率" in label or "%" in label:
        return rng.randint(75, 98)
    return rng.randint(2, 18)


def _rich_markdown(form_name: str, label: str, year: int, seq: int, owner: str) -> str:
    return (
        f"### 基本情况\n"
        f"{year}年度，软件教研室围绕“{form_name}”开展{label}相关工作，由{owner}牵头组织，"
        f"参与教师按照教学计划分工落实，过程材料完整、责任明确。\n\n"
        f"### 主要做法\n"
        f"1. 对标专业人才培养方案，梳理本年度教学任务和课程建设重点，形成任务清单。\n"
        f"2. 结合软件工程专业实际，完善课堂教学、实践训练和质量评价环节，强化过程记录。\n"
        f"3. 组织教师开展研讨、观摩与复盘，对发现的问题明确整改措施、责任人和完成时限。\n\n"
        f"### 成效与改进\n"
        f"本年度相关任务按期完成，教师参与度较高，教学资料归档规范。下一步将继续"
        f"完善课程案例库和过程性评价标准，推动建设成果在后续教学中持续应用。"
        f"\n\n> 记录编号：{year}-{seq:03d}；记录人：{owner}。"
    )


def _value_for_field(
    field: Any,
    *,
    form: FormInfo,
    year: int,
    seq: int,
    row_index: int,
    owner: str,
    people: tuple[str, ...],
) -> Any:
    key = str(field.key or "").lower()
    label = str(field.label or key)
    field_type = str(field.field_type)
    person = people[(row_index + seq + year) % len(people)] if people else owner
    rng = random.Random(f"{form.form_id}:{year}:{seq}:{row_index}:{key}:{label}")

    if field_type == "number":
        return _number_value(label, year, seq, row_index)
    if field_type == "date":
        return f"{year}-{rng.randint(3, 11):02d}-{rng.randint(1, 27):02d}"
    if field_type in ("select", "radio", "checkbox"):
        return _pick_choice(field)

    if "成果名称" in label or (key == "name" and "成果" in form.name):
        return f"{COURSES[(seq + row_index) % len(COURSES)]}课程教学改革与实践成果"
    if key == "name" and ("立项" in form.name or label == "名称"):
        return f"面向工程能力培养的{COURSES[(seq + row_index) % len(COURSES)]}教学改革项目"
    if key in ("name", "teacher", "teacher_name", "supervisor", "author", "recorder", "host") or "姓名" in label:
        if key == "host" or "主持" in label:
            return "王海峰"
        if key == "supervisor" or "导师" in label:
            return owner
        return person
    if "性别" in label or key == "gender":
        return ("男", "女")[(row_index + seq) % 2]
    if "出生" in label or key == "birth":
        return f"{1980 + ((seq + row_index) % 16):04d}-{1 + ((seq + row_index) % 12):02d}"
    if "职称" in label or key == "title":
        return ("教授", "副教授", "讲师")[(seq + row_index) % 3]
    if any(token in label for token in ("职务", "岗位")) or key in ("post", "duty"):
        return ("教研室主任", "教学秘书", "专任教师", "课程负责人")[(seq + row_index) % 4]
    if "职责" in label or key == "duty":
        return "承担课程建设、教学组织、质量评价和青年教师指导工作"
    if any(token in label for token in ("起止", "任职", "年月")) or key in ("tenure", "period"):
        return f"{2018 + ((seq + row_index) % 6)}-09 至今"
    if "时间" in label or "日期" in label or key in ("time", "date"):
        return f"{year}-{3 + row_index % 9:02d}-{5 + row_index % 20:02d}"
    if "学历" in label or key == "education":
        return ("博士研究生", "硕士研究生")[(seq + row_index) % 2]
    if "毕业学校" in label or key == "graduate_school":
        return SCHOOLS[(seq + row_index) % len(SCHOOLS)]
    if "社会职务" in label or key == "social_post":
        return "中国计算机学会会员、软件工程专业委员会联系委员"
    if any(token in label for token in ("学术地位", "学术骨干")):
        return "省级教学团队骨干成员、校级青年学术骨干"
    if "毕业日期" in label or "毕业时间" in label:
        return f"{year}-06"
    if "研究生姓名" in label or key == "student_name":
        return STUDENT_NAMES[(seq + row_index) % len(STUDENT_NAMES)]
    if "学科" in label or key == "discipline":
        return "软件工程"
    if "研究方向" in label or key == "research_area":
        return RESEARCH_AREAS[(seq + row_index) % len(RESEARCH_AREAS)]
    if "分配去向" in label or key == "destination":
        return DESTINATIONS[(seq + row_index) % len(DESTINATIONS)]
    if "毕业生数" in label or key == "graduates":
        return _number_value(label, year, seq, row_index)
    if "课程" in label and any(token in label for token in ("名称", "课程")):
        return COURSES[(seq + row_index) % len(COURSES)]
    if "学期" in label:
        return ("第一学期", "第二学期")[(row_index + seq) % 2]
    if "班级" in label:
        return f"软件{str(year)[-2:]}{1 + (seq + row_index) % 4:02d}班"
    if "教材" in label and any(token in label for token in ("名称", "书名")):
        return f"{COURSES[(seq + row_index) % len(COURSES)]}（第{2 + row_index % 3}版）"
    if "参考书" in label and any(token in label for token in ("名称", "书名")):
        return f"{COURSES[(seq + row_index) % len(COURSES)]}学习指导与习题解析"
    if "出版社" in label or key == "publisher":
        return PUBLISHERS[(seq + row_index) % len(PUBLISHERS)]
    if any(token in label for token in ("期刊", "刊物", "杂志")):
        return JOURNALS[(seq + row_index) % len(JOURNALS)]
    if "论文" in label or "题目" in label or "成果名称" in label or "项目名称" in label:
        return f"面向工程能力培养的{COURSES[(seq + row_index) % len(COURSES)]}教学改革与实践"
    if "著作" in label or "译著" in label:
        return f"软件工程实践教程（第{1 + row_index % 3}版）"
    if "项目来源" in label or "来源" in label:
        return ("教育部产学合作协同育人项目", "省级本科教学改革项目", "校级教学改革项目")[(seq + row_index) % 3]
    if "级别" in label or "等级" in label:
        return ("国家级", "省级", "校级")[(seq + row_index) % 3]
    if "获奖" in label or "奖励" in label:
        return ("校级教学成果二等奖", "省级教学成果一等奖", "优秀指导教师")[(seq + row_index) % 3]
    if "地点" in label or "教室" in label or "实验室" in label:
        return ("软件工程实验室（实验楼A305）", "教学楼B204智慧教室", "软件工程实训中心")[(seq + row_index) % 3]
    if "参加人员" in label or "参会人员" in label:
        return "、".join(dict.fromkeys(people)) or owner
    if "参加人数" in label or "人数" in label:
        value = len(set(people)) or 1
        return value if field_type == "number" else str(value)
    if "备注" in label or ("说明" in label and field_type == "text"):
        return "相关材料已按要求整理，经教研室复核后归档。"
    if "序号" in label or key in ("index", "no"):
        return row_index + 1
    if "电话" in label or "手机" in label:
        return "010-67390000"
    if "邮箱" in label:
        return "software@example.edu.cn"
    if "地址" in label:
        return "北京市朝阳区平乐园100号"

    if field_type == "textarea" or key in {
        "record", "content", "comments", "history", "summary",
        "description", "remark_detail",
    } or any(token in label for token in ("内容", "记录", "总结", "规划", "制度", "意见", "讲评")):
        return _rich_markdown(form.name, label, year, seq, owner)

    return (
        f"{year}年度{form.name}相关工作开展规范，{label}信息完整，"
        f"经教研室审核与负责人确认后形成本记录。"
    )


def build_content(
    form: FormInfo,
    *,
    year: int,
    seq: int,
    owner: str,
    members: tuple[PersonInfo, ...],
    people_pool: tuple[PersonInfo, ...] = (),
) -> dict[str, Any]:
    """按表单真实字段生成可读内容（纯函数，结构符合 FormRenderer）。"""
    pool = people_pool or members
    people = tuple(dict.fromkeys([person.name for person in pool] or [owner]))
    usable = [field for field in form.fields if str(field.field_type) != "attachment"]

    cells: dict[str, Any] = {}
    for field in usable:
        if str(field.field_type) != "matrix":
            continue
        options = field.options if isinstance(field.options, dict) else {}
        rows = options.get("rows") or []
        columns = options.get("columns") or []
        auto = bool(options.get("auto_compute"))
        for row_index, row in enumerate(rows):
            for col_index, column in enumerate(columns):
                col_text = str(column)
                if auto and ("合计" in col_text or "%" in col_text):
                    continue
                value = _number_value(f"{row}-{column}", year, seq + row_index, col_index)
                cells[f"{row}__{column}"] = str(value)
    if form.form_type == "matrix":
        return {"cells": cells}

    if form.form_type in ("repeating", "semester_table"):
        row_count = 2 if form.form_type == "semester_table" else 3
        rows: list[dict[str, Any]] = []
        for row_index in range(row_count):
            rows.append({
                str(field.key): _value_for_field(
                    field, form=form, year=year, seq=seq, row_index=row_index,
                    owner=owner, people=people,
                )
                for field in usable
                if str(field.field_type) != "matrix"
            })
        return {"rows": rows}

    content: dict[str, Any] = {}
    for field in usable:
        if str(field.field_type) == "matrix":
            continue
        content[str(field.key)] = _value_for_field(
            field, form=form, year=year, seq=seq, row_index=0,
            owner=owner, people=people,
        )
    if cells:
        content["cells"] = cells
    return content

async def load_context(session: AsyncSession) -> RebuildContext:
    rows = (
        await session.execute(
            select(ArchiveForm, ArchiveFormVersion)
            .join(ArchiveFormVersion, ArchiveFormVersion.form_id == ArchiveForm.id)
            .where(ArchiveForm.status == 1, ArchiveFormVersion.status == 1)
            .order_by(ArchiveForm.id)
        )
    ).all()
    latest_by_form: dict[int, tuple[ArchiveForm, ArchiveFormVersion]] = {}
    for form, version in rows:
        current = latest_by_form.get(int(form.id))
        if current is None or int(version.version_no) > int(current[1].version_no):
            latest_by_form[int(form.id)] = (form, version)
    version_ids = [int(version.id) for _form, version in latest_by_form.values()]
    fields_by_version: dict[int, list[FieldInfo]] = {vid: [] for vid in version_ids}
    if version_ids:
        fields = (
            await session.scalars(
                select(ArchiveFormField)
                .where(ArchiveFormField.version_id.in_(version_ids))
                .order_by(ArchiveFormField.sort_order, ArchiveFormField.id)
            )
        ).all()
        for field in fields:
            raw_options = field.options
            options = dict(raw_options) if isinstance(raw_options, dict) else {}
            fields_by_version[int(field.version_id)].append(
                FieldInfo(
                    key=str(field.key),
                    label=str(field.label),
                    field_type=str(field.field_type),
                    required=bool(field.required),
                    options=options,
                )
            )
    forms = tuple(
        FormInfo(
            form_id=int(form.id), name=str(form.name), form_type=str(form.form_type),
            category_id=int(form.category_id or 0), version_id=int(version.id),
            fields=tuple(fields_by_version[int(version.id)]),
        )
        for form, version in latest_by_form.values()
        if form.category_id is not None
    )

    room = await session.scalar(
        select(Department)
        .where(Department.type == "ROOM", Department.deleted_at.is_(None))
        .order_by(Department.id)
        .limit(1)
    )
    if room is None:
        raise RuntimeError("没有可用教研室")
    college = await session.get(Department, int(room.parent_id or 0))
    teacher_rows = (
        await session.execute(
            select(User)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                Role.code == "TEACHER", User.deleted_at.is_(None), User.status == 1,
                User.department_id == int(room.id),
            )
            .order_by(User.id)
            .distinct()
        )
    ).scalars().all()
    teachers = tuple(PersonInfo(int(user.id), str(user.real_name or user.username)) for user in teacher_rows)
    if not teachers:
        raise RuntimeError("教研室没有可用教师")

    super_id = int(
        await session.scalar(
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(Role.code == "SUPER_ADMIN", User.deleted_at.is_(None), User.status == 1)
            .order_by(User.id)
            .limit(1)
        )
        or 0
    )
    reviewer = await session.scalar(
        select(User)
        .join(UserRole, UserRole.user_id == User.id)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            Role.code == "COLLEGE_ADMIN", User.deleted_at.is_(None), User.status == 1,
            User.college_id == int(room.parent_id or 0),
        )
        .order_by(User.id)
        .limit(1)
    )
    if not super_id or reviewer is None:
        raise RuntimeError("找不到 SUPER_ADMIN 或本院 COLLEGE_ADMIN，无法生成完整审核链")

    year_rows = (
        await session.scalars(
            select(AcademicYear)
            .where(AcademicYear.deleted_at.is_(None), AcademicYear.start_year.in_(YEARS))
            .order_by(AcademicYear.start_year)
        )
    ).all()
    academic_end = {
        int(row.start_year): row.end_date
        for row in year_rows
        if row.end_date is not None
    }
    missing_years = [year for year in YEARS if year not in academic_end]
    if missing_years:
        raise RuntimeError(f"学年未配置或缺少结束日期：{missing_years}")
    return RebuildContext(
        forms=forms, teachers=teachers, room_id=int(room.id),
        college_id=int(room.parent_id or 0), room_name=str(room.name),
        college_name=str(college.name if college is not None else "计算机学院"),
        super_id=super_id, reviewer_id=int(reviewer.id),
        reviewer_name=str(reviewer.real_name or reviewer.username),
        academic_end=academic_end,
    )


async def principal_for(session: AsyncSession, user_id: int):
    user = await identity_repository.get_user_with_roles_permissions(session, int(user_id))
    if user is None:
        raise RuntimeError(f"用户 {user_id} 不存在")
    return build_principal(user)


async def _existing_archive(session: AsyncSession, row: PlannedArchive) -> Archive | None:
    if row.kind == KIND_MAINTENANCE:
        return await session.scalar(
            select(Archive).where(
                Archive.series_key == row.series_key,
                Archive.deleted_at.is_(None),
            )
        )
    return await session.scalar(
        select(Archive).where(
            Archive.name == row.title,
            Archive.year == row.year,
            Archive.archive_type == KIND_PROJECT,
            Archive.deleted_at.is_(None),
        )
    )


async def _item_for(
    session: AsyncSession, archive_id: int, user_id: int, form_id: int
) -> MaintenanceItem | None:
    return await session.scalar(
        select(MaintenanceItem)
        .where(
            MaintenanceItem.archive_id == int(archive_id),
            MaintenanceItem.user_id == int(user_id),
            MaintenanceItem.form_id == int(form_id),
            MaintenanceItem.status != "cancelled",
        )
        .order_by(MaintenanceItem.id.desc())
        .limit(1)
    )


async def _revision_count(session: AsyncSession, item_id: int) -> int:
    return int(
        await session.scalar(
            select(func.count()).select_from(ArchiveRevision).where(
                ArchiveRevision.maintenance_item_id == int(item_id)
            )
        )
        or 0
    )


async def _ensure_item_and_content(
    session: AsyncSession,
    *,
    row: PlannedArchive,
    item: MaintenanceItem,
    people_pool: tuple[PersonInfo, ...],
) -> None:
    user_principal = await principal_for(session, int(item.user_id))
    if item.form_instance_id is None:
        started = await maintenance_chain_service.start_fill_item(
            session, principal=user_principal, item_id=int(item.id), meta=META
        )
        if not started.get("form_instance_id"):
            raise RuntimeError(f"材料 {item.id} 未能打开表单实例")
    if await _revision_count(session, int(item.id)) == 0:
        if item.form_instance_id is None:
            raise RuntimeError(f"材料 {item.id} 无表单实例")
        content = build_content(
            row.form, year=row.year, seq=row.seq,
            owner=row.owner.name, members=row.members,
            people_pool=people_pool,
        )
        await form_service.save_draft(
            session,
            principal=user_principal,
            instance_id=int(item.form_instance_id),
            payload=DraftSaveRequest(content=content),
            archive_id=int(item.archive_id) if item.archive_id else None,
        )

async def apply_maintenance(
    factory: Any, row: PlannedArchive, ctx: RebuildContext
) -> tuple[bool, str, int | None]:
    async with factory() as session:
        archive = await _existing_archive(session, row)
        created_now = archive is None
        if archive is None:
            admin_principal = await principal_for(session, ctx.super_id)
            result = await maintenance_chain_service.create_assignments(
                session,
                principal=admin_principal,
                payload=MaintenanceAssignmentCreate(
                    target_department_id=ctx.room_id,
                    user_ids=[row.owner.user_id],
                    form_id=row.form.form_id,
                    year=row.year,
                    term=0,
                    copies=1,
                    required=False,
                ),
            )
            item_ids = [int(x) for x in (result.get("items") or [])]
            if not item_ids:
                await session.rollback()
                return False, f"维护项创建被跳过：{result}", None
            item = await session.get(MaintenanceItem, item_ids[0])
            if item is None:
                await session.rollback()
                return False, "维护项创建后读取失败", None
            owner_principal = await principal_for(session, row.owner.user_id)
            started = await maintenance_chain_service.start_fill_item(
                session, principal=owner_principal, item_id=int(item.id), meta=META
            )
            archive_id = int(started.get("archive_id") or item.archive_id or 0)
            archive = await session.get(Archive, archive_id) if archive_id else None
            if archive is None:
                await session.rollback()
                return False, "维护档案未能创建", None
        else:
            item = await _item_for(session, int(archive.id), row.owner.user_id, row.form.form_id)
            if item is None:
                await session.rollback()
                return False, "既有维护档案缺少对应材料", int(archive.id)
        await _ensure_item_and_content(
            session, row=row, item=item, people_pool=ctx.teachers
        )
        if row.target_status == ACTION_ARCHIVED and str(archive.status) != ACTION_ARCHIVED:
            owner_principal = await principal_for(session, row.owner.user_id)
            await archive_entry_service.submit_maintenance_archive(
                session,
                principal=owner_principal,
                archive_id=int(archive.id),
                note="按当前系统流程重建档案",
                meta=META,
            )
        await session.commit()
        return True, "已创建" if created_now else "已补齐", int(archive.id)


async def _configure_project(
    session: AsyncSession, row: PlannedArchive, admin_principal: Any, room_id: int, college_id: int
) -> Archive:
    created = await maintenance_chain_service.create_project(
        session,
        principal=admin_principal,
        payload=ProjectCreate(
            title=row.title,
            year=row.year,
            term=0,
            college_id=college_id,
            category_id=row.form.category_id or None,
            department_ids=[room_id],
            owner_user_id=row.owner.user_id,
            contributor_ids=[member.user_id for member in row.members[1:]],
            archive_mode="FORM_ONLY",
            form_ids=[row.form.form_id],
            deadline=row.deadline,
            description=f"{row.year}年度{row.form.name}教学建设与质量提升项目",
        ),
        meta=META,
    )
    archive_id = int(created["archive_id"])
    await maintenance_chain_service.configure_project(
        session,
        principal=admin_principal,
        archive_id=archive_id,
        payload=ProjectConfig(
            archive_mode="FORM_ONLY",
            owner_user_id=row.owner.user_id,
            member_ids=[member.user_id for member in row.members[1:]],
            form_items=[
                ProjectConfigFormItem(form_id=row.form.form_id, user_id=member.user_id)
                for member in row.members
            ],
            year=row.year,
            term=0,
        ),
        meta=META,
    )
    archive = await session.get(Archive, archive_id)
    if archive is None:
        raise RuntimeError("项目档案创建后读取失败")
    return archive


async def apply_project(
    factory: Any, row: PlannedArchive, ctx: RebuildContext
) -> tuple[bool, str, int | None]:
    async with factory() as session:
        archive = await _existing_archive(session, row)
        created_now = archive is None
        admin_principal = await principal_for(session, ctx.super_id)
        if archive is None:
            await asyncio.sleep(1.05)
            archive = await _configure_project(
                session, row, admin_principal, ctx.room_id, ctx.college_id
            )
        for member in row.members:
            item = await _item_for(session, int(archive.id), member.user_id, row.form.form_id)
            if item is None:
                await session.rollback()
                return False, f"项目档案缺少成员 {member.name} 的材料", int(archive.id)
            await _ensure_item_and_content(
                session, row=row, item=item, people_pool=ctx.teachers
            )

        if row.target_status in (ACTION_SUBMITTED, ACTION_ARCHIVED) and str(archive.status) == ACTION_DRAFT:
            for contributor in row.members[1:]:
                member_row = await session.scalar(
                    select(ArchiveMember).where(
                        ArchiveMember.archive_id == int(archive.id),
                        ArchiveMember.user_id == int(contributor.user_id),
                    )
                )
                if member_row is not None and str(member_row.status) != "ready":
                    contributor_principal = await principal_for(session, contributor.user_id)
                    await maintenance_chain_service.mark_member_ready(
                        session,
                        principal=contributor_principal,
                        archive_id=int(archive.id),
                        member_id=int(member_row.id),
                        meta=META,
                    )
            owner_principal = await principal_for(session, row.owner.user_id)
            await maintenance_chain_service.owner_submit_project(
                session,
                principal=owner_principal,
                archive_id=int(archive.id),
                payload=ProjectSubmit(action="submit"),
                meta=META,
            )
            await archive_service.sync_form_pdf_versions(
                session, archive=archive, principal=owner_principal
            )

        if row.target_status == ACTION_ARCHIVED and str(archive.status) != ACTION_ARCHIVED:
            reviewer_principal = await principal_for(session, ctx.reviewer_id)
            await archive_service.review_archive(
                session,
                principal=reviewer_principal,
                archive_id=int(archive.id),
                action="approve",
                reject_reason=None,
                meta=META,
            )
        await session.commit()
        return True, "已创建" if created_now else "已补齐", int(archive.id)


async def repair_malformed_field_options(session: AsyncSession) -> int:
    """修复历史上被写成 `[null, {...}]` 的字段 options。

    这 10 个字段分布在表 73/74；form_service.specs_from_fields 读取 options 时
    假定它是对象，数组会导致保存草稿直接 500。仅把数组中的对象合并回 options，
    不改字段定义本身。
    """
    fields = (
        await session.scalars(
            select(ArchiveFormField).where(ArchiveFormField.options.is_not(None))
        )
    ).all()
    repaired = 0
    for field in fields:
        options = field.options
        if isinstance(options, list):
            merged: dict[str, Any] = {}
            for part in options:
                if isinstance(part, dict):
                    merged.update(part)
            field.options = merged
            repaired += 1
    if repaired:
        await session.commit()
    return repaired
async def reset_archive_domain(session: AsyncSession) -> dict[str, int]:
    """清空档案域及仅属于旧档案的任务配置；组织/用户/表目录/权限保留。"""
    from scripts.clear_archives import BREAK_CYCLES_SQL, DELETE_STEPS

    counts: dict[str, int] = {}
    result = await session.execute(text(BREAK_CYCLES_SQL))
    counts["archive_cycles"] = int(result.rowcount or 0)
    await session.commit()
    for _label, tables in DELETE_STEPS:
        for table in tables:
            result = await session.execute(text(f"DELETE FROM {table}"))  # noqa: S608
            counts[table] = int(result.rowcount or 0)
            await session.commit()
    for table in ("maintenance_assignment", "department_task", "task_batch"):
        result = await session.execute(text(f"DELETE FROM {table}"))  # noqa: S608
        counts[table] = int(result.rowcount or 0)
        await session.commit()
    if await session.scalar(text("SELECT to_regclass('public.archive_responsible')")):
        result = await session.execute(text("DELETE FROM archive_responsible"))
        counts["archive_responsible"] = int(result.rowcount or 0)
        await session.commit()
    if await session.scalar(text("SELECT to_regclass('public.sys_notification')")):
        result = await session.execute(text("DELETE FROM sys_notification"))
        counts["sys_notification"] = int(result.rowcount or 0)
        await session.commit()
    return counts


async def count_snapshot(session: AsyncSession) -> dict[str, int]:
    rows = (
        await session.execute(
            select(Archive.archive_type, Archive.status, func.count())
            .where(Archive.deleted_at.is_(None))
            .group_by(Archive.archive_type, Archive.status)
        )
    ).all()
    result: dict[str, int] = {}
    for archive_type, status, count in rows:
        result[f"{archive_type}:{status}"] = int(count)
    result["archives"] = int(
        await session.scalar(
            select(func.count()).select_from(Archive).where(Archive.deleted_at.is_(None))
        )
        or 0
    )
    result["materials"] = int(
        await session.scalar(
            select(func.count()).select_from(MaintenanceItem).where(MaintenanceItem.status != "cancelled")
        )
        or 0
    )
    return result


async def run(*, apply: bool, resume: bool = False, limit: int | None, factory: Any = None) -> int:
    session_factory = factory or get_session_factory()
    async with session_factory() as session:
        ctx = await load_context(session)
        plan = build_plan(ctx)
        summary = summarize_plan(plan)
        print("=" * 78)
        print("当前系统档案重建计划")
        print("=" * 78)
        print(
            f"目标：档案 {summary['archives']}（维护 {summary['maintenance']} + 项目 {summary['project']}）"
            f" / 材料 {summary['materials']}"
        )
        print(f"状态：{summary['status']}")
        print(f"组织：{ctx.college_name} / {ctx.room_name}；教师 {len(ctx.teachers)} 人")
        print(f"审核人：{ctx.reviewer_name}#{ctx.reviewer_id}；操作主体：SUPER_ADMIN#{ctx.super_id}")
        print(f"表格：{len(ctx.forms)} 张（使用每张表当前启用版本）")
        if summary["archives"] != TARGET_ARCHIVES or summary["materials"] != TARGET_MATERIALS:
            print("✗ 计划规模与目标基线不一致，拒绝继续")
            return 2
        expected_status = {
            ACTION_ARCHIVED: TARGET_ARCHIVED,
            ACTION_DRAFT: TARGET_DRAFT,
            ACTION_SUBMITTED: TARGET_SUBMITTED,
        }
        if summary["status"] != expected_status:
            print("✗ 计划状态分布与目标基线不一致，拒绝继续")
            return 2
        snapshot = await count_snapshot(session)
        print(f"当前可见档案/材料：{snapshot.get('archives', 0)} / {snapshot.get('materials', 0)}")
        await session.rollback()

    if not apply and not resume:
        print("dry-run 完成：未清库、未写库。")
        return 0

    if apply:
        print("\n开始清空档案域（用户已明确要求不备份）……")
        async with session_factory() as session:
            counts = await reset_archive_domain(session)
            counts["field_options_repaired"] = await repair_malformed_field_options(session)
        print("清理完成：", counts)
    else:
        async with session_factory() as session:
            repaired = await repair_malformed_field_options(session)
        print(f"\n续跑模式：不清库；修复字段 options {repaired} 条")

    selected = plan if limit is None else plan[:limit]
    created = 0
    failed = 0
    for index, row in enumerate(selected, start=1):
        try:
            if row.kind == KIND_MAINTENANCE:
                ok, note, archive_id = await apply_maintenance(
                    session_factory, row, ctx
                )
            else:
                ok, note, archive_id = await apply_project(
                    session_factory, row, ctx
                )
            if ok:
                created += 1
                print(
                    f"  [{index}/{len(selected)}] ✓ {row.year} {row.kind} "
                    f"{row.form.name} → #{archive_id} ({note})"
                )
            else:
                failed += 1
                print(
                    f"  [{index}/{len(selected)}] ✗ {row.year} {row.kind} "
                    f"{row.form.name}：{note}"
                )
        except Exception as exc:  # noqa: BLE001 - 单条失败继续，便于续跑
            failed += 1
            print(
                f"  [{index}/{len(selected)}] ✗ {row.year} {row.kind} "
                f"{row.form.name}：{type(exc).__name__}: {exc}"
            )
    async with session_factory() as session:
        snapshot = await count_snapshot(session)
    print("\n完成：", {"created_or_repaired": created, "failed": failed, **snapshot})
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="清空并按当前系统规模重建档案域（默认 dry-run）")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", dest="apply", action="store_false", help="只核对计划，不写库")
    group.add_argument("--apply", dest="apply", action="store_true", help="清空档案域并按服务流程重建")
    group.add_argument("--resume", dest="resume", action="store_true", help="不清库，续跑未完成的计划")
    parser.set_defaults(apply=False, resume=False)
    parser.add_argument("--limit", type=int, default=None, help="最多处理多少份档案，便于冒烟或续跑")
    args = parser.parse_args()
    return asyncio.run(run(apply=bool(args.apply), resume=bool(args.resume), limit=args.limit))


if __name__ == "__main__":
    raise SystemExit(main())
