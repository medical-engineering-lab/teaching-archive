"""Phase 53：维护档案配置范围修正 +「我维护的档案」—— 离线单测。

覆盖：学院端「维护档案配置」按 `DEPARTMENT_ADMIN` 角色过滤（全部 / 指定人都强制）、
教研室端只按本室范围、自服务接口 `user_id` 恒为本人（非本人 403）、
表格留空 = 仅附件、截止留空复用 `_deadline_default`、权限种子补齐。
需真实库验证（部署后）：角色过滤的实际 SQL、自服务维护项的提交与归档。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from app.core.auth import DataScope, Principal
from app.core.errors import BusinessError, ErrorCode
from app.core.bootstrap_data import ROLE_PERMISSIONS
from app.schemas.maintenance import MaintenanceConfigUpdate, SelfAssignmentCreate
from app.services import maintenance_chain_service as svc


# --------------------------------------------------------------------------
# 假会话 / Principal
# --------------------------------------------------------------------------


class _EmptyResult:
    def all(self) -> list[Any]:
        return []

    def first(self) -> None:
        return None

    # Phase 64：`get_or_create_archive_series` 用 `scalar_one_or_none()` 查逻辑档案；
    # 假会话一律返回「没查到」→ 走「新建」分支。
    def scalar_one_or_none(self) -> None:
        return None

    def scalars(self) -> _EmptyResult:
        return self

    def __iter__(self):
        return iter(())


class _Await:
    def __init__(self, value: Any) -> None:
        self.value = value

    def __await__(self):
        async def _coro() -> Any:
            return self.value

        return _coro().__await__()


class FakeSession:
    """只满足「不真正查库」的最小会话（返回空结果）。"""

    def __init__(self) -> None:
        self.deleted: list[Any] = []
        # Phase 64：记录 `session.add()` 的对象并补一个递增 id，供「已建逻辑档案」断言用
        self.added: list[Any] = []
        # Phase 163：撤销路径要按 `item.archive_id` 取档案；用例自行塞一个进来
        self.archive: Any = None

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:  # noqa: ARG002
        return self.archive

    async def scalar(self, *args: Any, **kwargs: Any) -> Any:
        return 0

    async def execute(self, *args: Any, **kwargs: Any) -> _EmptyResult:
        return _EmptyResult()

    def scalars(self, *args: Any, **kwargs: Any) -> _Await:
        return _Await(_EmptyResult())

    def add(self, obj: Any) -> None:
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = 9000 + len(self.added)

    async def flush(self) -> None:
        return None

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)


_COLLEGE = Principal(
    user_id=2,
    username="ca",
    real_name="院管理员",
    college_id=10,
    department_id=None,
    roles=("COLLEGE_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["COLLEGE_ADMIN"]),
    data_scope=DataScope.COLLEGE,
)
_DEPT = Principal(
    user_id=3,
    username="da",
    real_name="室管理员",
    college_id=10,
    department_id=20,
    roles=("DEPARTMENT_ADMIN",),
    permissions=frozenset(ROLE_PERMISSIONS["DEPARTMENT_ADMIN"]),
    data_scope=DataScope.DEPARTMENT,
)


class _FakeAssignment:
    def __init__(self, user_id: int, *, status: str = "active", year: int = 2025, term: int = 0) -> None:
        self.id = 101
        self.user_id = user_id
        self.status = status
        self.year = year
        self.term = term
        self.deadline = None
        self.remark = None
        self.copies = 1
        self.required = True
        self.form_id = None


# --------------------------------------------------------------------------
# 一、学院端「维护档案配置」按 DEPARTMENT_ADMIN 过滤（后端强制）
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_college_all_uses_department_admin_role(monkeypatch: pytest.MonkeyPatch) -> None:
    """学院端「全部」不能只按组织范围 —— 必须叠加快 `DEPARTMENT_ADMIN` 角色过滤。"""
    calls: list[tuple[str, int | None]] = []

    async def fake_ids(session: Any, role_code: str, *, college_id=None, department_id=None):  # noqa: ANN001, ARG001
        calls.append((role_code, college_id))
        return [11, 12]

    monkeypatch.setattr(svc, "_user_ids_by_role", fake_ids)
    result = await svc.list_assignments(FakeSession(), principal=_COLLEGE)
    assert calls == [("DEPARTMENT_ADMIN", 10)]  # 默认且强制
    assert result == {"items": [], "total": 0}


@pytest.mark.asyncio
async def test_college_specific_user_must_be_department_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """学院端指定普通教师 → 403（只能看本院教研室管理员的档案）。"""

    async def fake_ids(session: Any, role_code: str, *, college_id=None, department_id=None):  # noqa: ANN001, ARG001
        return [11, 12]

    monkeypatch.setattr(svc, "_user_ids_by_role", fake_ids)
    with pytest.raises(BusinessError) as exc:
        await svc.list_assignments(FakeSession(), principal=_COLLEGE, user_id=99)
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "教研室管理员" in str(exc.value)


@pytest.mark.asyncio
async def test_college_specific_department_admin_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """学院端指定本院教研室管理员 → 放行（走 user_id 精确过滤）。"""

    async def fake_ids(session: Any, role_code: str, *, college_id=None, department_id=None):  # noqa: ANN001, ARG001
        return [11, 12]

    monkeypatch.setattr(svc, "_user_ids_by_role", fake_ids)
    result = await svc.list_assignments(FakeSession(), principal=_COLLEGE, user_id=11)
    assert result["total"] == 0


@pytest.mark.asyncio
async def test_department_scope_has_no_role_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    """教研室端「全部」= 本室范围，不叠加角色过滤（本室教师即配置对象）。"""
    calls: list[str] = []

    async def fake_ids(session: Any, role_code: str, *, college_id=None, department_id=None):  # noqa: ANN001, ARG001
        calls.append(role_code)
        return []

    monkeypatch.setattr(svc, "_user_ids_by_role", fake_ids)
    await svc.list_assignments(FakeSession(), principal=_DEPT)
    assert calls == []


# --------------------------------------------------------------------------
# 二、「我维护的档案」：目标用户恒为本人
# --------------------------------------------------------------------------


def test_self_org_college() -> None:
    """学院管理员：本院 + 归到**学院节点本身**（Phase 54：不再返回 None 撞 NOT NULL）。"""
    assert svc._self_org(_COLLEGE) == (10, 10)


def test_self_org_department() -> None:
    """教研室管理员：本院 + 本室。"""
    assert svc._self_org(_DEPT) == (10, 20)


def test_assert_self_assignment_rejects_others() -> None:
    svc._assert_self_assignment(_DEPT, _FakeAssignment(3))  # 本人
    with pytest.raises(BusinessError) as exc:
        svc._assert_self_assignment(_DEPT, _FakeAssignment(999))
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "自己的维护档案" in str(exc.value)


def test_self_assignment_create_payload_has_no_user_field() -> None:
    """请求体不含任何 user 字段 —— 无法代他人创建。"""
    payload = SelfAssignmentCreate(year=2025, term=1, form_ids=[1, 2])
    assert not hasattr(payload, "user_id")
    assert not hasattr(payload, "user_ids")
    assert payload.form_ids == [1, 2]
    assert payload.deadline is None


@pytest.mark.asyncio
async def test_create_self_attachment_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """表格留空 → 只建一条「仅附件」维护档案，且归属本人组织。"""
    created: list[dict[str, Any]] = []
    items_created: list[Any] = []

    # Phase 101 §B：新档案编号统一 `M-`（走 archive_code_service 唯一入口）——
    # 本用例只关心建档链路，编号生成打桩（避免假会话缺表 / 主题配置）。
    async def fake_archive_no(session: Any, **kwargs: Any) -> str:  # noqa: ANN001, ARG001
        return "M-10-10-S1-202500-2"

    monkeypatch.setattr(
        "app.services.archive_code_service.generate_archive_no", fake_archive_no
    )

    async def fake_find(session: Any, **kwargs: Any) -> None:  # noqa: ANN001, ARG001
        # 2026-10-05：判重改为 assignment_find_self（含已撤销，用于复活）
        return None

    async def fake_assignment_create(session: Any, **kwargs: Any):  # noqa: ANN001, ARG001
        created.append(dict(kwargs, _kind="assignment"))
        return _FakeAssignment(_COLLEGE.user_id)

    async def fake_item_create(session: Any, **kwargs: Any):  # noqa: ANN001, ARG001
        created.append(dict(kwargs, _kind="item"))
        item = type("Item", (), {})()
        item.id = 555
        # Phase 64：维护档案年度记录以 `draft` 起（模拟 repo.item_create 的落库状态）
        item.status = kwargs.get("status", "draft")
        item.archive_id = None
        # Phase 165F：建档助手按 **item 自己的**组织/年份算 series_key ——
        # 真实表的这几列都是 NOT NULL，桩必须照实带上。
        item.user_id = kwargs.get("user_id")
        item.college_id = kwargs.get("college_id")
        item.department_id = kwargs.get("department_id")
        item.year = kwargs.get("year")
        items_created.append(item)
        return item

    async def fake_scope(session: Any, **kwargs: Any) -> None:  # noqa: ANN001, ARG001
        # Phase 165D：判重走统一入口 —— 本用例只关心建档链路，恒放行
        return None

    async def fake_audit(*args: Any, **kwargs: Any) -> None:  # noqa: ARG001
        return None

    async def fake_deadline(session: Any, year: int, term: int) -> dt.date:  # noqa: ANN001, ARG001
        return dt.date(2026, 1, 20)

    monkeypatch.setattr(svc.repo, "assignment_find_self", fake_find)
    monkeypatch.setattr(svc.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(svc.repo, "item_create", fake_item_create)
    monkeypatch.setattr(svc, "find_blocking_maintenance_scope", fake_scope)
    monkeypatch.setattr(svc, "_config_audit", fake_audit)
    monkeypatch.setattr(svc, "_deadline_default", fake_deadline)

    session = FakeSession()
    result = await svc.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_COLLEGE,
        payload=SelfAssignmentCreate(year=2025, term=1),
        meta={},
    )
    assert result["created"] == 1
    items = [c for c in created if c["_kind"] == "item"]
    assert items[0]["form_id"] is None  # 仅附件
    assert items[0]["user_id"] == 2  # 本人
    assert items[0]["college_id"] == 10
    # Phase 54：学院管理员不属于任何教研室 → 归到学院节点本身（不能为 None，撞 NOT NULL）
    assert items[0]["department_id"] == 10
    assert items[0]["deadline"] == dt.date(2026, 1, 20)  # 留空 → 学年兜底
    assert items[0]["status"] == "draft"  # Phase 64：年度记录以 draft 起

    # Phase 64：年度记录创建时即挂到**逻辑档案**（series_key 复用同一条 archive）
    from app.models.archive import Archive

    archives = [o for o in session.added if isinstance(o, Archive)]
    assert len(archives) == 1
    assert archives[0].series_key  # 稳定分组键（同负责人+同栏目+同表 → 同一条）
    assert archives[0].lifecycle_status == "active"
    assert archives[0].maintenance_item_id is None  # 不再一 item 一 archive
    # Phase 101 §B：新编号统一 `M-`（不再是 `MAINT-{id}`）
    assert archives[0].archive_no.startswith("M-")
    assert items_created[0].archive_id == archives[0].id  # 年度记录回填 archive_id


@pytest.mark.asyncio
async def test_update_self_assignment_rejects_others(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_get(session: Any, assignment_id: int):  # noqa: ANN001, ARG001
        return _FakeAssignment(999)  # 他人

    monkeypatch.setattr(svc.repo, "assignment_get", fake_get)
    with pytest.raises(BusinessError) as exc:
        await svc.update_self_assignment(
            FakeSession(),  # type: ignore[arg-type]
            principal=_COLLEGE,
            assignment_id=101,
            payload=MaintenanceConfigUpdate(remark="x"),
            meta={},
        )
    assert "自己的维护档案" in str(exc.value)


@pytest.mark.asyncio
async def test_cancel_self_assignment_routes_to_unified_revoke(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 163：本人「撤销」= 整档全删（不再只把状态改成 cancelled）。

    本文件关心的是「恒按本人收窄」，所以这里只钉：走到撤销核心、source=self。
    全删的级联细节在 `test_phase163_revoke_full_delete.py`。
    """
    assignment = _FakeAssignment(_DEPT.user_id)
    item = type("Item", (), {})()
    item.status = "pending"
    item.archive_id = 700
    calls: list[dict[str, Any]] = []

    async def fake_get(session: Any, assignment_id: int):  # noqa: ANN001, ARG001
        return assignment

    async def fake_item(session: Any, assignment_id: int):  # noqa: ANN001, ARG001
        return item

    async def fake_revoke(session: Any, **kw: Any) -> dict[str, Any]:  # noqa: ARG001
        calls.append(kw)
        return {"archive_id": 700, "revoked": True, "already_revoked": False}

    async def fake_others(*args: Any, **kwargs: Any) -> int:  # noqa: ARG001
        return 0

    def fake_emit(*args: Any, **kwargs: Any) -> None:  # noqa: ARG001
        """`_emit_task_center` 是**同步**函数（真实实现直接 queue 到 session.info）。"""
        return None

    monkeypatch.setattr(svc.repo, "assignment_get", fake_get)
    monkeypatch.setattr(svc, "_assignment_item", fake_item)
    monkeypatch.setattr(svc, "revoke_archive", fake_revoke)
    monkeypatch.setattr(svc, "_others_material_count", fake_others)
    monkeypatch.setattr(svc, "_emit_task_center", fake_emit)
    session = FakeSession()
    session.archive = type(
        "Archive",
        (),
        {"id": 700, "archive_type": "MAINTENANCE", "deleted_at": None, "project_id": None},
    )()

    result = await svc.cancel_self_assignment(
        session,  # type: ignore[arg-type]
        principal=_DEPT,
        assignment_id=101,
        reason="不再维护",
        meta={},
    )
    assert result["revoked"] is True
    assert len(calls) == 1
    assert calls[0]["reason"] == "不再维护"


