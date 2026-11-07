"""审计日志查询与导出测试（Phase 13）。

分层：
- 纯函数：`sanitize_detail` 读侧兜底脱敏（嵌套 dict / 列表 / 键名片段）。
- 端点：权限（`log:view` / `log:export` 仅超管）、参数校验（时间区间倒置 400）。
- 集成（需 PostgreSQL）：写入操作/登录日志 → 过滤查询 → 详情脱敏 →
  导出 xlsx 双 sheet → 导出行数上限拒绝。
"""

from __future__ import annotations

import datetime as dt
import socket
from urllib.parse import urlparse

import pytest
from app.core.auth import Principal, get_current_principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES
from app.core.errors import ErrorCode
from app.models.enums import DataScope
from app.services import log_service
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

_LOG_VIEWER = Principal(
    user_id=8,
    username="deptadmin",
    real_name="教研室管理员",
    college_id=10,
    department_id=20,
    roles=("DEPARTMENT_ADMIN",),
    permissions=frozenset({"log:view"}),
    data_scope=DataScope.DEPARTMENT,
)

_NO_PERM = Principal(
    user_id=9,
    username="teacher",
    real_name="教师",
    college_id=10,
    department_id=20,
    roles=("TEACHER",),
    permissions=frozenset({"archive:view"}),
    data_scope=DataScope.SELF,
)


# --------------------------------------------------------------------------- #
# 纯函数：读侧兜底脱敏
# --------------------------------------------------------------------------- #
def test_sanitize_detail_strips_sensitive_keys() -> None:
    detail = {
        "title": "教学大纲",
        "password": "secret123",
        "passwd": "x",
        "access_token": "abc",
        "refresh_token": "def",
        "AUTHORIZATION": "Bearer x",
        "user_credential": "y",
        "credentials": "z",
        "client_secret": "s",
        "Cookie": "sid=1",
        "Set-Cookie": "sid=1; Path=/",
        "archive_no": "DB2026-001",
    }
    cleaned = log_service.sanitize_detail(detail)
    assert cleaned is not None
    assert set(cleaned) == {"title", "archive_no"}


def test_sanitize_detail_recursive_nesting() -> None:
    """嵌套结构（Q22 确认版）：逐层剥离敏感键，大小写不敏感。"""
    detail = {
        "user": {
            "credentials": {"password": "xxx", "name": "t1"},
            "Keep": 1,
        },
        "list": [{"TOKEN_CACHE": "x"}, "plain", 3],
    }
    cleaned = log_service.sanitize_detail(detail)
    assert cleaned is not None
    # `credentials` 键本身命中片段 → 整条剥离（内层 password 一并不复存在）
    assert cleaned["user"] == {"Keep": 1}
    assert cleaned["list"][0] == {}
    assert cleaned["list"][1] == "plain"


def test_sanitize_detail_handles_nesting_and_lists() -> None:
    detail = {
        "changes": [
            {"field": "name", "old": "a", "new": "b"},
            {"refresh_token": "x"},  # 键名命中片段 → 整条剥离
        ],
        "meta": {"password_hint": "1", "keep": 2},
    }
    cleaned = log_service.sanitize_detail(detail)
    assert cleaned is not None
    assert cleaned["changes"][0] == {"field": "name", "old": "a", "new": "b"}
    assert cleaned["changes"][1] == {}
    assert cleaned["meta"] == {"keep": 2}


def test_sanitize_detail_none_passthrough() -> None:
    assert log_service.sanitize_detail(None) is None
    assert log_service.sanitize_detail({}) == {}


# --------------------------------------------------------------------------- #
# 日志归档纯函数（Phase 15）
# --------------------------------------------------------------------------- #
def test_archive_cutoff_and_file_name() -> None:
    from scripts.archive_logs import archive_file_name, cutoff_for

    now = dt.datetime(2026, 9, 28, 10, 0, tzinfo=dt.UTC)
    assert cutoff_for(365, now=now) == now - dt.timedelta(days=365)
    assert cutoff_for(0, now=now) == now
    assert archive_file_name("operation_log", now) == "operation_log-2026.jsonl"
    assert archive_file_name("sys_login_log", dt.datetime(2025, 1, 1, tzinfo=dt.UTC)) == (
        "sys_login_log-2025.jsonl"
    )


