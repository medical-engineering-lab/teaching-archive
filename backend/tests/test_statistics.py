"""统计与 Dashboard 测试（Phase 12）。

- 纯函数：维度行合并（完成率边界：required=0 记 100%）。
- 端点：权限（statistics:view / statistics:export / log:view）、无效 dimension 422。
- 集成（需 PostgreSQL）：数据范围裁剪（教师只见本人任务口径）、完成率与任务汇总同源、
  缺失明细、文件类型分布只计当前有效版本、Dashboard 指标卡与待办、导出多 sheet。
"""

from __future__ import annotations

import datetime as dt
import socket
from urllib.parse import urlparse

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.models.enums import DataScope
from app.schemas.statistics import DimensionStatRow
from app.services import statistics_service
from fastapi.testclient import TestClient

CSRF_HEADERS = {"X-CSRF-Token": "csrf-abc", "Origin": "http://localhost:5173"}

_SUPER = Principal(
    user_id=1,
    username="admin",
    real_name="管理员",
    college_id=None,
    department_id=None,
    roles=("SUPER_ADMIN",),
    permissions=frozenset(ALL_PERMISSION_CODES),
    data_scope=DataScope.ALL,
    is_super=True,
)
_TEACHER = Principal(
    user_id=4,
    username="t",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
    data_scope=DataScope.SELF,
)
_LOG_VIEWER = Principal(
    user_id=8,
    username="auditor",
    real_name="审计",
    college_id=None,
    department_id=None,
    roles=(),
    permissions=frozenset({"statistics:view", "log:view"}),
    data_scope=DataScope.SELF,
)


# --------------------------------------------------------------------------- #
# 纯函数：维度行合并与完成率边界
# --------------------------------------------------------------------------- #
def test_build_dimension_rows_completion_boundaries() -> None:
    rows = statistics_service.build_dimension_rows(
        dimension="college",
        archive_counts={10: 5, 11: 0},
        item_stats={
            10: {
                "required": 5,
                "submitted": 4,
                "pending": 3,
                "overdue": 1,
                "completed": 2,
                "reviewing": 1,
                "rejected": 1,
            },
            11: {
                "required": 0,
                "submitted": 0,
                "pending": 0,
                "overdue": 0,
                "completed": 0,
                "reviewing": 0,
                "rejected": 0,
            },
        },
        names={10: "计算机学院", 11: "外语学院"},
    )
    by_name = {row.name: row for row in rows}
    # 验收场景 1：5 项**审核通过 2 项** → 完成率 40%（提交≠完成）
    assert by_name["计算机学院"].completion_rate == 40.0
    assert by_name["计算机学院"].completed_count == 2
    assert by_name["计算机学院"].reviewing_count == 1
    assert by_name["计算机学院"].rejected_count == 1
    assert by_name["计算机学院"].pending_count == 3
    assert by_name["计算机学院"].overdue_count == 1
    # required=0 记 100%
    assert by_name["外语学院"].completion_rate == 0.0
    # 排序：按档案数降序
    assert rows[0].name == "计算机学院"


def test_build_dimension_rows_submitted_does_not_count_as_completed() -> None:
    """已提交/待审核但未通过审核 → 完成率 0%（提交 ≠ 完成）。"""
    rows = statistics_service.build_dimension_rows(
        dimension="college",
        archive_counts={10: 3},
        item_stats={
            10: {
                "required": 3,
                "submitted": 3,
                "pending": 0,
                "overdue": 0,
                "completed": 0,
                "reviewing": 3,
                "rejected": 0,
            }
        },
        names={10: "计算机学院"},
    )
    assert rows[0].submitted_count == 3
    assert rows[0].reviewing_count == 3
    assert rows[0].completed_count == 0
    assert rows[0].completion_rate == 0.0


def test_build_dimension_rows_year_label_fallback() -> None:
    rows = statistics_service.build_dimension_rows(
        dimension="year",
        archive_counts={2026: 3},
        item_stats={
            2026: {
                "required": 4,
                "submitted": 4,
                "pending": 0,
                "overdue": 0,
                "completed": 4,
                "reviewing": 0,
                "rejected": 0,
            }
        },
        names={},
    )
    assert rows[0].name == "2026-2027"
    # required=4 / completed=4 → 100%（空口径 0/0 才记 0%）
    assert rows[0].completion_rate == 100.0