# --------------------------------------------------------------------------
# 三、权限种子与端点注册
# --------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["COLLEGE_ADMIN", "DEPARTMENT_ADMIN", "TEACHER"])
def test_self_permissions_seeded(role: str) -> None:
    """学院 / 教研室 / 教师都具备 maintenance:self:*（教研室是本轮补齐）。"""
    codes = set(ROLE_PERMISSIONS[role])
    assert {"maintenance:self:view", "maintenance:self:edit", "maintenance:self:submit"} <= codes


@pytest.mark.asyncio
async def test_delete_self_assignment_record_rejects_non_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """进行中的记录不能直接删（要先撤销）。"""
    assignment = _FakeAssignment(_DEPT.user_id)
    item = type("Item", (), {})()
    item.status = "pending"
    item.archive_id = None

    async def fake_get(session: Any, assignment_id: int):  # noqa: ANN001, ARG001
        return assignment

    async def fake_item(session: Any, assignment_id: int):  # noqa: ANN001, ARG001
        return item

    monkeypatch.setattr(svc.repo, "assignment_get", fake_get)
    monkeypatch.setattr(svc, "_assignment_item", fake_item)
    with pytest.raises(BusinessError) as exc:
        await svc.delete_self_assignment_record(
            FakeSession(),  # type: ignore[arg-type]
            principal=_DEPT,
            assignment_id=101,
            meta={},
        )
    assert "已撤销" in str(exc.value)


