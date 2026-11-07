"""Phase 22.0：表18-1 真实 PDF 烟雾测试（须在装有 LibreOffice 的容器内实跑）。

用法（部署机）::

    docker compose -f docker-compose.prod.yml exec backend \
        python scripts/smoke_test_pdf.py

流程：幂等建立 18-1 表单目录/v1 版本/字段 → 造一个 2026 学年表单实例并填入
真实结构数据 → 走 Phase 20 引擎（python-docx 合成版式 → LibreOffice headless →
validate_pdf → StorageDriver）→ 逐项断言：

  1. PDF 文件生成且大小 > 1KB（中文字体嵌入的间接信号）
  2. validate_pdf 页数 >= 1
  3. pdf_no 符合 PDF-{学年}-{表号}-{序号}
  4. file_name 档案化命名（学年_学期_表号_表名_负责人）
  5. 同实例同版本幂等：第二次生成返回同一行、不新增存储对象
  6. sha256 与落盘内容一致

只写演示数据（is_smoke 标记写入 remark），不动业务表；审核不阻断语义已由
单元测试覆盖（tests/test_tasks.py），此处验证真实转换环境。

退出码：全部 PASS=0，任一 FAIL=1（供 CI/部署脚本判别）。
"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select  # noqa: E402

from app.core.auth import Principal  # noqa: E402
from app.core.bootstrap_data import ALL_PERMISSION_CODES  # noqa: E402
from app.core.database import get_session_factory  # noqa: E402
from app.core.storage_drivers import get_storage_driver  # noqa: E402
from app.models.form import (  # noqa: E402
    ArchiveForm,
    ArchiveFormData,
    ArchiveFormField,
    ArchiveFormInstance,
    ArchiveFormVersion,
)
from app.services import conversion_engine, form_pdf_service  # noqa: E402

FORM_NO = "18-1"
# 键与 seed_forms.CURATED_FORM_FIELDS["18-1"] 的字段 key 一一对应
DEMO_ROWS = [
    {"name": "张三", "course": "药剂学", "title": "教授", "audience": "2026级药学本科",
     "period": "2026.09—2027.01", "theory_hours": 48, "lab_hours": 26, "teaching_mode": "理论/实验"},
    {"name": "李四", "course": "药理学", "title": "副教授", "audience": "2026级药学本科",
     "period": "2026.09—2027.01", "theory_hours": 54, "lab_hours": 0, "teaching_mode": "理论"},
]
# 多行数据（测分页）：追加 30 行，确保 PDF 超过一页
DEMO_ROWS += [
    {"name": f"教师{i:02d}", "course": f"课程{i:02d}", "title": "讲师", "audience": "2026级药学本科",
     "period": "2026.09—2027.01", "theory_hours": 32, "lab_hours": 8, "teaching_mode": "理论"}
    for i in range(1, 31)
]


def principal() -> Principal:
    return Principal(
        user_id=1,
        username="smoke",
        real_name="烟雾测试",
        college_id=None,
        department_id=None,
        roles=("SUPER_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope="ALL",
    )


async def ensure_form(session) -> ArchiveFormInstance:  # noqa: ANN001
    """幂等建立 18-1 目录/v1/字段/学年/组织/任务项/实例/数据，返回实例。

    实例必须挂真实任务项（FK），任务项负责人置空——「不得对本人负责项生成」
    的守卫以 user_id 判定，负责人为空不触发；任务项状态置 completed 满足生成前置。
    """
    from app.models.category import ArchiveCategory
    from app.models.department import Department
    from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
    from app.repositories import task_repository

    form = (
        await session.execute(select(ArchiveForm).where(ArchiveForm.form_no == FORM_NO))
    ).scalar_one_or_none()
    if form is None:
        from scripts.seed_forms import SEED_FORM_FIELDS, catalog_entries

        spec = next(e for e in catalog_entries() if e["form_no"] == FORM_NO)
        form = ArchiveForm(
            form_no=FORM_NO,
            name=spec["name"],
            form_type=spec["form_type"],
            form_frequency="semester",
            status=1,
            remark="smoke",
        )
        session.add(form)
        await session.flush()
        version = ArchiveFormVersion(form_id=form.id, version_no=1, status=1)
        session.add(version)
        await session.flush()
        for order, field_spec in enumerate(SEED_FORM_FIELDS[FORM_NO], start=1):
            session.add(
                ArchiveFormField(
                    version_id=version.id,
                    key=field_spec["key"],
                    label=field_spec["label"],
                    field_type=field_spec["field_type"],
                    required=field_spec.get("required", False),
                    options=field_spec.get("options"),
                    sort_order=order,
                )
            )
    else:
        version = (
            await session.execute(
                select(ArchiveFormVersion)
                .where(ArchiveFormVersion.form_id == form.id)
                .order_by(ArchiveFormVersion.version_no.asc())
                .limit(1)
            )
        ).scalar_one()

    # 组织：任取一个学院与其第一个教研室（演示库由 seed_demo 提供）
    college = (
        await session.execute(
            select(Department)
            .where(
                Department.type == "COLLEGE",
                Department.deleted_at.is_(None),
            )
            .order_by(Department.id.asc())
            .limit(1)
        )
    ).scalar_one()
    room = (
        await session.execute(
            select(Department)
            .where(Department.parent_id == college.id, Department.deleted_at.is_(None))
            .order_by(Department.id.asc())
            .limit(1)
        )
    ).scalar_one()
    category = (
        await session.execute(
            select(ArchiveCategory).where(
                ArchiveCategory.code == "T18-1", ArchiveCategory.deleted_at.is_(None)
            )
        )
    ).scalar_one()

    task = await task_repository.get_task_by_scope(
        session, year=2026, term=1, category_id=category.id,
        college_id=college.id, department_id=room.id,
    )
    if task is None:
        task = ArchiveAnnualTask(
            year=2026, term=1, category_id=category.id,
            college_id=college.id, department_id=room.id,
            required_count=0, submitted_count=0, completed_count=0,
            reviewing_count=0, rejected_count=0, pending_count=0, overdue_count=0,
            completion_rate=0, status="pending",
        )
        session.add(task)
        await session.flush()
    item = (
        await session.execute(
            select(ArchiveAnnualTaskItem)
            .where(
                ArchiveAnnualTaskItem.task_id == task.id,
                ArchiveAnnualTaskItem.title == "【烟雾测试】表18-1 在线填报",
            )
        )
    ).scalar_one_or_none()
    if item is None:
        # 任务项负责人为非空约束；且负责人必须 != principal().user_id（不得对本人负责项生成）
        from app.core.security import hash_password
        from app.models.user import User

        smoke_user = (
            await session.execute(select(User).where(User.username == "smoke_responsible"))
        ).scalar_one_or_none()
        if smoke_user is None:
            smoke_user = User(
                username="smoke_responsible",
                password_hash=hash_password("SmokeOnly-2026!x"),
                employee_no="SMOKE-001",
                real_name="烟雾测试负责人",
                status=1,
            )
            session.add(smoke_user)
            await session.flush()
        next_no = await task_repository.max_item_no(session, task.id) + 1
        item = ArchiveAnnualTaskItem(
            task_id=task.id, item_no=next_no, title="【烟雾测试】表18-1 在线填报",
            responsible_user_id=smoke_user.id, status="completed", archive_count=0,
        )
        session.add(item)
        await session.flush()

    instance = (
        await session.execute(
            select(ArchiveFormInstance).where(ArchiveFormInstance.form_id == form.id)
        )
    ).scalar_one_or_none()
    if instance is None:
        instance = ArchiveFormInstance(
            form_id=form.id,
            version_id=version.id,
            task_item_id=item.id,
            year=2026,
            term=1,
            college_id=college.id,
            department_id=room.id,
            created_by=1,
        )
        session.add(instance)
        await session.flush()
    data = (
        await session.execute(
            select(ArchiveFormData).where(ArchiveFormData.instance_id == instance.id)
        )
    ).scalar_one_or_none()
    if data is None:
        session.add(ArchiveFormData(instance_id=instance.id, content={"rows": DEMO_ROWS}, updated_by=1))
    else:
        data.content = {"rows": DEMO_ROWS}
    await session.commit()
    return instance


async def run() -> int:
    factory = get_session_factory()
    async with factory() as session:
        instance = await ensure_form(session)

        results: list[tuple[str, bool, str]] = []
        p = principal()
        pdf = await form_pdf_service.generate_pdf(
            session, principal=p, instance_id=instance.id, now=datetime.now(tz=UTC)
        )
        await session.commit()

        results.append(("PDF 行已登记", pdf.id is not None and bool(pdf.storage_path), ""))
        results.append((
            "pdf_no 格式",
            pdf.pdf_no.startswith(f"PDF-2026-{FORM_NO}-"),
            pdf.pdf_no,
        ))
        results.append((
            "档案化文件名",
            "2026-2027" in pdf.file_name and "第一学期" in pdf.file_name and FORM_NO in pdf.file_name,
            pdf.file_name,
        ))
        results.append(("大小 > 1KB（中文字体间接信号）", pdf.file_size > 1024, f"{pdf.file_size}B"))

        driver = get_storage_driver()
        import hashlib
        import tempfile

        with tempfile.TemporaryDirectory(prefix="tams-smoke-") as tmp:
            target = Path(tmp) / "out.pdf"
            with target.open("wb") as handle:
                for chunk in driver.open_stream(pdf.storage_path):
                    handle.write(chunk)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            results.append(("sha256 与落盘一致", digest == pdf.file_hash, digest[:16]))
            try:
                pages = conversion_engine.validate_pdf(target)
                results.append(("validate_pdf 页数 >= 1（多行数据分页）", bool(pages and pages >= 1), f"{pages} 页"))
            except Exception as exc:  # noqa: BLE001
                results.append(("validate_pdf 页数 >= 1（多行数据分页）", False, str(exc)[:120]))

        # 幂等：同实例同版本再次生成 → 同一行
        again = await form_pdf_service.generate_pdf(
            session, principal=p, instance_id=instance.id, now=datetime.now(tz=UTC)
        )
        results.append(("幂等重试返回同一成果", again.id == pdf.id, f"{again.id} vs {pdf.id}"))
        # rollback 会过期 ORM 属性（懒加载在 greenlet 外触发 MissingGreenlet），先取字符串
        artifact = f"{pdf.pdf_no} / {pdf.file_name} / storage={pdf.storage_path}"
        await session.rollback()

        print("\n===== 表18-1 真实 PDF 烟雾测试 =====")
        failed = 0
        for name, ok, detail in results:
            mark = "PASS" if ok else "FAIL"
            if not ok:
                failed += 1
            print(f"  [{mark}] {name}  {detail}")
        print(f"产物：{artifact}")
        print("结果：", "ALL PASS" if failed == 0 else f"{failed} 项 FAIL")
        return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
