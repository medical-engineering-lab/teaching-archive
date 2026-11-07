"""组织级任务唯一性与任务项负责人测试（Phase 7 迁移的核心业务变化）。

- 元数据测试：无论本机是否有 PostgreSQL 都运行，校验唯一索引定义。
- 集成测试：仅在可达 PostgreSQL 时运行，实际插入数据验证约束行为。
"""

from __future__ import annotations

import socket
from urllib.parse import urlparse

import pytest
from app.core.config import get_settings
from sqlalchemy import Index

TASK_TABLE = "archive_annual_task"
ITEM_TABLE = "archive_annual_task_item"


def _db_available() -> bool:
    """探测配置中的数据库端口是否可达，避免无谓的异步连接超时。"""
    url = get_settings().DATABASE_URL
    try:
        parsed = urlparse(url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 5432
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def _find_index(table_name: str, index_name: str) -> Index | None:
    from app.models.base import Base

    for index in Base.metadata.tables[table_name].indexes:
        if index.name == index_name:
            return index
    return None


# --------------------------------------------------------------------------- #
# 元数据：唯一索引定义（本机可跑）
# --------------------------------------------------------------------------- #
def test_task_unique_index_is_organization_level() -> None:
    """(year, term, category_id, college_id, department_id) 唯一；不含负责人。

    `term` 为方案 C 完整版新增：同一学年同一栏目在同一组织下，全学年任务与
    第一/第二学期任务各自独立，因此幂等键必须包含 `term`。
    """
    from app.models.base import Base

    table = Base.metadata.tables[TASK_TABLE]
    # 任务表不再有负责人列
    assert "responsible_user_id" not in table.columns
    # 学期列存在
    assert "term" in table.columns

    index = _find_index(TASK_TABLE, "uq_task_scope")
    assert index is not None, "缺少组织级唯一索引 uq_task_scope"
    assert index.unique is True
    assert [c.name for c in index.columns] == [
        "year",
        "term",
        "category_id",
        "college_id",
        "department_id",
    ]
    # 唯一性仅作用于未删除行（软删除后可重建同组织任务）
    where_clause = index.dialect_options["postgresql"].get("where")
    assert where_clause is not None
    assert "deleted_at" in str(where_clause)


def test_task_item_carries_responsible_and_allows_multiple() -> None:
    """任务项各自带负责人：唯一键只约束 (task_id, item_no)，不约束负责人。"""
    from app.models.base import Base

    table = Base.metadata.tables[ITEM_TABLE]
    assert "responsible_user_id" in table.columns

    unique_index = _find_index(ITEM_TABLE, "uq_task_item_no")
    assert unique_index is not None and unique_index.unique is True
    assert [c.name for c in unique_index.columns] == ["task_id", "item_no"]

    # 任何唯一索引都不得包含 responsible_user_id，否则无法多人分项
    for index in table.indexes:
        if index.unique:
            assert "responsible_user_id" not in [c.name for c in index.columns]


# --------------------------------------------------------------------------- #
# 集成：实际约束行为（需 PostgreSQL）
# --------------------------------------------------------------------------- #
def _create_all(sync_session) -> None:  # noqa: ANN001
    from app.models.base import Base

    bind = sync_session.bind
    assert bind is not None
    Base.metadata.create_all(bind)


@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行组织级唯一性集成测试")
@pytest.mark.asyncio
async def test_organization_level_uniqueness_enforced() -> None:
    from datetime import UTC, datetime

    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.models.category import ArchiveCategory
    from app.models.department import Department
    from app.models.task import ArchiveAnnualTask, ArchiveAnnualTaskItem
    from app.models.user import User
    from sqlalchemy import func, select, text
    from sqlalchemy.exc import IntegrityError

    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        await session.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
        await session.commit()
    async with factory() as session:
        await session.run_sync(_create_all)
        await session.commit()

    # 基础数据：一个学院、两个教研室、一个栏目、两名教师
    async with factory() as session:
        college = Department(parent_id=None, type="COLLEGE", name="计算机学院", code="C1")
        session.add(college)
        await session.flush()
        room1 = Department(
            parent_id=college.id, type="ROOM", name="软件教研室", code="R1"
        )
        room2 = Department(
            parent_id=college.id, type="ROOM", name="网络教研室", code="R2"
        )
        category = ArchiveCategory(name="教学大纲", code="CAT", level=1)
        teacher1 = User(
            username="t1", password_hash="x", employee_no="E1", real_name="师一", status=1
        )
        teacher2 = User(
            username="t2", password_hash="x", employee_no="E2", real_name="师二", status=1
        )
        session.add_all([room1, room2, category, teacher1, teacher2])
        await session.commit()
        college_id, room1_id, room2_id = college.id, room1.id, room2.id
        category_id, teacher1_id, teacher2_id = category.id, teacher1.id, teacher2.id

    def _task(room_id: int) -> ArchiveAnnualTask:
        return ArchiveAnnualTask(
            year=2026,
            category_id=category_id,
            college_id=college_id,
            department_id=room_id,
            required_count=0,
            submitted_count=0,
            pending_count=0,
            completion_rate=0,
            status="pending",
        )

    # 1) 同 (year, category, college, department) 第二条被拒绝
    async with factory() as session:
        session.add(_task(room1_id))
        await session.commit()
    async with factory() as session:
        session.add(_task(room1_id))
        with pytest.raises(IntegrityError):
            await session.commit()

    # 2) 不同 department 可以再建一个任务
    async with factory() as session:
        session.add(_task(room2_id))
        await session.commit()
    async with factory() as session:
        total = await session.scalar(select(func.count()).select_from(ArchiveAnnualTask))
        assert total == 2

    # 3) 同一任务下可以有多个不同负责人的任务项
    async with factory() as session:
        task = (
            await session.scalars(
                select(ArchiveAnnualTask).where(
                    ArchiveAnnualTask.department_id == room1_id
                )
            )
        ).one()
        task_id = task.id
        session.add_all(
            [
                ArchiveAnnualTaskItem(
                    task_id=task_id,
                    item_no=1,
                    title="教学大纲-师一",
                    responsible_user_id=teacher1_id,
                    status="pending",
                ),
                ArchiveAnnualTaskItem(
                    task_id=task_id,
                    item_no=2,
                    title="教学大纲-师二",
                    responsible_user_id=teacher2_id,
                    status="pending",
                ),
            ]
        )
        await session.commit()
    async with factory() as session:
        items = (
            await session.scalars(
                select(ArchiveAnnualTaskItem).where(
                    ArchiveAnnualTaskItem.task_id == task_id
                )
            )
        ).all()
        assert len(items) == 2
        assert {i.responsible_user_id for i in items} == {teacher1_id, teacher2_id}

    # 4) 软删除后可重建同组织任务（部分唯一索引只约束未删除行）
    async with factory() as session:
        task = (
            await session.scalars(
                select(ArchiveAnnualTask).where(
                    ArchiveAnnualTask.department_id == room1_id,
                    ArchiveAnnualTask.deleted_at.is_(None),
                )
            )
        ).one()
        task.deleted_at = datetime.now(tz=UTC)
        await session.commit()
    async with factory() as session:
        session.add(_task(room1_id))
        await session.commit()

    await dispose_engine()