@pytest.mark.asyncio
async def test_delete_self_assignment_record_deletes_cancelled_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已撤销 / 已归档的记录：删除配置行；材料有档案则只解链（Phase 98 §5.2）。"""
    assignment = _FakeAssignment(_DEPT.user_id)
    assignment.status = "cancelled"
    item = type("Item", (), {})()
    item.status = "cancelled"
    item.archive_id = 777

    async def fake_get(session: Any, assignment_id: int):  # noqa: ANN001, ARG001
        return assignment

    async def fake_item(session: Any, assignment_id: int):  # noqa: ANN001, ARG001
        return item

    async def fake_audit(*args: Any, **kwargs: Any) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr(svc.repo, "assignment_get", fake_get)
    monkeypatch.setattr(svc, "_assignment_item", fake_item)
    monkeypatch.setattr(svc, "_config_audit", fake_audit)
    session = FakeSession()
    result = await svc.delete_self_assignment_record(
        session,  # type: ignore[arg-type]
        principal=_DEPT,
        assignment_id=101,
        meta={},
    )
    assert result == {"assignment_id": 101, "deleted": True, "archive_kept": 777}
    # Phase 98 §5.2：材料已有档案 → 不删材料，只解链（材料 / 版本 / 附件 / PDF 保留）
    assert item not in session.deleted
    assert item.assignment_id is None
    assert session.deleted == [assignment]


def test_self_endpoints_registered() -> None:
    from app.api.v1.endpoints.maintenance import router

    paths = {(frozenset(r.methods), r.path) for r in router.routes}
    full = "/maintenance/self/assignments"
    for method, path in (
        ("GET", full),
        ("POST", full),
        ("GET", f"{full}/{{assignment_id}}"),
        ("PUT", f"{full}/{{assignment_id}}"),
        ("POST", f"{full}/{{assignment_id}}/cancel"),
        ("DELETE", f"{full}/{{assignment_id}}"),
    ):
        assert (frozenset({method}), path) in paths, path


def test_list_assignments_endpoint_has_role_code() -> None:
    """列表端点接受 `role_code`（学院端「全部」按角色过滤用）。"""
    import inspect

    from app.api.v1.endpoints.maintenance import list_assignments

    assert "role_code" in inspect.signature(list_assignments).parameters
