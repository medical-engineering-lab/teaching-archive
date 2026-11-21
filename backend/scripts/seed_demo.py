"""演示环境种子脚本（Phase 15 收尾，database.md §6.2 升级版）。

基于真实高校「教学档案纵表 85 表」（docs/archive-forms-mapping.md）构建演示栏目树：
9 大类 + 全部子栏目，每栏目 description 记录「对应纵表表号 + 填报周期」——
填报周期是**栏目元数据备注**（轻量 C），不改变学年任务生成逻辑（Q1）。

内容（全部幂等，按唯一键 upsert）：
1. 组织：1 个学院（医学信息学系）+ 4 个教研室
2. 用户：每教研室 2 名教师（共 8 名，密码取环境变量 DEMO_PASSWORD，默认随机）
3. 栏目树：9 大类 + 70+ 子栏目（code = 表号，如 T18-1）
4. 当前学年全部叶栏目的 GLOBAL 年度要求（FIXED=1）
5. 按「主题 × 组织」发布当前学年任务（复用 task_service.publish_tasks）
6. --with-archives：为部分栏目上传最小合法样本档案（PDF/PNG/TXT/DOCX/XLSX）

用法（在 backend 目录，需 PostgreSQL 可达）：
    python scripts/seed_demo.py
    python scripts/seed_demo.py --with-archives
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from argon2 import PasswordHasher  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.user import User  # noqa: E402

MODULE = "seed_demo"

# --------------------------------------------------------------------------- #
# 演示栏目树：9 大类 + 子栏目（code = 纵表表号）
# frequency: annual / semester / on_change / first / na（详见映射文档第二节）
# --------------------------------------------------------------------------- #
FREQ_LABEL = {
    "annual": "每学年一次",
    "semester": "每学期一次",
    "on_change": "变动时记载",
    "first": "首次开设填写",
    "na": "原文未注明，默认按学年",
}


@dataclass(frozen=True)
class DemoCategory:
    code: str
    name: str
    parent: str | None
    frequency: str
    remark: str = ""


TOP_LEVEL = [
    DemoCategory("S1", "基本建设", None, "na", "对应纵表 表1-3"),
    DemoCategory("S2", "师资队伍", None, "na", "对应纵表 表4-14"),
    DemoCategory("S3", "课程与教学运行", None, "na", "对应纵表 表15-21"),
    DemoCategory("S4", "教学制度与记录", None, "na", "对应纵表 表22-46/51/55"),
    DemoCategory("S5", "学生管理", None, "annual", "对应纵表 表56-57"),
    DemoCategory("S6", "教学条件", None, "annual", "对应纵表 表60-68"),
    DemoCategory("S7", "教材与资料", None, "annual", "对应纵表 表69-77"),
    DemoCategory("S8", "教改与科研", None, "annual", "对应纵表 表78-83"),
    DemoCategory("S9", "教师奖惩", None, "annual", "对应纵表 表84-85"),
]

CHILDREN: list[DemoCategory] = [
    # S1 基本建设
    DemoCategory("T01", "发展史", "S1", "annual", "从建院、建室写起，每年补充"),
    DemoCategory("T02", "学院、教研室历届负责人", "S1", "on_change", "每变动一次记载一次"),
    DemoCategory("T03", "教学管理人员", "S1", "on_change", "有变动时填写"),
    # S2 师资队伍
    DemoCategory("T04", "历届学术带头人", "S2", "na", ""),
    DemoCategory("T05", "历届学科带头人", "S2", "na", ""),
    DemoCategory("T06", "学术骨干", "S2", "na", ""),
    DemoCategory("T07", "硕士生导师", "S2", "na", "自授予硕士点以来"),
    DemoCategory("T08", "博士生导师", "S2", "na", "自授予博士点以来"),
    DemoCategory("T09", "培养硕士研究生", "S2", "na", "自招硕士生以来"),
    DemoCategory("T10", "培养博士研究生", "S2", "na", "自招博士生以来"),
    DemoCategory("T11", "教师情况统计", "S2", "annual", ""),
    DemoCategory("T12", "教师人员简况", "S2", "na", ""),
    DemoCategory("T13", "教师培养情况", "S2", "na", ""),
    DemoCategory("T14-1", "教师在岗培训和进修情况", "S2", "na", "职称填进修时职称"),
    # S3 课程与教学运行
    DemoCategory("T15", "课程开设情况", "S3", "first", "各项均为首次开课情况"),
    DemoCategory("T16", "课程建设规划", "S3", "na", ""),
    DemoCategory("T17", "课程建设与评估", "S3", "semester", "每学期统计一次"),
    DemoCategory("T18-1", "教师任课情况", "S3", "semester", "动态表单 MVP 首选（固定列纵表）"),
    DemoCategory("T18-2", "教师双语授课情况", "S3", "semester", ""),
    DemoCategory("T18-3", "教师多媒体授课情况", "S3", "semester", ""),
    DemoCategory("T18-4", "外聘教师任课情况", "S3", "semester", ""),
    DemoCategory("T19", "教师授课情况汇总", "S3", "semester", "按系/教研室 + 授课学时"),
    DemoCategory("T20", "实验（实习）课开出情况", "S3", "na", ""),
    DemoCategory("T21-1", "实验（实习）项目", "S3", "annual", ""),
    DemoCategory("T21-2", "大学生创新基地科研项目", "S3", "annual", ""),
    # S4 教学制度与记录
    DemoCategory("T22", "试讲制度", "S4", "na", "制度页"),
    DemoCategory("T23", "新教师试讲记录", "S4", "na", "可加附页"),
    DemoCategory("T24", "新内容试讲记录", "S4", "na", ""),
    DemoCategory("T25", "集体备课制度", "S4", "na", "制度页"),
    DemoCategory("T26", "集体备课记录", "S4", "semester", ""),
    DemoCategory("T27", "教学法制度", "S4", "na", "制度页"),
    DemoCategory("T28", "教学法活动记录", "S4", "semester", ""),
    DemoCategory("T29", "教案书写制度及教案", "S4", "na", "制度页"),
    DemoCategory("T30", "实习教案制度与实习教案", "S4", "na", "制度页"),
    DemoCategory("T31", "教师授课通知制度", "S4", "na", "制度页"),
    DemoCategory("T32", "教师授课通知记录", "S4", "semester", ""),
    DemoCategory("T33", "教师授课质量评价制度", "S4", "na", "制度页"),
    DemoCategory("T35", "教师授课质量评价统计分析", "S4", "semester", "原文跳过表34"),
    DemoCategory("T36", "听课制度", "S4", "na", "制度页"),
    DemoCategory("T37", "听课登记与记录", "S4", "semester", ""),
    DemoCategory("T38", "教学任务书管理制度与任务书", "S4", "na", "制度页"),
    DemoCategory("T39", "教学任务书", "S4", "semester", "附教学任务书"),
    DemoCategory("T40", "同行专家评价制度", "S4", "na", "制度页"),
    DemoCategory("T41", "同行专家评价统计表", "S4", "semester", ""),
    DemoCategory("T42", "教学检查记录", "S4", "na", ""),
    DemoCategory("T43", "教学检查总结", "S4", "na", ""),
    DemoCategory("T44", "教学秩序检查制度", "S4", "na", "制度页"),
    DemoCategory("T45", "教学秩序检查记录", "S4", "semester", ""),
    DemoCategory("T46", "毕业生评价制度", "S4", "na", "制度页"),
    DemoCategory("T51", "考教分离制度", "S4", "na", "制度页"),
    DemoCategory("T55", "毕业实习制度与实习情况", "S4", "annual", ""),
    # S5 学生管理
    DemoCategory("T56", "学生奖励记录", "S5", "annual", ""),
    DemoCategory("T57", "学生处分记录", "S5", "annual", ""),
    # S6 教学条件
    DemoCategory("T60", "教学投入（百元以上项目）", "S6", "annual", ""),
    DemoCategory("T61", "教学设备", "S6", "annual", "购置仪器/设备/建设项目"),
    DemoCategory("T62", "教室状况", "S6", "annual", ""),
    DemoCategory("T63", "实验室状况", "S6", "annual", ""),
    DemoCategory("T64", "示教室状况", "S6", "annual", ""),
    DemoCategory("T65", "语音教室状况", "S6", "annual", ""),
    DemoCategory("T66", "CAI 教室状况", "S6", "annual", ""),
    DemoCategory("T67", "电化教室状况", "S6", "annual", ""),
    DemoCategory("T68", "实习基地建设情况", "S6", "annual", ""),
    # S7 教材与资料
    DemoCategory("T69", "使用教材", "S7", "annual", ""),
    DemoCategory("T70", "使用教学参考书", "S7", "annual", ""),
    DemoCategory("T71", "使用实验（实习）讲义", "S7", "annual", ""),
    DemoCategory("T72", "编写教材", "S7", "annual", ""),
    DemoCategory("T73", "编写教学参考书", "S7", "annual", ""),
    DemoCategory("T74", "编写实验（实习）讲义", "S7", "annual", ""),
    DemoCategory("T75", "现代教育技术开发应用情况", "S7", "annual", "CAI、模型等"),
    DemoCategory("T76", "录像教材", "S7", "annual", ""),
    DemoCategory("T77", "图书资料", "S7", "annual", "图书/期刊双子表"),
    # S8 教改与科研
    DemoCategory("T78", "教学改革规划", "S8", "na", ""),
    DemoCategory("T79-1", "教学改革立项", "S8", "annual", "附立项申报书"),
    DemoCategory("T79-2", "教学改革成果", "S8", "annual", "附成果鉴定书"),
    DemoCategory("T80", "发表教学论文、译文", "S8", "annual", ""),
    DemoCategory("T81", "发表科技论文、译文", "S8", "annual", ""),
    DemoCategory("T82", "出版著作译著", "S8", "annual", ""),
    DemoCategory("T83", "参加学术会议", "S8", "annual", ""),
    # S9 教师奖惩
    DemoCategory("T84", "教师奖惩制度", "S9", "na", "制度页"),
    DemoCategory("T85-1", "教师奖励记录", "S9", "annual", ""),
    DemoCategory("T85-2", "教师处分记录", "S9", "annual", ""),
]

DEMO_CATEGORIES = TOP_LEVEL + CHILDREN


def category_description(item: DemoCategory) -> str:
    """栏目备注 = 对应表号 + 填报周期 + 备注（轻量 C：周期是元数据，不参与任务生成）。"""
    if item.code.startswith("T"):
        scope = "表" + item.code[1:]
        parts = [f"对应纵表：{scope}"]
        parts.append(f"填报周期：{FREQ_LABEL.get(item.frequency, item.frequency)}")
        if item.remark:
            parts.append(item.remark)
    else:  # 顶级大类：remark 即对应表号区间
        parts = [f"对应纵表：{item.remark or item.code}"]
        parts.append(f"填报周期：{FREQ_LABEL.get(item.frequency, item.frequency)}")
    return "；".join(parts)


COLLEGES = [
    # 2026-11-17：合并为单一学院「医学信息学系」（原 计算机学院 + 电子工程学院）
    ("C-JX", "医学信息学系"),
]

ROOMS = [
    ("C-JX", "R-JX-RJ", "计算机应用教研室"),
    ("C-JX", "R-JX-AI", "信息系统教研室"),
    ("C-JX", "R-DZ-TX", "生物信息教研室"),
    ("C-JX", "R-DZ-DZ", "数理教研室"),
]


def _soffice_pdf(docx_bytes: bytes) -> bytes | None:
    """用本机 LibreOffice 把示例 DOCX 转成真实 PDF（预览/下载才打得开）。"""
    import shutil
    import subprocess
    import tempfile

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return None
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "demo.docx"
        src.write_bytes(docx_bytes)
        env = os.environ.copy()
        env.setdefault("HOME", tmp)
        try:
            subprocess.run(
                [soffice, "--headless", "--norestore", "--convert-to", "pdf", "--outdir", tmp, str(src)],
                check=False,
                timeout=240,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
            )
        except Exception:  # noqa: BLE001 - 转换失败时退回内置最小 PDF
            return None
        out = Path(tmp) / "demo.pdf"
        return out.read_bytes() if out.exists() else None


def _fallback_pdf() -> bytes:
    """极简但**合法**的单页 PDF（无 LibreOffice 时兜底，可被浏览器打开）。"""
    text = b"BT /F1 18 Tf 60 700 Td (TAMS demo archive) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(text) + text + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % index + body + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 %d\n" % (len(objects) + 1)
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref_at,
    )
    return bytes(out)


def _sample_docx() -> bytes:
    """真实 DOCX（python-docx），供 LibreOffice 转 PDF + 在线预览。"""
    from docx import Document

    document = Document()
    document.add_heading("计算机应用教研室教学档案（演示样本）", level=1)
    document.add_paragraph("本文件由 TAMS 演示种子脚本生成，用于验证 DOCX 上传 → PDF 转换链路。")
    table = document.add_table(rows=3, cols=3)
    table.style = "Table Grid"
    header = ["课程名称", "主讲教师", "学时"]
    for index, value in enumerate(header):
        table.cell(0, index).text = value
    rows = [
        ("软件工程", "演示教师01", "64"),
        ("数据结构", "演示教师02", "56"),
    ]
    for r, row in enumerate(rows, start=1):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _sample_pdf() -> bytes:
    return _soffice_pdf(_sample_docx()) or _fallback_pdf()


def _sample_png() -> bytes:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (640, 400), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle([20, 20, 620, 380], outline="steelblue", width=4)
    draw.text((40, 60), "TAMS demo - lab photo", fill="black")
    draw.text((40, 100), "Teaching archive sample image", fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _sample_docx_bytes() -> bytes:
    return _sample_docx()


def _sample_xlsx() -> bytes:
    """真实 XLSX（openpyxl），带表头与两行示例数据。"""
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "任课情况"
    sheet.append(["序号", "课程名称", "主讲教师", "班级", "学时"])
    sheet.append([1, "软件工程", "演示教师01", "软件2101", 64])
    sheet.append([2, "数据结构", "演示教师02", "软件2102", 56])
    for column, width in zip("ABCDE", (8, 20, 16, 14, 10), strict=False):
        sheet.column_dimensions[column].width = width
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _sample_txt() -> bytes:
    return (
        "演示档案：教学档案纵表对应材料。\n"
        "1. 本文件用于验证 TXT 上传与在线预览。\n"
        "2. 内容为演示数据，可随意删除。\n"
    ).encode("utf-8")


SAMPLE_FILES = [
    ("演示-教学大纲.pdf", _sample_pdf),
    ("演示-任课情况.docx", _sample_docx_bytes),
    ("演示-成绩单.xlsx", _sample_xlsx),
    ("演示-实验室照片.png", _sample_png),
    ("演示-通知.txt", _sample_txt),
]


async def seed_categories(session) -> dict[str, int]:
    existing = {row.code: row for row in (await session.scalars(select(ArchiveCategory))).all()}
    created = 0
    for item in DEMO_CATEGORIES:
        row = existing.get(item.code)
        if row is not None:
            # 幂等补齐（方案 C 完整版）：老演示库的栏目可能是默认 annual，
            # 按种子声明的填报周期同步，让 semester 栏目真的按学期生成任务。
            if row.form_frequency != item.frequency:
                row.form_frequency = item.frequency
            continue
        parent = existing.get(item.parent) if item.parent else None
        session.add(
            ArchiveCategory(
                parent_id=parent.id if parent else None,
                name=item.name,
                code=item.code,
                description=category_description(item),
                level=1 if item.parent is None else 2,
                form_frequency=item.frequency,
                status=1,
            )
        )
        created += 1
        # flush 后才能让后续子栏目找到父级
        await session.flush()
        existing[item.code] = (
            await session.scalars(select(ArchiveCategory).where(ArchiveCategory.code == item.code))
        ).first()
    await session.flush()
    return {"created": created, "total": len(DEMO_CATEGORIES)}


async def seed_organization(session) -> dict[str, int]:
    colleges = {row.code: row for row in (await session.scalars(select(Department))).all()}
    created = 0
    for code, name in COLLEGES:
        if code not in colleges:
            college = Department(parent_id=None, type="COLLEGE", name=name, code=code)
            session.add(college)
            await session.flush()
            colleges[code] = college
            created += 1
    for parent_code, code, name in ROOMS:
        if code not in colleges:
            room = Department(
                parent_id=colleges[parent_code].id, type="ROOM", name=name, code=code
            )
            session.add(room)
            await session.flush()
            colleges[code] = room
            created += 1
    return {"created": created, "colleges": len(COLLEGES), "rooms": len(ROOMS)}


async def retire_legacy_teachers(session) -> dict[str, int]:
    """停用早期种子里的 `demo-teacher-*`（账号已收敛到 `demo_accounts.py` 矩阵）。"""
    from datetime import UTC, datetime

    rows = (
        await session.scalars(
            select(User).where(User.username.like("demo-teacher-%"), User.deleted_at.is_(None))
        )
    ).all()
    now = datetime.now(tz=UTC)
    for row in rows:
        row.status = 0
        row.deleted_at = now
    await session.flush()
    return {"retired": len(rows)}


async def demo_teacher_users(session) -> list[User]:
    """按 `demo_accounts.TEACHERS` 顺序返回演示教师（必须都已归属学院+教研室）。

    「暂不设置档案」的教研室（`ARCHIVE_EXCLUDED_ROOM_CODES`）教师跳过——
    任务发布 / 演示档案上传都不得为其生成数据（2026-11-18 用户裁决）。
    """
    from scripts.demo_accounts import ARCHIVE_EXCLUDED_ROOM_CODES, TEACHERS

    usernames = [
        item.username
        for item in TEACHERS
        if item.room not in ARCHIVE_EXCLUDED_ROOM_CODES
    ]
    rows = (
        await session.scalars(
            select(User).where(User.username.in_(usernames), User.deleted_at.is_(None))
        )
    ).all()
    by_name = {row.username: row for row in rows}
    return [by_name[name] for name in usernames if name in by_name]


async def seed_requirements_and_tasks(session) -> dict[str, object]:
    """当前学年全部叶栏目建 GLOBAL 年度要求（FIXED=1），再按「主题 × 组织」发布任务。"""
    from app.core.auth import Principal
    from app.models.academic_year import AcademicYear
    from app.models.enums import DataScope
    from app.schemas.categories import AnnualRequirementUpsert
    from app.schemas.tasks import PublishRequest
    from app.services import category_service, task_service

    year = (
        await session.scalars(
            select(AcademicYear).where(AcademicYear.is_current.is_(True))
        )
    ).first()
    if year is None:
        return {"year": 0, "requirements": 0, "tasks": 0}

    admin = (
        await session.scalars(select(User).where(User.status == 1).limit(1))
    ).first()
    if admin is None:
        return {"year": year.start_year, "requirements": 0, "tasks": 0}
    principal = Principal(
        user_id=admin.id,
        username=admin.username,
        real_name=admin.real_name,
        college_id=admin.college_id,
        department_id=admin.department_id,
        roles=("SUPER_ADMIN",),
        permissions=frozenset({"archive_category:update", "task:manage", "task:publish"}),
        data_scope=DataScope.ALL,
        is_super=True,
    )

    requirements = 0
    for item in CHILDREN:
        row = (
            await session.scalars(
                select(ArchiveCategory).where(ArchiveCategory.code == item.code)
            )
        ).first()
        if row is None:
            continue
        await category_service.upsert_requirement(
            session,
            principal=principal,
            category_id=row.id,
            year=year.start_year,
            payload=AnnualRequirementUpsert(
                scope_type="GLOBAL",
                required=True,
                required_count_mode="FIXED",
                required_count=1,
            ),
            meta={"request_ip": None, "user_agent": "seed_demo"},
        )
        requirements += 1

    # 2) 发布任务：新模型是「主题（顶层栏目）× 组织」任务，成员按组织自动成组；
    #    未归属学院/教研室的账号会被 publish_tasks 跳过并给出原因。
    teachers = await demo_teacher_users(session)
    member_ids = [t.id for t in teachers if t.college_id and t.department_id]

    created_tasks = 0
    created_items = 0
    skipped_members = 0
    if member_ids:
        for item in TOP_LEVEL:
            if item.code not in WORK_TOPIC_CODES:
                continue  # 只发布前 5 个大类 → 每位教师 5 项档案工作
            topic = (
                await session.scalars(
                    select(ArchiveCategory).where(ArchiveCategory.code == item.code)
                )
            ).first()
            if topic is None or topic.level != 1 or topic.status != 1:
                continue
            result = await task_service.publish_tasks(
                session,
                principal=principal,
                payload=PublishRequest(
                    year=year.start_year,
                    term=0,
                    topic_ids=[topic.id],
                    member_ids=member_ids,
                    name=f"{year.start_year}学年-{item.name}-演示任务",
                    task_kind="ANNUAL",
                    bind_mode="NONE",
                    allow_extra=True,
                    requirement="演示数据：请按栏目要求整理本学年教学档案材料并上传。",
                ),
                meta={"request_ip": None, "user_agent": "seed_demo"},
            )
            created_tasks += result.created_tasks
            created_items += result.created_items
            skipped_members += result.skipped_members

    return {
        "year": year.start_year,
        "requirements": requirements,
        "members": len(member_ids),
        "created_tasks": created_tasks,
        "created_items": created_items,
        "skipped_members": skipped_members,
    }


# 每位教师的 5 项档案工作（按栏目树顺序取 S1–S5 各一张代表表）：
# (栏目 code, 文件类型, 栏目简称)
ARCHIVE_PLAN = [
    ("T01", "pdf", "发展史"),           # S1 基本建设
    ("T11", "docx", "教师情况统计"),    # S2 师资队伍
    ("T18-1", "xlsx", "任课情况"),      # S3 课程与教学运行
    ("T26", "txt", "集体备课记录"),     # S4 教学制度与记录
    ("T56", "png", "学生奖励记录"),     # S5 学生管理
]
# 前 N 项直接提交（未配置审核授权 → 免审直通 completed），其余留待办
SUBMIT_COUNT = 3
# 只发布前 5 个大类的主题任务 —— 每位教师正好 5 项档案工作
WORK_TOPIC_CODES = ("S1", "S2", "S3", "S4", "S5")

_SAMPLE_CACHE: dict[str, bytes] = {}


def sample_bytes(kind: str) -> bytes:
    """按类型取样本文件内容（全进程只生成一次，避免反复调 LibreOffice）。"""
    if kind not in _SAMPLE_CACHE:
        factories = {
            "pdf": _sample_pdf,
            "docx": _sample_docx_bytes,
            "xlsx": _sample_xlsx,
            "png": _sample_png,
            "txt": _sample_txt,
        }
        _SAMPLE_CACHE[kind] = factories[kind]()
    return _SAMPLE_CACHE[kind]


async def seed_demo_archives(session) -> dict[str, object]:
    """为 8 位演示教师上传样本档案 → 挂到对应任务项 → 提交其中一部分走审核闭环。

    每位教师 5 项档案工作（按栏目树顺序 S1–S5 各一项），前 SUBMIT_COUNT 项提交：
    提交后因未配置审核授权会「免审直通」成 completed，任务完成率因此不再是 0。
    """
    from app.core.auth import Principal
    from app.models.academic_year import AcademicYear
    from app.models.archive import Archive
    from app.models.enums import DataScope
    from app.repositories import task_repository
    from app.schemas.archives import ArchiveCreate
    from app.services import archive_service, task_service

    year = (
        await session.scalars(select(AcademicYear).where(AcademicYear.is_current.is_(True)))
    ).first()
    if year is None:
        return {"uploaded": 0, "reason": "缺少当前学年"}
    teachers = await demo_teacher_users(session)
    if not teachers:
        return {"uploaded": 0, "reason": "缺少演示教师"}

    categories = {
        row.code: row for row in (await session.scalars(select(ArchiveCategory))).all()
    }

    uploaded = linked = submitted = 0
    skipped: list[str] = []
    for index, teacher in enumerate(teachers):
        principal = Principal(
            user_id=teacher.id,
            username=teacher.username,
            real_name=teacher.real_name,
            college_id=teacher.college_id,
            department_id=teacher.department_id,
            roles=("TEACHER",),
            permissions=frozenset({"archive:create", "task:submit"}),
            data_scope=DataScope.SELF,
            is_super=True,
        )
        plan = list(ARCHIVE_PLAN)
        for offset, (code, kind, label) in enumerate(plan):
            category = categories.get(code)
            if category is None:
                skipped.append(f"{code} 栏目不存在")
                continue
            name = f"演示-{label}-{teacher.real_name}"
            exists = (
                await session.scalars(
                    select(Archive.id).where(
                        Archive.name == name,
                        Archive.category_id == category.id,
                        Archive.responsible_user_id == teacher.id,
                        Archive.year == year.start_year,
                        Archive.deleted_at.is_(None),
                    )
                )
            ).first()
            if exists is not None:
                continue
            created = await archive_service.create_archive(
                session,
                principal=principal,
                payload=ArchiveCreate(
                    name=name,
                    category_id=category.id,
                    college_id=teacher.college_id,
                    department_id=teacher.department_id,
                    year=year.start_year,
                    responsible_user_id=teacher.id,
                    task_item_id=None,
                ),
                file=_BytesReader(f"{name}.{kind}", sample_bytes(kind)),
                meta={"request_ip": None, "user_agent": "seed_demo"},
            )
            uploaded += 1

            # 挂任务项：主题 = 该栏目的顶层父节点
            if category.parent_id is None:
                continue
            task = await task_repository.get_task_by_topic_scope(
                session,
                year=year.start_year,
                term=0,
                topic_id=int(category.parent_id),
                college_id=teacher.college_id,
                department_id=teacher.department_id,
            )
            if task is None:
                skipped.append(f"{name}: 未找到对应任务")
                continue
            items = await task_repository.list_items(session, task.id)
            item = next((i for i in items if i.responsible_user_id == teacher.id), None)
            if item is None:
                skipped.append(f"{name}: 未找到对应任务项")
                continue
            archive_row = (
                await session.scalars(
                    select(Archive).where(Archive.id == int(created.archive_id))
                )
            ).first()
            if archive_row is None:
                continue
            archive_row.task_item_id = int(item.id)
            await session.flush()
            linked += 1

            # 前 2 份提交（免审直通 → completed），第 3 份留 pending 展示待办
            # 奇数序号教师多交 1 项 → 同教研室两位教师进度错开，任务出现「进行中」
            if offset < SUBMIT_COUNT + (1 if index % 2 == 1 else 0):
                try:
                    await task_service.submit_item(
                        session,
                        principal=principal,
                        item_id=int(item.id),
                        meta={"request_ip": None, "user_agent": "seed_demo"},
                    )
                    submitted += 1
                except Exception as exc:  # noqa: BLE001 - 演示数据不因单项失败整体中断
                    skipped.append(f"{name}: 提交失败 {exc}")
    await session.commit()
    return {
        "uploaded": uploaded,
        "linked": linked,
        "submitted": submitted,
        "skipped": skipped[:10],
    }


async def purge_demo_archives(session) -> dict[str, int]:
    """永久删除既有演示档案（--reset-archives 时先清后建，避免样本文件类型不符）。"""
    from app.core.auth import Principal
    from app.models.archive import Archive
    from app.models.enums import DataScope
    from app.services import archive_service

    operator = (
        await session.scalars(
            select(User).where(User.username == "admin", User.deleted_at.is_(None))
        )
    ).first()
    if operator is None:
        return {"purged": 0, "reason": "缺少 admin 账号"}
    principal = Principal(
        user_id=operator.id,
        username=operator.username,
        real_name=operator.real_name,
        college_id=operator.college_id,
        department_id=operator.department_id,
        roles=("SUPER_ADMIN",),
        permissions=frozenset({"archive:delete", "archive:purge"}),
        data_scope=DataScope.ALL,
        is_super=True,
    )
    rows = (
        await session.scalars(
            select(Archive).where(Archive.name.like("演示-%"), Archive.deleted_at.is_(None))
        )
    ).all()
    purged = 0
    for row in rows:
        await archive_service.purge_archive(
            session,
            principal=principal,
            archive_id=int(row.id),
            meta={"request_ip": None, "user_agent": "seed_demo"},
        )
        purged += 1
    await session.commit()
    return {"purged": purged}


def leaf_codes() -> list[str]:
    return [item.code for item in CHILDREN]


class _BytesReader:
    def __init__(self, filename: str, content: bytes) -> None:
        self.filename = filename
        self._content = content
        self._offset = 0

    async def read(self, size: int = -1) -> bytes:
        if self._offset >= len(self._content):
            return b""
        chunk = self._content[self._offset : self._offset + 4096]
        self._offset += len(chunk)
        return chunk


async def reset_demo_tasks(session) -> dict[str, int]:
    """清空既有任务/任务项（软删除），供 --reset 时重建。"""
    from datetime import UTC, datetime

    from sqlalchemy import update

    from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem

    now = datetime.now(tz=UTC)
    items = await session.execute(
        update(ArchiveAnnualTaskItem)
        .where(ArchiveAnnualTaskItem.deleted_at.is_(None))
        .values(deleted_at=now)
    )
    tasks = await session.execute(
        update(ArchiveAnnualTask)
        .where(ArchiveAnnualTask.deleted_at.is_(None))
        .values(deleted_at=now)
    )
    await session.flush()
    return {"items": int(items.rowcount or 0), "tasks": int(tasks.rowcount or 0)}


async def main(with_archives: bool, reset: bool = False) -> int:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    init_engine()
    factory = get_session_factory()
    stats: dict[str, object] = {}
    async with factory() as session:
        from scripts.seed_quick_users import seed_accounts

        stats["categories"] = await seed_categories(session)
        stats["organization"] = await seed_organization(session)
        stats["accounts"] = await seed_accounts(session)
        await session.commit()
        if reset:
            stats["archives_purged"] = await purge_demo_archives(session)
            stats["tasks_reset"] = await reset_demo_tasks(session)
            stats["legacy_teachers"] = await retire_legacy_teachers(session)
            await session.commit()
        stats["requirements_tasks"] = await seed_requirements_and_tasks(session)
        await session.commit()
        if with_archives:
            stats["sample_archives"] = await seed_demo_archives(session)
        # 审核授权放在档案之后：先按"免审"把演示档案落到已归档，再开启审核链，
        # 这样演示里既有历史归档，也能真实演示「提交 → 退回 → 通过」。
        from scripts.seed_review_grants import seed_review_grants

        stats["review_grants"] = await seed_review_grants(session)
    print(json.dumps(stats, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="TAMS 演示环境种子（85 表栏目树 + 组织 + 任务 + 档案）")
    parser.add_argument(
        "--with-archives",
        action="store_true",
        help="同时上传样本档案并挂任务项 / 提交（PDF/DOCX/XLSX/PNG/TXT）",
    )
    parser.add_argument(
        "--reset-archives",
        action="store_true",
        help="清空既有演示档案与任务后重建（配合 --with-archives）",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.with_archives, args.reset_archives)))
