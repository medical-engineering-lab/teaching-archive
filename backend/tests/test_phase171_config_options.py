"""Phase 171 V1：单教师维护档案批量配置器 —— 后端契约。

覆盖：

- 纯函数六态映射（`config_option_state`）与「挡路项挑选」（`pick_blocking_hit`）；
- `config_options()` 的快照装配（主题计数、已归档可选、项目档案不干扰由仓库条件保证）；
- 组织范围（学院只能本院 / 教研室只能本室）；
- `list_assignments(maintenance_only=True)` 的 SQL 过滤条件；
- 路由顺序：`/assignments/config-options` 必须排在 `/assignments/{assignment_id}` 之前。

本机无 PostgreSQL，全部打桩（与 `test_phase87_maintenance_list_parity.py` 同风格）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.api.v1.endpoints import maintenance as maintenance_ep
from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope
from app.schemas.maintenance import (
    MaintenanceConfigOption,
    MaintenanceConfigOptions,
    MaintenanceConfigTheme,
)
from app.services import maintenance_chain_service as svc
from app.services.maintenance_dedupe import (
    STATUS_ARCHIVED,
    STATUS_BLOCKED_DATA,
    STATUS_FINALIZED_NOT_ARCHIVED,
    STATUS_IN_PROGRESS,
    STATUS_UNCONFIGURED,
    STATUS_VOID,
    MaintenanceScopeHit,
    config_option_state,
    pick_blocking_hit,
)
from app.repositories.maintenance_repository import ScopeCandidate

TEACHER_ID = 101
COLLEGE_ID = 3
DEPARTMENT_ID = 12


def _principal(
    *,
    user_id: int = 1,
    college_id: int | None = COLLEGE_ID,
    department_id: int | None = None,
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username="admin",
        real_name="管理员",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset({"maintenance:configure", "maintenance:assign"}),
        data_scope=DataScope.COLLEGE if college_id and not department_id else DataScope.DEPARTMENT,
        is_super=is_super,
    )


def _candidate(
    *,
    item_id: int = 1,
    form_id: int | None = 41,
    item_status: str | None = "pending",
    archive_id: int | None = None,
    archive_status: str | None = None,
    deleted: bool = False,
) -> ScopeCandidate:
    return ScopeCandidate(
        item_id=item_id,
        item_status=item_status,
        deadline=None,
        archive_id=archive_id,
        archive_status=archive_status,
        archive_no=f"WH-{archive_id}" if archive_id else None,
        archive_deleted=deleted,
        assignment_status="active",
        form_id=form_id,
    )


# --------------------------------------------------------------------------- #
# 1. 纯函数：六态映射
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    ("blocking", "latest", "status", "selectable"),
    [
        (None, None, STATUS_UNCONFIGURED, True),
        (
            MaintenanceScopeHit(archive_id=None, archive_status=None, item_status="pending"),
            None,
            STATUS_IN_PROGRESS,
            False,
        ),
        (
            MaintenanceScopeHit(archive_id=None, archive_status=None, item_status="finalized"),
            None,
            STATUS_FINALIZED_NOT_ARCHIVED,
            False,
        ),
        (
            # 材料已取消但还没建档：既不是在办也不是待归档 → 数据异常
            MaintenanceScopeHit(archive_id=None, archive_status=None, item_status="cancelled"),
            None,
            STATUS_BLOCKED_DATA,
            False,
        ),
        (
            MaintenanceScopeHit(archive_id=9, archive_status="draft", item_status="draft"),
            None,
            STATUS_IN_PROGRESS,
            False,
        ),
        (
            MaintenanceScopeHit(archive_id=9, archive_status="reviewing", item_status="submitted"),
            None,
            STATUS_FINALIZED_NOT_ARCHIVED,
            False,
        ),
        (
            MaintenanceScopeHit(archive_id=9, archive_status="archived", item_status="draft"),
            None,
            STATUS_BLOCKED_DATA,
            False,
        ),
        (
            None,
            MaintenanceScopeHit(archive_id=9, archive_status="archived", item_status="archived"),
            STATUS_ARCHIVED,
            True,
        ),
        (
            None,
            MaintenanceScopeHit(archive_id=9, archive_status="void", item_status="cancelled"),
            STATUS_VOID,
            True,
        ),
    ],
)
def test_config_option_state_matrix(
    blocking: MaintenanceScopeHit | None,
    latest: MaintenanceScopeHit | None,
    status: str,
    selectable: bool,
) -> None:
    state = config_option_state(blocking=blocking, latest=latest)
    assert state.status == status
    assert state.can_select is selectable
    if selectable:
        assert state.blocked_reason is None
    else:
        assert state.blocked_reason


def test_config_option_state_ignores_soft_deleted_latest() -> None:
    deleted = MaintenanceScopeHit(
        archive_id=9, archive_status="archived", item_status="archived", deleted=True
    )
    state = config_option_state(blocking=None, latest=deleted)
    assert state.status == STATUS_UNCONFIGURED
    assert state.can_select is True


def test_pick_blocking_hit_prefers_open_archive() -> None:
    open_archive = MaintenanceScopeHit(
        archive_id=2, archive_status="draft", item_status="draft"
    )
    no_archive = MaintenanceScopeHit(
        archive_id=None, archive_status=None, item_status="pending"
    )
    closed = MaintenanceScopeHit(
        archive_id=1, archive_status="archived", item_status="archived"
    )
    # open 档案（优先级 0）压过「有配置未建档」（1）；已归档的直接放行
    assert pick_blocking_hit([closed, no_archive, open_archive]) is open_archive
    assert pick_blocking_hit([closed]) is None
    assert pick_blocking_hit([]) is None


# --------------------------------------------------------------------------- #
# 2. config_options：快照装配
# --------------------------------------------------------------------------- #
FORM_ROWS = [
    # (id, form_no, name, theme_code, theme_seq, theme_name, sort_order)
    (41, "F041", "课程建设规划", "S1", 1, "教学建设", 1),
    (42, "F042", "教学团队建设", "S1", 2, "教学建设", 1),
    (51, "F051", "科研项目申报", "S2", 1, "科学研究", 2),
    (52, "F052", "科研成果转化", "S2", 2, "科学研究", 2),
]


class _ConfigSession:
    """`config_options` 用到的最小会话：get(人员) + execute(表目录)。"""

    def __init__(self, *, teacher: Any | None, rows: list[Any]) -> None:
        self._teacher = teacher
        self._rows = rows

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ARG002
        return self._teacher

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(all=lambda: self._rows)


def _teacher(**overrides: Any) -> Any:
    values = {
        "id": TEACHER_ID,
        "username": "t101",
        "real_name": "张三",
        "college_id": COLLEGE_ID,
        "department_id": DEPARTMENT_ID,
        "deleted_at": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_config_options_snapshot_statuses_and_theme_counts(monkeypatch: Any) -> None:
    candidates = [
        # 41：在办（未建档）
        _candidate(item_id=1, form_id=41, item_status="pending", archive_id=None),
        # 42：上一轮已归档（材料也归档）→ 可选
        _candidate(
            item_id=2,
            form_id=42,
            item_status="archived",
            archive_id=901,
            archive_status="archived",
        ),
        # 51：已归档但材料未完成 → 数据异常
        _candidate(
            item_id=3,
            form_id=51,
            item_status="draft",
            archive_id=902,
            archive_status="archived",
        ),
        # 52：无任何记录 → 未配置
    ]

    async def _fake_list(session: Any, **kwargs: Any) -> list[ScopeCandidate]:  # noqa: ARG001
        assert kwargs["teacher_id"] == TEACHER_ID
        assert kwargs["college_id"] == COLLEGE_ID
        assert kwargs["department_id"] == DEPARTMENT_ID
        return candidates

    monkeypatch.setattr(svc.repo, "list_scope_candidates_by_org", _fake_list)
    session = _ConfigSession(teacher=_teacher(), rows=FORM_ROWS)

    result = await svc.config_options(
        session, principal=_principal(), teacher_id=TEACHER_ID, year=2026, term=1
    )

    assert isinstance(result, MaintenanceConfigOptions)
    assert result.teacher_name == "张三"
    assert (result.college_id, result.department_id) == (COLLEGE_ID, DEPARTMENT_ID)
    assert (result.year, result.term) == (2026, 1)

    by_form = {item.form_id: item for item in result.forms}
    assert by_form[41].status == STATUS_IN_PROGRESS
    assert by_form[41].can_select is False
    assert by_form[41].display_no == "S1-1"
    assert by_form[42].status == STATUS_ARCHIVED
    assert by_form[42].can_select is True
    assert by_form[42].existing_archive_id == 901
    assert by_form[51].status == STATUS_BLOCKED_DATA
    assert by_form[51].blocked_reason
    assert by_form[52].status == STATUS_UNCONFIGURED
    assert by_form[52].can_select is True

    themes = {theme.theme_code: theme for theme in result.themes}
    assert themes["S1"].total == 2
    assert themes["S1"].blocked == 1  # 41 在办；42 已归档可选
    assert themes["S2"].total == 2
    assert themes["S2"].blocked == 1  # 51 异常；52 未配置


@pytest.mark.asyncio
async def test_config_options_rejects_teacher_out_of_college(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        svc.repo, "list_scope_candidates_by_org", lambda *a, **k: []
    )  # 不应被调用
    session = _ConfigSession(
        teacher=_teacher(college_id=COLLEGE_ID + 1), rows=FORM_ROWS
    )
    with pytest.raises(BusinessError) as exc:
        await svc.config_options(
            session, principal=_principal(college_id=COLLEGE_ID), teacher_id=TEACHER_ID
        )
    assert exc.value.code == ErrorCode.DATA_SCOPE_DENIED


@pytest.mark.asyncio
async def test_config_options_department_admin_only_own_room() -> None:
    session = _ConfigSession(teacher=_teacher(department_id=DEPARTMENT_ID + 1), rows=[])
    with pytest.raises(BusinessError) as exc:
        await svc.config_options(
            session,
            principal=_principal(college_id=None, department_id=DEPARTMENT_ID),
            teacher_id=TEACHER_ID,
        )
    assert exc.value.code == ErrorCode.DATA_SCOPE_DENIED


@pytest.mark.asyncio
async def test_config_options_rejects_other_teacher_without_department() -> None:
    """管理员查看别人时，目标人员没有教研室仍拒绝。"""
    session = _ConfigSession(teacher=_teacher(department_id=None), rows=[])
    with pytest.raises(BusinessError) as exc:
        await svc.config_options(session, principal=_principal(), teacher_id=TEACHER_ID)
    assert exc.value.code == ErrorCode.INVALID_PARAMETER


@pytest.mark.asyncio
async def test_config_options_college_admin_self_uses_college_scope(
    monkeypatch: Any,
) -> None:
    """学院管理员给自己配置时，没有教研室也要落到学院节点。"""
    seen: dict[str, Any] = {}

    async def fake_list(session: Any, **kwargs: Any) -> list[ScopeCandidate]:  # noqa: ARG001
        seen.update(kwargs)
        return []

    monkeypatch.setattr(svc.repo, "list_scope_candidates_by_org", fake_list)
    principal = _principal(
        user_id=TEACHER_ID,
        college_id=COLLEGE_ID,
        department_id=None,
    )
    session = _ConfigSession(teacher=_teacher(department_id=None), rows=FORM_ROWS)

    result = await svc.config_options(
        session,
        principal=principal,
        teacher_id=TEACHER_ID,
        year=2026,
    )

    assert result.college_id == COLLEGE_ID
    assert result.department_id == COLLEGE_ID
    assert seen["college_id"] == COLLEGE_ID
    assert seen["department_id"] == COLLEGE_ID
    assert len(result.forms) == len(FORM_ROWS)


# --------------------------------------------------------------------------- #
# 3. list_assignments(maintenance_only=True)：只留维护档案
# --------------------------------------------------------------------------- #
class _CapturingSession:
    def __init__(self) -> None:
        self.statements: list[Any] = []

    async def execute(self, stmt: Any) -> Any:
        self.statements.append(stmt)
        return SimpleNamespace(all=list)

    async def scalar(self, stmt: Any) -> Any:
        self.statements.append(stmt)
        return 0

    async def scalars(self, stmt: Any) -> Any:
        self.statements.append(stmt)
        return SimpleNamespace(all=list)


def _compiled(session: _CapturingSession) -> str:
    dialect = postgresql.dialect()
    return " ".join(
        str(stmt.compile(dialect=dialect)) for stmt in session.statements
    )


@pytest.mark.asyncio
async def test_list_assignments_maintenance_only_filters_project_rows() -> None:
    session = _CapturingSession()
    await svc.list_assignments(
        session,
        principal=_principal(college_id=None, department_id=DEPARTMENT_ID),
        maintenance_only=True,
    )
    sql = _compiled(session)
    assert "NOT IN" in sql.upper()
    assert "archive_type" in sql
    # 未派发行 / 未建档行必须保留（修复入口），所以过滤是 OR 结构
    assert "maintenance_item.id IS NULL" in sql


@pytest.mark.asyncio
async def test_list_assignments_default_keeps_project_rows() -> None:
    session = _CapturingSession()
    await svc.list_assignments(
        session,
        principal=_principal(college_id=None, department_id=DEPARTMENT_ID),
    )
    sql = _compiled(session)
    assert "NOT IN" not in sql.upper()


# --------------------------------------------------------------------------- #
# 4. 契约：schema 字段 / 路由顺序
# --------------------------------------------------------------------------- #
def test_config_options_route_serializes_pydantic_payload(client: Any, monkeypatch: Any) -> None:
    """回归：服务层返回模型时，FastAPI 必须按真实 response_model 完成序列化。

    只测 service.config_options() 会漏掉 FastAPI 的响应校验；本用例走完整
    TestClient 请求，锁定 2026-10-20 现网出现的 `dict_type` ResponseValidationError。
    """
    from app.core.database import get_session
    from app.main import app

    expected = MaintenanceConfigOptions(
        teacher_id=6,
        teacher_name="教研管理员",
        college_id=1,
        department_id=3,
        year=2026,
        term=0,
        themes=[
            MaintenanceConfigTheme(
                theme_code="S1", theme_name="基本建设", total=1, blocked=0
            )
        ],
        forms=[
            MaintenanceConfigOption(
                form_id=1,
                display_no="S1-1",
                form_name="发展史",
                theme_code="S1",
                theme_name="基本建设",
                status=STATUS_VOID,
                can_select=True,
                existing_archive_id=686,
                existing_archive_status="void",
                existing_item_status="cancelled",
            )
        ],
    )

    async def _fake_config_options(*args: Any, **kwargs: Any) -> MaintenanceConfigOptions:
        return expected

    monkeypatch.setattr(svc, "config_options", _fake_config_options)
    app.dependency_overrides[maintenance_ep._config_panel] = lambda: _principal()
    app.dependency_overrides[get_session] = lambda: object()
    try:
        response = client.get(
            "/api/v1/maintenance/assignments/config-options",
            params={"teacher_id": 6, "year": 2026, "term": 0},
        )
    finally:
        app.dependency_overrides.pop(maintenance_ep._config_panel, None)
        app.dependency_overrides.pop(get_session, None)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["data"]["teacher_id"] == 6
    assert payload["data"]["forms"][0]["form_id"] == 1
    assert payload["data"]["forms"][0]["status"] == STATUS_VOID


def test_config_option_schema_fields() -> None:
    fields = set(MaintenanceConfigOption.model_fields)
    assert fields == {
        "form_id",
        "display_no",
        "form_name",
        "theme_code",
        "theme_name",
        "status",
        "can_select",
        "blocked_reason",
        "existing_archive_id",
        "existing_archive_status",
        "existing_item_status",
        "deadline",
    }
    theme_fields = set(MaintenanceConfigTheme.model_fields)
    assert theme_fields == {"theme_code", "theme_name", "total", "blocked"}


def test_config_options_route_declared_before_assignment_detail() -> None:
    paths = [getattr(route, "path", "") for route in maintenance_ep.router.routes]
    options_index = paths.index("/maintenance/assignments/config-options")
    detail_index = paths.index("/maintenance/assignments/{assignment_id}")
    assert options_index < detail_index, (
        "config-options 必须声明在 /assignments/{assignment_id} 之前，"
        "否则会被路径参数当成 assignment_id"
    )