def test_dimension_row_defaults() -> None:
    empty = DimensionStatRow()
    assert empty.archive_count == 0 and empty.completion_rate == 0.0


def test_maintenance_scope_clamps_department_admin() -> None:
    """Phase 57：教研室管理员（DEPARTMENT）统计被强制锁到本室，学院 / 超管可自由下钻。"""
    from app.core.auth import Principal as P
    from app.services import maintenance_stats_service as svc

    super_p = P(
        user_id=1, username="s", real_name="超管", college_id=None, department_id=None,
        roles=("SUPER_ADMIN",), permissions=frozenset(), data_scope=DataScope.ALL,
        is_super=True,
    )
    college_p = P(
        user_id=2, username="c", real_name="学院", college_id=10, department_id=None,
        roles=("COLLEGE_ADMIN",), permissions=frozenset(), data_scope=DataScope.COLLEGE,
    )
    dept_p = P(
        user_id=3, username="d", real_name="教研", college_id=10, department_id=20,
        roles=("DEPARTMENT_ADMIN",), permissions=frozenset(),
        data_scope=DataScope.DEPARTMENT,
    )

    assert svc._resolve_scope(super_p, 99) == 99
    assert svc._resolve_scope(college_p, 99) == 10
    assert svc._resolve_department(super_p, 99) == 99
    assert svc._resolve_department(college_p, 99) == 99
    # 无论前端传什么，教研室管理员都只能看本室
    assert svc._resolve_department(dept_p, 99) == 20
    assert svc._resolve_department(dept_p, None) == 20


# --------------------------------------------------------------------------- #
# 端点契约
# --------------------------------------------------------------------------- #
@pytest.fixture
def client_as(client: TestClient):
    from app.main import app

    def _as(principal: Principal) -> TestClient:
        app.dependency_overrides[get_current_principal] = lambda: principal
        client.cookies.set("tams_csrf", "csrf-abc")
        return client

    yield _as
    app.dependency_overrides.clear()
    client.cookies.clear()


def test_statistics_require_view_permission(client_as, monkeypatch) -> None:
    from app.schemas.statistics import OverviewStats

    async def _fake_overview(session, *, principal, year=None):  # noqa: ANN001, ANN202
        return OverviewStats(year=year, generated_at=dt.datetime.now(tz=dt.UTC))

    monkeypatch.setattr(statistics_service, "overview", _fake_overview)
    no_perm = Principal(
        user_id=_TEACHER.user_id,
        username=_TEACHER.username,
        real_name=_TEACHER.real_name,
        college_id=_TEACHER.college_id,
        department_id=_TEACHER.department_id,
        roles=_TEACHER.roles,
        permissions=frozenset({"archive:view"}),
        data_scope=_TEACHER.data_scope,
        is_super=False,
    )
    c = client_as(no_perm)
    resp = c.get("/api/v1/statistics/overview")
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_statistics_export_requires_export_permission(client_as) -> None:
    # 教师（SELF）默认没有 statistics:export
    c = client_as(_TEACHER)
    resp = c.get("/api/v1/statistics/export")
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301


def test_completion_rejects_unknown_dimension(client_as) -> None:
    c = client_as(_SUPER)
    resp = c.get("/api/v1/statistics/completion", params={"dimension": "weird"})
    assert resp.status_code == 422


