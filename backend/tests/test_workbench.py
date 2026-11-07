"""工作台聚合测试（Phase 16.7）。

无需数据库：聚合装配为纯组装逻辑，仓储一律 monkeypatch；重点验证
「领域数据而非审计日志」「范围参数正确」「各列表条数上限」。
"""

from __future__ import annotations

import asyncio
import datetime as dt

from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES
from app.models.enums import DataScope
from app.schemas.statistics import DashboardSummary, Workbench
from app.services import statistics_service


def _principal(scope: DataScope = DataScope.DEPARTMENT) -> Principal:
    return Principal(
        user_id=7,
        username="u7",
        real_name="用户",
        college_id=10,
        department_id=20,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=scope,
    )


def _make_summary() -> DashboardSummary:
    return DashboardSummary(
        total_archives=12,
        year_archives=5,
        required_count=10,
        submitted_count=4,
        completed_count=3,
        reviewing_count=1,
        rejected_count=2,
        pending_count=3,
        overdue_count=1,
        completion_rate=30.0,
        year=2026,
        generated_at=dt.datetime(2026, 9, 29, tzinfo=dt.UTC),
    )


def test_task_item_rows_accepts_maintenance_rows_without_task_id() -> None:
    """2026-10-05：「我的待办」改读维护项后没有 task_id，装配不得炸（回归 int(None) 500）。"""
    rows = [
        {
            "item_id": 11,
            "task_id": None,
            "title": "发展史（2027-01-31）",
            "status": "pending",
            "year": 2026,
            "deadline": dt.date(2027, 1, 31),
            "category_name": "发展史",
        },
        {
            "item_id": 12,
            "task_id": 99,
            "title": "遗留任务项",
            "status": "rejected",
            "year": 2026,
            "deadline": None,
            "category_name": None,
        },
    ]
    items = statistics_service._task_item_rows(rows)
    assert [i.item_id for i in items] == [11, 12]
    assert items[0].task_id is None
    assert items[0].status == "pending"
    assert items[1].task_id == 99


def test_dashboard_routes_include_workbench() -> None:
    from app.api.v1.endpoints import dashboard

    paths = [r.path for r in dashboard.router.routes]
    assert paths == [
        "/dashboard/summary",
        "/dashboard/todos",
        "/dashboard/recent-activity",
        "/dashboard/workbench",
    ]


def test_workbench_assembles_scoped_payload(monkeypatch) -> None:
    captured: dict[str, object] = {}

    async def _summary(session, *, principal):  # noqa: ANN001, ANN202
        return _make_summary()

    def _clauses(principal):  # noqa: ANN001
        # 2026-10-03：生产 `_clauses` 是**同步**函数（返回可见性条件元组），
        # 桩必须同签名，否则返回值是未 await 的协程，会被静默当参数传下去。
        return ()

    async def _due_soon(session, **kwargs):  # noqa: ANN003, ANN202
        captured["due_soon_kwargs"] = kwargs
        return 5

    async def _missing(session, **kwargs):  # noqa: ANN003, ANN202
        captured["my_kwargs"] = kwargs
        return [
            {
                "item_id": 1,
                "task_id": 5,
                "title": "A",
                "status": "pending",
                "year": 2026,
                "deadline": dt.date(2026, 10, 1),
                "category_name": "教师任课情况",
                "responsible_user_id": 7,
            }
        ]

    async def _activity(session, *, kind, limit, **kwargs):  # noqa: ANN001, ANN003, ANN202
        captured[f"activity_{kind}"] = {"limit": limit, **kwargs}
        if kind == "submitted":
            return [
                {
                    "item_id": 2,
                    "task_id": 5,
                    "title": "B",
                    "status": "submitted",
                    "year": 2026,
                    "submitted_at": dt.datetime(2026, 9, 28, tzinfo=dt.UTC),
                    "category_name": "教师任课情况",
                    "responsible_user_id": 9,
                }
            ]
        return [
            {
                "item_id": 3,
                "task_id": 5,
                "title": "C",
                "status": "rejected",
                "year": 2026,
                "reviewed_at": dt.datetime(2026, 9, 28, tzinfo=dt.UTC),
                "reject_reason": "缺少第二学期数据",
                "category_name": None,
                "responsible_user_id": 8,
            }
        ]

    async def _uploads(session, *, spec_clauses, limit):  # noqa: ANN001, ANN202
        captured["uploads_kwargs"] = {"limit": limit, "clauses": spec_clauses}
        return [
            {
                "archive_id": 9,
                "name": "2026 秋季教学大纲",
                "archive_no": "DB2026-001",
                "status": "draft",
                "year": 2026,
                "category_name": "课程教学大纲",
                "created_at": dt.datetime(2026, 9, 27, tzinfo=dt.UTC),
            }
        ]

    async def _notifications(session, *, user_id, page, page_size):  # noqa: ANN001, ANN202
        captured["notify_kwargs"] = {"user_id": user_id, "page": page, "page_size": page_size}

        from types import SimpleNamespace

        row = SimpleNamespace(
            id=1,
            type="item_overdue",
            level="DANGER",
            title="任务项已逾期",
            message="A 已逾期 2 天",
            is_read=False,
            created_at=dt.datetime(2026, 9, 29, tzinfo=dt.UTC),
        )
        return [row], 1

    monkeypatch.setattr(statistics_service, "dashboard_summary", _summary)
    monkeypatch.setattr(statistics_service, "_clauses", _clauses)
    monkeypatch.setattr(statistics_service.statistics_repository, "due_soon_count", _due_soon)
    monkeypatch.setattr(statistics_service.statistics_repository, "missing_items", _missing)
    monkeypatch.setattr(
        statistics_service.statistics_repository, "recent_item_activity", _activity
    )
    monkeypatch.setattr(statistics_service.statistics_repository, "recent_uploads", _uploads)
    monkeypatch.setattr(statistics_service.notification_repository, "list_for_user", _notifications)

    principal = _principal()
    result = asyncio.run(statistics_service.workbench(None, principal=principal))
    assert isinstance(result, Workbench)

    # 指标透传 + 即将到期计数
    assert result.metrics.year == 2026
    assert result.due_soon_count == 5
    assert captured["due_soon_kwargs"]["year"] == 2026
    assert captured["due_soon_kwargs"]["data_scope"] == DataScope.DEPARTMENT

    # 我的待办：按「本人负责人」裁剪（SELF），与角色范围无关
    assert captured["my_kwargs"]["data_scope"] == DataScope.SELF
    assert captured["my_kwargs"]["scope_user_id"] == 7
    assert [item.item_id for item in result.my_items] == [1]

    # 最近提交/退回：按角色范围裁剪；条数上限 8
    for kind in ("submitted", "rejected"):
        assert captured[f"activity_{kind}"]["limit"] == 8
        assert captured[f"activity_{kind}"]["data_scope"] == DataScope.DEPARTMENT
    assert result.recent_submissions[0].submitted_at is not None
    assert result.recent_rejections[0].reject_reason == "缺少第二学期数据"

    # 最近上传复用可见性子句；通知读本人（未读优先由仓储保证）
    assert captured["uploads_kwargs"]["limit"] == 8
    assert result.recent_uploads[0].archive_no == "DB2026-001"
    assert captured["notify_kwargs"]["user_id"] == 7
    assert captured["notify_kwargs"]["page_size"] == statistics_service.WORKBENCH_NOTIFICATION_LIMIT
    assert result.notifications[0].type == "item_overdue"
