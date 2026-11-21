"""教师端「维护档案」演示数据：3 张演示表 × 9 位教师 = 27 个维护项。

教师工作台 / 档案中心（三页签）完全由 `maintenance_item` 驱动，手工上传的档案
在教师端不可见 —— 本脚本补齐这条链路，让每位教师名下有 3 项可演示的档案工作：

| # | 演示表（栏目） | 截止日 | 终态 | 教师看到 |
| --- | --- | --- | --- | --- |
| 1 | T01 发展史 | +45 天 | pending | 待维护 |
| 2 | T11 教师情况统计 | +30 天 | pending | 待维护 |
| 3 | T18-1 教师任课情况 | +5 天 | pending | 待维护 + 即将到期 |

2026-11-18 用户裁决：「集体备课记录（演示表）」都去掉，随后又确认「学生奖励记录
（演示表）」也一并去掉 —— 原 T26（+20 天 submitted，档案留草稿「已提交未归档」）与
T56（−7 天 auto_archive，档案已归档）都从清单移除，不再生成。

幂等：表单按 `form_no` 幂等；维护项由 `create_assignments` 的统一 scope 判重兜底
（同一教师+表+组织在办则跳过），重复执行安全。

用法（backend 目录）：
    python scripts/seed_maintenance_demo.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.auth import Principal  # noqa: E402
from app.core.database import get_session_factory, init_engine  # noqa: E402
from app.core.logging import setup_logging  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.models.category import ArchiveCategory  # noqa: E402
from app.models.enums import DataScope  # noqa: E402
from app.models.form import ArchiveForm, ArchiveFormField, ArchiveFormVersion  # noqa: E402
from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.models.user import User  # noqa: E402

# (form_no, 栏目 code, 表名后缀, 截止偏移天数, 终态动作)
#   action: pending / submit / archive
# 2026-11-18 用户裁决：「集体备课记录（演示表）」都去掉（T26），随后又确认
# 「学生奖励记录（演示表）」也一并去掉（T56）—— 两者从生成清单移除，只留三张
# pending 演示表。存量残留用 remove_t26_demo_archives.py / remove_t56_demo_archives.py 清。
FORM_SPECS = [
    ("T01", "T01", "发展史", 45, "pending"),
    ("T11", "T11", "教师情况统计", 30, "pending"),
    ("T18-1", "T18-1", "教师任课情况", 5, "pending"),
]

# 每张表的示例字段：(key, label, field_type)
SAMPLE_FIELDS = [
    ("title", "材料名称", "text"),
    ("happened_at", "发生日期", "date"),
    ("amount", "数量", "number"),
    ("remark", "备注", "textarea"),
]


async def demo_teacher_users(session) -> list[User]:
    from scripts.demo_accounts import ARCHIVE_EXCLUDED_ROOM_CODES, TEACHERS

    usernames = [
        item.username
        for item in TEACHERS
        if item.room not in ARCHIVE_EXCLUDED_ROOM_CODES  # 暂不设置档案的教研室跳过
    ]
    rows = (
        await session.scalars(
            select(User).where(User.username.in_(usernames), User.deleted_at.is_(None))
        )
    ).all()
    by_name = {row.username: row for row in rows}
    return [by_name[name] for name in usernames if name in by_name]


async def ensure_form(session, *, form_no: str, category: ArchiveCategory, suffix: str) -> ArchiveForm:
    """按 form_no 幂等建「表 + 版本 + 示例字段」。"""
    form = (
        await session.scalars(
            select(ArchiveForm).where(ArchiveForm.form_no == form_no)
        )
    ).first()
    if form is None:
        top = (
            await session.scalars(
                select(ArchiveCategory).where(ArchiveCategory.id == category.parent_id)
            )
        ).first()
        form = ArchiveForm(
            form_no=form_no,
            name=f"{suffix}（演示表）",
            form_type="repeating",
            form_frequency=category.form_frequency or "annual",
            category_id=category.id,
            status=1,
            theme_code=top.code if top else None,
            theme_seq=1,
        )
        session.add(form)
        await session.flush()
    version = (
        await session.scalars(
            select(ArchiveFormVersion).where(ArchiveFormVersion.form_id == form.id)
        )
    ).first()
    if version is None:
        version = ArchiveFormVersion(form_id=form.id, version_no=1, status=1, remark="演示版本")
        session.add(version)
        await session.flush()
        for index, (key, label, field_type) in enumerate(SAMPLE_FIELDS):
            session.add(
                ArchiveFormField(
                    version_id=version.id,
                    key=key,
                    label=label,
                    field_type=field_type,
                    required=False,
                    sort_order=index,
                )
            )
        await session.flush()
    return form


async def main() -> int:
    settings = get_settings()
    setup_logging(settings.LOG_LEVEL, settings.LOG_JSON)
    init_engine()
    factory = get_session_factory()
    stats: dict[str, object] = {}
    async with factory() as session:
        from app.services import maintenance_chain_service

        teachers = await demo_teacher_users(session)
        if not teachers:
            raise SystemExit("缺少演示教师，请先跑 seed_quick_users.py")
        admin = (
            await session.scalars(
                select(User).where(User.username == "admin", User.deleted_at.is_(None))
            )
        ).first()
        operator = Principal(
            user_id=admin.id,
            username=admin.username,
            real_name=admin.real_name,
            college_id=None,
            department_id=None,
            roles=("SUPER_ADMIN",),
            permissions=frozenset({"maintenance:configure", "maintenance:assign"}),
            data_scope=DataScope.ALL,
            is_super=True,
        )

        categories = {
            row.code: row for row in (await session.scalars(select(ArchiveCategory))).all()
        }
        today = date.today()
        forms_created = assignments_created = 0
        submitted = 0
        plan: list[tuple[int, int, str]] = []  # (user_id, item_id, action)

        for form_no, cat_code, suffix, offset_days, action in FORM_SPECS:
            category = categories.get(cat_code)
            if category is None:
                stats.setdefault("skipped", []).append(f"栏目 {cat_code} 不存在")
                continue
            form = await ensure_form(
                session, form_no=form_no, category=category, suffix=suffix
            )
            forms_created += 1

            result = await maintenance_chain_service.create_assignments(
                session,
                principal=operator,
                payload=MaintenanceAssignmentCreate(
                    user_ids=[int(t.id) for t in teachers],
                    form_id=int(form.id),
                    year=today.year,
                    term=0,
                    deadline=today + timedelta(days=offset_days),
                    required=True,
                    remark=f"演示维护项 · {suffix}",
                ),
            )
            assignments_created += int(result.get("created") or 0)
            await session.commit()

        # 收集刚建/已有的维护项，按计划提交或等待自动归档
        item_rows = (
            await session.scalars(
                select(MaintenanceItem).where(
                    MaintenanceItem.user_id.in_([int(t.id) for t in teachers])
                )
            )
        ).all()
        by_key = {(int(i.user_id), int(i.form_id or 0)): i for i in item_rows}
        for form_no, cat_code, suffix, offset_days, action in FORM_SPECS:
            form = (
                await session.scalars(
                    select(ArchiveForm).where(ArchiveForm.form_no == form_no)
                )
            ).first()
            if form is None:
                continue
            for teacher in teachers:
                item = by_key.get((int(teacher.id), int(form.id)))
                if item is None:
                    continue
                plan.append((int(teacher.id), int(item.id), action))

        # action=submit：教师本人提交（档案留 draft = 「已提交未归档」）
        teacher_by_id = {int(t.id): t for t in teachers}
        for user_id, item_id, action in plan:
            if action != "submit":
                continue
            teacher = teacher_by_id[user_id]
            principal = Principal(
                user_id=teacher.id,
                username=teacher.username,
                real_name=teacher.real_name,
                college_id=teacher.college_id,
                department_id=teacher.department_id,
                roles=("TEACHER",),
                permissions=frozenset({"maintenance:self:edit", "maintenance:self:submit"}),
                data_scope=DataScope.SELF,
                is_super=False,
            )
            try:
                await maintenance_chain_service.submit_item(
                    session,
                    principal=principal,
                    item_id=item_id,
                    meta={"request_ip": None, "user_agent": "seed_maintenance_demo"},
                )
                submitted += 1
            except Exception as exc:  # noqa: BLE001
                stats.setdefault("skipped", []).append(f"item {item_id} 提交失败: {exc}")
            await session.commit()

        # action=archive：到期自动提交 + 归档（扫描截止日已过且未提交的项）
        archived_report = await maintenance_chain_service.auto_archive_due(session)
        await session.commit()

        stats["forms"] = forms_created
        stats["assignments"] = assignments_created
        stats["submitted"] = submitted
        stats["auto_archive"] = archived_report
    print(json.dumps(stats, ensure_ascii=False, default=str))
    return 0


# 延迟导入避免顶部循环依赖
from app.schemas.maintenance import MaintenanceAssignmentCreate  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