# --------------------------------------------------------------------------- #
# 端点：权限与参数校验
# --------------------------------------------------------------------------- #
@pytest.fixture
def client_as(client: TestClient):  # noqa: ANN201
    def _as(principal: Principal) -> TestClient:
        from app.main import app

        app.dependency_overrides[get_current_principal] = lambda: principal
        client.cookies.set("tams_csrf", "csrf-abc")
        return client

    yield _as
    from app.main import app

    app.dependency_overrides.clear()
    client.cookies.clear()


def test_operation_logs_requires_log_view(client_as) -> None:
    c = client_as(_NO_PERM)
    resp = c.get("/api/v1/operation-logs")
    assert resp.status_code == 403
    assert resp.json()["code"] == int(ErrorCode.PERMISSION_DENIED)


def test_login_logs_requires_log_view(client_as) -> None:
    c = client_as(_NO_PERM)
    resp = c.get("/api/v1/login-logs")
    assert resp.status_code == 403


def test_log_detail_requires_log_view(client_as) -> None:
    c = client_as(_NO_PERM)
    resp = c.get("/api/v1/operation-logs/1")
    assert resp.status_code == 403


def test_log_export_requires_log_export(client_as) -> None:
    # log:view 不等于 log:export：仅超管可导出（Q22）
    c = client_as(_LOG_VIEWER)
    resp = c.get("/api/v1/logs/export")
    assert resp.status_code == 403
    assert resp.json()["code"] == int(ErrorCode.PERMISSION_DENIED)


def test_time_range_inverted_rejected_before_db(client_as) -> None:
    """时间区间倒置在仓储访问前即拒绝（无 PostgreSQL 也稳定 400）。"""
    c = client_as(_LOG_VIEWER)
    resp = c.get(
        "/api/v1/operation-logs",
        params={
            "start_time": "2026-09-02T00:00:00Z",
            "end_time": "2026-09-01T00:00:00Z",
        },
    )
    assert resp.status_code == 400

    resp = c.get(
        "/api/v1/login-logs",
        params={
            "start_time": "2026-09-02T00:00:00Z",
            "end_time": "2026-09-01T00:00:00Z",
        },
    )
    assert resp.status_code == 400


def test_operation_logs_invalid_result_rejected(client_as) -> None:
    c = client_as(_LOG_VIEWER)
    resp = c.get("/api/v1/operation-logs", params={"result": "MAYBE"})
    assert resp.status_code == 422