def test_recent_activity_scope_self_without_log_view(client_as, monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def _fake_recent(session, *, user_id=None, limit=10):  # noqa: ANN001, ANN202
        captured["user_id"] = user_id
        return []

    monkeypatch.setattr(statistics_service.statistics_repository, "recent_activities", _fake_recent)
    c = client_as(_TEACHER)
    resp = c.get("/api/v1/dashboard/recent-activity")
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["scope"] == "self"
    assert captured["user_id"] == _TEACHER.user_id


def test_recent_activity_scope_all_with_log_view(client_as, monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def _fake_recent(session, *, user_id=None, limit=10):  # noqa: ANN001, ANN202
        captured["user_id"] = user_id
        return []

    monkeypatch.setattr(statistics_service.statistics_repository, "recent_activities", _fake_recent)
    c = client_as(_LOG_VIEWER)
    resp = c.get("/api/v1/dashboard/recent-activity")
    assert resp.status_code == 200
    assert resp.json()["data"]["scope"] == "all"
    assert captured["user_id"] is None


# --------------------------------------------------------------------------- #
# 集成：需 PostgreSQL
# --------------------------------------------------------------------------- #
def _db_available() -> bool:
    from app.core.config import get_settings

    try:
        parsed = urlparse(get_settings().DATABASE_URL)
        with socket.create_connection(
            (parsed.hostname or "127.0.0.1", parsed.port or 5432), timeout=0.4
        ):
            return True
    except OSError:
        return False


def _create_all(sync_session) -> None:  # noqa: ANN001
    from app.models.base import Base

    bind = sync_session.bind
    assert bind is not None
    Base.metadata.create_all(bind)


@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行统计集成测试")
@pytest.mark.asyncio
async def test_statistics_integration() -> None:
    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.models.academic_year import AcademicYear
    from app.models.category import ArchiveCategory
    from app.models.department import Department
    from app.models.maintenance import MaintenanceItem
    from app.models.user import User
    from app.schemas.archives import ArchiveCreate
    from app.services import archive_service
    from sqlalchemy import text

    init_engine()
    factory = get_session_factory()
    async with factory() as session:
        # asyncpg 不支持一次 execute 多条语句（原写法在 PG 上直接报错 → 集成测试长期形同虚设）
        await session.execute(text("DROP SCHEMA public CASCADE"))
        await session.execute(text("CREATE SCHEMA public"))
        await session.commit()
    async with factory() as session:
        await session.run_sync(_create_all)
        await session.commit()

    async with factory() as session:
        college = Department(parent_id=None, type="COLLEGE", name="计算机学院", code="C1")
        session.add(college)
        await session.flush()
        room = Department(parent_id=college.id, type="ROOM", name="软件教研室", code="R1")
        session.add(room)
        await session.flush()
        teacher = User(
            username="t1",
            password_hash="x",
            employee_no="E1",
            real_name="师一",
            status=1,
            college_id=college.id,
            department_id=room.id,
        )
        category = ArchiveCategory(name="教学大纲", code="CAT", level=1, status=1)
        year = AcademicYear(
            label="2026-2027",
            start_year=2026,
            end_year=2027,
            start_date=dt.date(2026, 9, 1),
            end_date=dt.date(2027, 8, 31),
            term1_start_date=dt.date(2026, 9, 1),
            term1_end_date=dt.date(2027, 1, 20),
            term2_start_date=dt.date(2027, 2, 20),
            term2_end_date=dt.date(2027, 7, 20),
            is_current=True,
        )
        session.add_all([teacher, category, year])
        await session.commit()
        college_id, room_id = college.id, room.id
        teacher_id = teacher.id
        category_id, year_start = category.id, year.start_year

    # 说明：2026-10-05 起「统计分析」全量改以 `maintenance_item` 为源；
    # 旧 `archive_annual_task*`（Phase 34 后不再产生新数据）不再参与任何统计指标，
    # 因此本测试直接把 5 条维护项挂在 5 个落库档案上。

    super_principal = Principal(
        user_id=teacher_id,
        username="admin",
        real_name="管理员",
        college_id=college_id,
        department_id=room_id,
        roles=("SUPER_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=DataScope.ALL,
        is_super=True,
    )
    teacher_principal = Principal(
        user_id=teacher_id,
        username="t1",
        real_name="师一",
        college_id=college_id,
        department_id=room_id,
        roles=("TEACHER",),
        permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
        data_scope=DataScope.SELF,
    )

    # 维护项：5 条（pending），各挂 1 个已落库档案 → 应提交 5
    async with factory() as session:
        maintenance_ids: list[int] = []
        archive_ids: list[int] = []
        for no in range(1, 6):
            created = await archive_service.create_archive(
                session,
                principal=super_principal,
                payload=ArchiveCreate(
                    name=f"大纲-{no}",
                    archive_no=f"DB2026-M{no}",
                    category_id=category_id,
                    college_id=college_id,
                    department_id=room_id,
                    year=year_start,
                    responsible_user_id=teacher_id,
                ),
                file=_PngUpload(),
                meta={},
            )
            item = MaintenanceItem(
                user_id=teacher_id,
                college_id=college_id,
                department_id=room_id,
                year=year_start,
                status="pending",
                deadline=dt.date(2026, 12, 31),
                archive_id=created.archive_id,
            )
            session.add(item)
            await session.flush()
            maintenance_ids.append(item.id)
            archive_ids.append(created.archive_id)
        await session.commit()
        archive1 = archive_ids[0]

    # 第 1 条维护项标记「已归档」→ 完成率分子 = 1 / 5 = 20%（提交 ≠ 完成）
    async with factory() as session:
        first_item = await session.get(MaintenanceItem, maintenance_ids[0])
        assert first_item is not None
        first_item.status = "archived"
        first_item.submitted_at = dt.datetime(2026, 9, 1, tzinfo=dt.UTC)
        await session.commit()

    async with factory() as session:
        overview_data = await statistics_service.overview(
            session, principal=super_principal, year=year_start
        )
        assert overview_data.required_count == 5
        assert overview_data.submitted_count == 1
        assert overview_data.pending_count == 4
        assert overview_data.completed_count == 1
        assert overview_data.completion_rate == 20.0

    # 软删除已归档档案 → 该维护项被「未删除档案」条件排除，完成率下降（验收场景 3）
    async with factory() as session:
        await archive_service.delete_archive(
            session, principal=super_principal, archive_id=archive1, meta={}
        )
        await session.commit()
    async with factory() as session:
        dropped = await statistics_service.overview(
            session, principal=super_principal, year=year_start
        )
        assert dropped.required_count == 4
        assert dropped.submitted_count == 0
        assert dropped.completion_rate == 0.0

    # 恢复 → 回到 20%（验收场景 4）
    async with factory() as session:
        await archive_service.restore_archive(
            session, principal=super_principal, archive_id=archive1, meta={}
        )
        await session.commit()
    async with factory() as session:
        restored = await statistics_service.overview(
            session, principal=super_principal, year=year_start
        )
        assert restored.required_count == 5
        assert restored.completion_rate == 20.0

    # 数据范围：教师（SELF）只看本人档案 → 5 条维护项负责人都是 teacher，可见
    async with factory() as session:
        teacher_view = await statistics_service.overview(
            session, principal=teacher_principal, year=year_start
        )
        assert teacher_view.required_count == 5

    # 文件类型分布只计当前有效版本（上传新版本不增加总数）
    async with factory() as session:
        file_types = await statistics_service.file_types(
            session, principal=super_principal, year=year_start
        )
        assert file_types.total == 5  # 5 个档案各 1 个 png 当前版本（曾因笛卡尔积算成 25）
        assert file_types.slices[0].file_type == "png"

    # 缺失明细：4 个未提交维护项（pending/draft）
    async with factory() as session:
        missing_data = await statistics_service.missing(
            session, principal=super_principal, year=year_start
        )
        assert missing_data.total == 4

    # Dashboard：指标卡 + 待办
    async with factory() as session:
        summary = await statistics_service.dashboard_summary(session, principal=super_principal)
        assert summary.total_archives == 5
        assert summary.year == year_start
        assert summary.college_count == 1 and summary.department_count == 1
        todos = await statistics_service.dashboard_todos(session, principal=super_principal)
        types = {todo.type for todo in todos.items}
        assert "task_pending" in types
        assert "item_due" in types or "item_overdue" in types

    # 导出：多 sheet
    async with factory() as session:
        payload_bytes = await statistics_service.export_dataset(
            session, principal=super_principal, year=year_start
        )
    assert payload_bytes.startswith(b"PK")

    # 教师视角 Dashboard 不返回组织数量
    async with factory() as session:
        teacher_summary = await statistics_service.dashboard_summary(
            session, principal=teacher_principal
        )
        assert teacher_summary.college_count is None
        assert teacher_summary.user_count is None

    await dispose_engine()


class _PngUpload:
    filename = "photo.png"

    def __init__(self) -> None:
        from PIL import Image

        buffer = __import__("io").BytesIO()
        Image.new("RGB", (40, 30), "blue").save(buffer, format="PNG")
        self._data = buffer.getvalue()
        self._offset = 0

    async def read(self, size: int = -1) -> bytes:  # noqa: ARG002
        chunk = self._data[self._offset : self._offset + 16]
        self._offset += len(chunk)
        return chunk