def test_export_content_disposition(client_as, monkeypatch) -> None:
    async def _fake_export(session, *, operation_filters, login_filters):  # noqa: ANN001, ANN202
        assert operation_filters["module"] == "archive"
        assert login_filters["event_type"] == "LOGIN"
        return b"xlsx-bytes", 3, 1

    monkeypatch.setattr(log_service, "export_logs", _fake_export)
    c = client_as(_SUPER)
    resp = c.get(
        "/api/v1/logs/export", params={"module": "archive", "event_type": "LOGIN"}
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "attachment" in resp.headers["content-disposition"]
    assert resp.content == b"xlsx-bytes"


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


@pytest.mark.skipif(not _db_available(), reason="需要可达的 PostgreSQL 才能运行日志集成测试")
@pytest.mark.asyncio
async def test_log_query_and_export_integration(monkeypatch) -> None:
    from io import BytesIO

    from app.core.database import dispose_engine, get_session_factory, init_engine
    from app.repositories import audit_repository, log_repository
    from openpyxl import load_workbook

    init_engine()
    factory = get_session_factory()
    try:
        async with factory() as session:
            session.add_all(
                [
                    audit_repository.OperationLog(
                        user_id=7,
                        username="t1",
                        module="archive",
                        operation_type="ARCHIVE_CREATE",
                        target_type="archive",
                        target_id=11,
                        target_name="教学大纲",
                        result="SUCCESS",
                        request_ip="10.0.0.1",
                        detail={"title": "x", "password": "leak", "token": "leak"},
                    ),
                    audit_repository.OperationLog(
                        user_id=7,
                        username="t1",
                        module="auth",
                        operation_type="LOGIN",
                        result="FAILED",
                        request_ip="10.0.0.2",
                        detail={"reason": "bad credential"},
                    ),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    audit_repository.LoginLog(
                        user_id=7,
                        username="t1",
                        event_type="LOGIN",
                        result="SUCCESS",
                        request_ip="10.0.0.1",
                    ),
                    audit_repository.LoginLog(
                        username="ghost",
                        event_type="LOGIN",
                        result="FAILED",
                        failure_reason="用户不存在",
                    ),
                ]
            )
            await session.commit()

        # 列表：模块过滤 + 倒序
        async with factory() as session:
            rows, total = await log_service.list_operation_logs(
                session, page=1, page_size=10, module="archive"
            )
            assert total == 1
            assert rows[0]["module"] == "archive"
            assert rows[0]["target_name"] == "教学大纲"

        # 用户名模糊过滤
        async with factory() as session:
            _, total = await log_service.list_operation_logs(
                session, page=1, page_size=10, username="t"
            )
            assert total == 2

        # 结果过滤
        async with factory() as session:
            rows, total = await log_service.list_operation_logs(
                session, page=1, page_size=10, result="FAILED"
            )
            assert total == 1
            assert rows[0]["operation_type"] == "LOGIN"

        # 登录日志过滤
        async with factory() as session:
            rows, total = await log_service.list_login_logs(
                session, page=1, page_size=10, result="FAILED"
            )
            assert total == 1
            assert rows[0]["failure_reason"] == "用户不存在"

        # 详情：读侧兜底脱敏生效
        async with factory() as session:
            logs = await log_repository.search_operations(
                session, {"username": None, "module": "archive", "operation_type": None,
                          "target_type": None, "target_id": None, "result": None,
                          "start_time": None, "end_time": None, "request_id": None},
                page=1, page_size=1,
            )
            detail = await log_service.get_operation_log_detail(
                session, log_id=logs[0].id
            )
            assert detail["detail"] == {"title": "x"}

        # 导出：双 sheet、行数正确
        async with factory() as session:
            content, op_total, login_total = await log_service.export_logs(
                session,
                operation_filters={
                    "username": None, "module": None, "operation_type": None,
                    "target_type": None, "target_id": None, "result": None,
                    "start_time": None, "end_time": None, "request_id": None,
                },
                login_filters={
                    "username": None, "event_type": None, "result": None,
                    "start_time": None, "end_time": None,
                },
            )
            assert op_total == 2 and login_total == 2
        workbook = load_workbook(BytesIO(content))
        assert workbook.sheetnames == ["操作日志", "登录日志"]
        operation_sheet = workbook["操作日志"]
        assert operation_sheet.max_row == 3  # 表头 + 2 行
        assert operation_sheet.cell(row=1, column=1).value == "ID"
        # 详情列（第 12 列）与查询接口共用同一 sanitize_detail：
        # 写入侧 detail 带 password/token，导出必须是脱敏后的 JSON
        assert operation_sheet.cell(row=1, column=12).value == "详情"
        assert operation_sheet.cell(row=2, column=12).value == '{"title":"x"}'
        assert "leak" not in str(operation_sheet.cell(row=2, column=12).value)

        # 导出行数上限：超过 EXPORT_ROW_LIMIT 拒绝
        monkeypatch.setattr(log_service, "EXPORT_ROW_LIMIT", 1)
        async with factory() as session:
            from app.core.errors import BusinessError

            with pytest.raises(BusinessError) as exc:
                await log_service.export_logs(
                    session,
                    operation_filters={
                        "username": None, "module": None, "operation_type": None,
                        "target_type": None, "target_id": None, "result": None,
                        "start_time": None, "end_time": None, "request_id": None,
                    },
                    login_filters={
                        "username": None, "event_type": None, "result": None,
                        "start_time": None, "end_time": None,
                    },
                )
            assert exc.value.code == int(ErrorCode.VALIDATION_ERROR)

        # 导出超时（Q22 确认版③）：超过 EXPORT_TIMEOUT_SECONDS 明确失败
        monkeypatch.setattr(log_service, "EXPORT_ROW_LIMIT", 5000)
        monkeypatch.setattr(log_service, "EXPORT_TIMEOUT_SECONDS", 0)
        async with factory() as session:
            with pytest.raises(BusinessError) as timeout_exc:
                await log_service.export_logs(
                    session,
                    operation_filters={
                        "username": None, "module": None, "operation_type": None,
                        "target_type": None, "target_id": None, "result": None,
                        "start_time": None, "end_time": None, "request_id": None,
                    },
                    login_filters={
                        "username": None, "event_type": None, "result": None,
                        "start_time": None, "end_time": None,
                    },
                )
            assert timeout_exc.value.code == int(ErrorCode.INTERNAL_ERROR)
    finally:
        await dispose_engine()
