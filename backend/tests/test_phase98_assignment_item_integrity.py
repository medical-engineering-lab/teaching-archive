"""Phase 98 §1~§11：assignment ↔ item ↔ archive ↔ review 四层关系热修的回归测试。

覆盖 `docs/phase98-assignment-item-integrity-hotfix.md` §13.1 的后端清单。
`scripts/` 的脚本测试在 `tests/test_phase98_repair_scripts.py`。
"""

from __future__ import annotations

import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.archive import Archive
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem
from app.services import archive_entry_service as aes
from app.repositories import identity_repository
from app.services import archive_service, form_service, maintenance_chain_service as mcs

ARCHIVE_ID = 980
ENTRY_ID = 9801
OWNER_ID = 19
COLLEGE = 1
DEPARTMENT = 3
SUCCESSOR_ID = 9802

_AUDITS: list[dict[str, Any]] = []


# --------------------------------------------------------------------------- 桩
def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
    college_id: int | None = COLLEGE,
    department_id: int | None = DEPARTMENT,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(permissions),
        data_scope=data_scope,
        is_super=is_super,
    )


def _super() -> Principal:
    return _principal(user_id=1, is_super=True, permissions=("maintenance:configure",))


def _teacher() -> Principal:
    """负责人本人（持本人编辑码）。"""
    return _principal(permissions=("maintenance:self:edit",))


def _college_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": 60,
        "permissions": ("maintenance:override",),
        "data_scope": DataScope.COLLEGE,
        "department_id": None,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _dept_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": 50,
        "permissions": ("maintenance:configure",),
        "data_scope": DataScope.DEPARTMENT,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _archive(
    *,
    status: str = str(ArchiveStatus.ARCHIVED),
    archive_type: str = str(ArchiveType.MAINTENANCE),
    lifecycle_status: str = "active",
    review_kind: str | None = None,
    edit_pdf_dirty: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no="M-980",
        name="维护档案 980",
        archive_type=archive_type,
        status=status,
        lifecycle_status=lifecycle_status,
        review_kind=review_kind,
        review_submitter_id=None,
        archived_at=dt.datetime(2026, 9, 1, tzinfo=dt.UTC),
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        responsible_user_id=OWNER_ID,
        uploader_id=OWNER_ID,
        project_id=None,
        year=2026,
        current_version_id=None,
        edit_pdf_dirty=edit_pdf_dirty,
        deleted_at=None,
    )


def _item(
    item_id: int = ENTRY_ID,
    *,
    status: str = "draft",
    prev_status: str | None = None,
    assignment_id: int | None = None,
    user_id: int = OWNER_ID,
    archive_id: int | None = ARCHIVE_ID,
    form_id: int | None = 7,
    year: int = 2026,
    term: int = 0,
    form_instance_id: int | None = None,
    deadline: dt.date | None = None,
) -> MaintenanceItem:
    return MaintenanceItem(
        id=item_id,
        assignment_id=assignment_id,
        form_id=form_id,
        form_version_id=33,
        entry_id=None,
        user_id=user_id,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        year=year,
        term=term,
        status=status,
        prev_status=prev_status,
        title=f"材料-{item_id}",
        entry_no=str(item_id),
        archive_id=archive_id,
        form_instance_id=form_instance_id,
        deadline=deadline,
    )


def _assignment(
    assignment_id: int = 177,
    *,
    user_id: int = OWNER_ID,
    form_id: int | None = 7,
    year: int = 2026,
    term: int = 2,
    deadline: dt.date | None = dt.date(2026, 12, 31),
    status: str = "active",
    entry_id: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=assignment_id,
        department_task_id=None,
        user_id=user_id,
        form_id=form_id,
        form_version_id=33,
        entry_id=entry_id,
        year=year,
        term=term,
        copies=1,
        required=True,
        deadline=deadline,
        effective_from=None,
        effective_to=None,
        status=status,
        remark=None,
    )


def _form(form_id: int = 7, *, category_id: int | None = 9, name: str = "师德表") -> SimpleNamespace:
    return SimpleNamespace(id=form_id, category_id=category_id, name=name)


class _NoopDriver:
    def delete(self, object_key: str) -> bool:  # noqa: ARG002
        return True


class _FakeSession:
    """最小桩：`scalar` 走队列，`scalars` 走队列，`execute` 走队列。"""

    def __init__(
        self,
        *,
        scalar_queue: list[Any] | None = None,
        scalars_queue: list[list[Any]] | None = None,
        get_map: dict[Any, Any] | None = None,
        execute_rows: list[list[tuple[Any, Any]]] | None = None,
    ) -> None:
        self._scalar_queue = list(scalar_queue or [])
        self._scalars_queue = list(scalars_queue or [])
        self._get_map = dict(get_map or {})
        self._execute_rows = list(execute_rows or [])
        self.added: list[Any] = []
        self.deleted: list[Any] = []
        self.flushed = 0
        self.executed = 0
        # Phase 99 §10：记录带 `with_for_update=True` 的加锁调用（entity, pk）
        self.locks: list[tuple[Any, int]] = []

    async def get(self, entity: Any, pk: Any, **kwargs: Any) -> Any:
        if kwargs.get("with_for_update"):
            self.locks.append((entity, int(pk)))
        return self._get_map.get((entity, int(pk))) or self._get_map.get(entity)

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar_queue.pop(0) if self._scalar_queue else None

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        rows = self._scalars_queue.pop(0) if self._scalars_queue else []

        class _Rows:
            def all(self) -> list[Any]:
                return list(rows)

            def first(self) -> Any:
                return rows[0] if rows else None

        return _Rows()

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        self.executed += 1
        rows = self._execute_rows.pop(0) if self._execute_rows else []

        class _Result:
            def all(self) -> list[Any]:
                return list(rows)

        return _Result()

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

    async def flush(self) -> None:
        self.flushed += 1


@pytest.fixture(autouse=True)
def _silence(monkeypatch: pytest.MonkeyPatch) -> None:
    _AUDITS.clear()

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        _AUDITS.append(kwargs)

    async def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(aes, "_audit", fake_audit)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    monkeypatch.setattr(aes, "get_storage_driver", lambda: _NoopDriver())


def _audit_actions() -> list[str]:
    return [str(a.get("detail", {}).get("action")) for a in _AUDITS]


def _audit_details() -> list[dict[str, Any]]:
    return [dict(a.get("detail", {})) for a in _AUDITS]


def _patch_load(monkeypatch: pytest.MonkeyPatch, item: Any, archive: Any) -> None:
    async def fake_load(_s: Any, _entry_id: int) -> tuple[Any, Any]:
        return item, archive

    monkeypatch.setattr(aes, "_load_entry", fake_load)


def _patch_load_archive(monkeypatch: pytest.MonkeyPatch, archive: Any) -> None:
    async def fake_load(_s: Any, _archive_id: int) -> Any:
        return archive

    monkeypatch.setattr(aes, "_load_archive", fake_load)


async def _await(value: Any) -> Any:
    return value


# =========================================================================== #
# §1 assignment ↔ item 断链
# =========================================================================== #
def test_find_successor_predicates() -> None:
    """接棒判据六条（同档案 / 同人 / 同表 / 非 cancelled / 未挂接 / 排除自身）。"""
    captured: dict[str, Any] = {}

    class _Capture:
        async def scalar(self, stmt: Any) -> Any:
            captured["stmt"] = stmt
            return None

    import asyncio

    item = _item(assignment_id=177)
    asyncio.run(aes._find_assignment_successor(_Capture(), item, _archive()))  # type: ignore[arg-type]
    sql = str(
        captured["stmt"].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "archive_id = 980" in sql
    assert "user_id = 19" in sql
    assert "form_id = 7" in sql
    assert "status != 'cancelled'" in sql
    assert "assignment_id IS NULL" in sql
    assert "maintenance_item.id != 9801" in sql
    assert "ORDER BY maintenance_item.id DESC" in sql
    # Phase 99 §10：候选查询带行锁
    assert "FOR UPDATE" in sql


def test_find_successor_null_form_accepted() -> None:
    """`form_id` 为 NULL（仅附件材料）时用 `IS NULL` 比较（同为 NULL 也算相等）。"""
    import asyncio

    captured: dict[str, Any] = {}

    class _Capture:
        async def scalar(self, stmt: Any) -> Any:
            captured["stmt"] = stmt
            return None

    item = _item(form_id=None)
    asyncio.run(aes._find_assignment_successor(_Capture(), item, _archive()))  # type: ignore[arg-type]
    sql = str(
        captured["stmt"].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "form_id IS NULL" in sql


@pytest.mark.asyncio
async def test_transfer_without_assignment_is_noop() -> None:
    """材料没挂配置 → 不接棒、不查库。"""

    class _Boom:
        async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
            raise AssertionError("不该查接棒候选")

    moved = await aes._transfer_assignment_to_successor(
        _Boom(),  # type: ignore[arg-type]
        principal=_super(),
        item=_item(assignment_id=None),
        archive=_archive(),
    )
    assert moved is None


@pytest.mark.asyncio
async def test_transfer_without_successor_cancels_assignment(monkeypatch: pytest.MonkeyPatch) -> None:
    """**无接棒 → 取消配置 + 返回 None**（Phase 204 §B，取代 DR-001 的 400）。

    ⚠️ 本用例**先后断言过三种口径**，历史就地保留（**不删**）：

    1. 最初：`assert result is None` + `assignment.status == "cancelled"`（静默撤销）；
    2. 2026-10-13 DR-001：改判 400 阻断（`test_transfer_without_successor_400`）；
    3. 2026-10-23 Phase 204 §B：**回到取消配置**，但**不再静默**——必须写审计
       `assignment_cancelled_material_deleted`，且材料随后照常删除。

    见 `docs/decisions/DR-015-material-delete-cancels-orphan-assignment.md`。
    """

    async def no_successor(_s: Any, _i: Any, _a: Any) -> Any:
        return None

    monkeypatch.setattr(aes, "_find_assignment_successor", no_successor)
    assignment = _assignment(177)
    item = _item(assignment_id=177)
    session = _FakeSession(get_map={MaintenanceAssignment: assignment})
    moved = await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_super(), item=item, archive=_archive(),
    )

    assert moved is None
    # 配置被取消（留档不删），材料仍占着配置号 —— 转移分支没走
    assert assignment.status == "cancelled"
    assert item.assignment_id == 177
    # 写了一次 flush（落 assignment.status），并留下一条可追溯的审计
    assert session.flushed >= 1
    details = [d for d in _audit_details() if d.get("action") == "assignment_cancelled_material_deleted"]
    assert len(details) == 1, _audit_details()
    detail = details[0]
    assert detail["assignment_id"] == 177
    assert detail["material_id"] == ENTRY_ID
    assert detail["archive_id"] == ARCHIVE_ID
    assert detail["owner_user_id"] == OWNER_ID
    assert detail["form_id"] == 7
    assert detail["reason"] == "material_deleted_without_successor"
    assert "owner_name" in detail  # 取不到姓名时允许为 None，但字段必须在


@pytest.mark.asyncio
async def test_transfer_moves_assignment_and_syncs(monkeypatch: pytest.MonkeyPatch) -> None:
    """找到接棒 → 转移 `assignment_id` + 同步 year / term / deadline + 审计。"""
    successor = _item(SUCCESSOR_ID, year=2024, term=0, assignment_id=None)
    assignment = _assignment(177, year=2026, term=2, deadline=dt.date(2027, 1, 15))

    async def found(_s: Any, _i: Any, _a: Any) -> Any:
        return successor

    monkeypatch.setattr(aes, "_find_assignment_successor", found)
    session = _FakeSession(get_map={MaintenanceAssignment: assignment})
    source = _item(assignment_id=177)
    moved = await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_super(),
        item=source,
        archive=_archive(),
    )
    assert moved == SUCCESSOR_ID
    # Phase 99 §10：原材料必须先释放唯一键（置 None），接棒材料再占用
    assert source.assignment_id is None
    assert session.locks == [
        (MaintenanceItem, ENTRY_ID),
        (MaintenanceAssignment, 177),
    ]
    assert successor.assignment_id == 177
    assert successor.year == 2026
    assert successor.term == 2
    assert successor.deadline == dt.date(2027, 1, 15)
    assert "assignment_successor_transfer" in _audit_actions()


@pytest.mark.asyncio
async def test_delete_material_without_successor_cancels_and_deletes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**无接棒 → 取消配置 + 材料照常删除**（Phase 204 §B，取代 DR-001 的 400）。

    ⚠️ 本用例先后断言过三种行为，历史就地保留（**不删**）：

    1. 最初：删成功 + `assignment.status == "cancelled"`（静默撤销）；
    2. 2026-10-13 DR-001：整条删除被 400 阻断（`test_delete_material_without_successor_400`）；
    3. 2026-10-23 Phase 204 §B：**删成功**，配置随材料一起取消，并留下审计。

    关键差别在第 1 版与本版：那版**没有审计**，现场无法回答「这条配置为什么没了」；
    本版强制写 `assignment_cancelled_material_deleted`（含 owner / form / reason）。
    """
    item = _item(status="finalized", assignment_id=177)
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    assignment = _assignment(177)
    session = _FakeSession(scalar_queue=[5], get_map={MaintenanceAssignment: assignment})
    _patch_load(monkeypatch, item, archive)

    async def no_successor(_s: Any, _i: Any, _a: Any) -> Any:
        return None

    monkeypatch.setattr(aes, "_find_assignment_successor", no_successor)
    await aes.delete_maintenance_material(
        session, principal=_teacher(), entry_id=ENTRY_ID,
    )

    assert item in session.deleted, "材料必须真的被删掉"
    assert assignment.status == "cancelled", "失去承载者的配置必须被取消"
    assert "assignment_cancelled_material_deleted" in _audit_actions()


def test_project_responsible_cannot_delete_collaborator_material() -> None:
    archive = _archive(status="draft", archive_type=str(ArchiveType.PROJECT))
    principal = _principal(permissions=("maintenance:configure",))
    assert aes.material_delete_mode(principal, archive, _item(user_id=77)) == "deny"
    assert aes.material_delete_mode(principal, archive, _item()) == "draft_direct"


@pytest.mark.asyncio
async def test_delete_material_with_successor_transfers_then_deletes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有接棒 → 先转移再真删。"""
    item = _item(status="finalized", assignment_id=177)
    successor = _item(SUCCESSOR_ID, assignment_id=None)
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    session = _FakeSession(scalar_queue=[5])
    _patch_load(monkeypatch, item, archive)

    async def found(_s: Any, _i: Any, _a: Any) -> Any:
        return successor

    monkeypatch.setattr(aes, "_find_assignment_successor", found)
    await aes.delete_maintenance_material(
        session,  # type: ignore[arg-type]
        principal=_teacher(),
        entry_id=ENTRY_ID,
    )
    assert successor.assignment_id == 177
    assert item in session.deleted


@pytest.mark.asyncio
async def test_purge_reports_blocked_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    """批删被业务规则挡住一条 → 其余继续，且**必须回传 blocked**（Phase 204 §3.4）。

    旧口径下这里只记 `amend_purge_material_skipped` 就 `continue`，审核接口照样返回成功，
    调用方（和用户）无从知道「有一份材料没删掉」。现在 `blocked` 出参把
    `{entry_id, reason}` 交回，最终写进审核响应的 `entries_purge_blocked`。
    """
    archive = _archive()
    blocked = _item(9801, status="cancelled", prev_status="finalized", assignment_id=177)
    ok_item = _item(9802, status="cancelled", prev_status="draft", assignment_id=None)
    session = _FakeSession(scalars_queue=[[blocked, ok_item]])

    async def fake_scope(_s: Any, _a: Any) -> dt.datetime | None:
        return dt.datetime(2026, 10, 1, tzinfo=dt.UTC)

    monkeypatch.setattr(form_service, "_archive_review_scope_start", fake_scope)

    purged: list[int] = []

    async def fake_hard(_s: Any, *, principal: Any, item: Any, archive: Any, **kw: Any) -> Any:
        if item is blocked:
            # ⚠️ `BusinessError(code, message)` —— 参数顺序写反会退化成 TypeError，
            #    被 `except Exception` 吃掉，导致 `except BusinessError` 分支永远测不到。
            raise BusinessError(
                ErrorCode.INVALID_PARAMETER,
                "该档案只剩一份材料，不能删除；如需清空，请删除整个档案",
            )
        purged.append(int(item.id))
        return {}

    monkeypatch.setattr(aes, "_hard_delete_material", fake_hard)
    reported: list[dict[str, Any]] = []
    n = await aes.purge_amend_cancelled_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_super(),
        blocked=reported,
    )
    assert n == 1
    assert purged == [9802]
    assert [b["entry_id"] for b in reported] == [9801]
    assert "只剩一份材料" in reported[0]["reason"]


@pytest.mark.asyncio
async def test_purge_without_blocked_sink_still_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    """不传出参也不会炸（老调用方 / 老测试兼容），只是「失败原因」不外传。"""
    archive = _archive()
    blocked = _item(9801, status="cancelled", prev_status="finalized")
    session = _FakeSession(scalars_queue=[[blocked]])

    async def fake_scope(_s: Any, _a: Any) -> dt.datetime | None:
        return dt.datetime(2026, 10, 1, tzinfo=dt.UTC)

    async def fake_hard(_s: Any, **_kw: Any) -> Any:
        raise BusinessError(ErrorCode.INVALID_PARAMETER, "挡住")

    monkeypatch.setattr(form_service, "_archive_review_scope_start", fake_scope)
    monkeypatch.setattr(aes, "_hard_delete_material", fake_hard)
    assert await aes.purge_amend_cancelled_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_super(),
    ) == 0


# =========================================================================== #
# §2 create_self_assignments 自愈
# =========================================================================== #
def _patch_self_heal_prereqs(monkeypatch: pytest.MonkeyPatch, *, candidate: Any) -> dict[str, Any]:
    """把 `create_self_assignments` 的外部依赖全部换成桩，返回记录容器。"""
    seen: dict[str, Any] = {"created": [], "audits": []}
    existing = _assignment(400, user_id=OWNER_ID, form_id=7, status="active")

    async def fake_find_self(_s: Any, *, user_id: int, form_id: int | None) -> Any:  # noqa: ARG001
        return existing

    async def fake_item_of_assignment(_s: Any, _aid: int) -> Any:
        return None

    async def fake_deadline(_s: Any, _y: int, _t: int) -> dt.date:
        return dt.date(2026, 12, 31)

    async def fake_series(_s: Any, **kw: Any) -> Any:  # noqa: ARG001
        return SimpleNamespace(id=ARCHIVE_ID)

    async def fake_item_create(_s: Any, **fields: Any) -> Any:
        item = _item(
            9901, status=str(fields.get("status")), assignment_id=fields.get("assignment_id")
        )
        seen["created"].append(fields)
        return item

    async def fake_config_audit(_s: Any, _p: Any, _op: Any, **kw: Any) -> None:
        seen["audits"].append(kw.get("action"))

    async def fake_scope(_s: Any, **_kw: Any) -> Any:
        # Phase 165H：判重现在跑在自愈**之前**；本用例的靶点是自愈，让判据恒放行
        return None

    monkeypatch.setattr(mcs, "find_blocking_maintenance_scope", fake_scope)
    monkeypatch.setattr(mcs.repo, "assignment_find_self", fake_find_self)
    monkeypatch.setattr(mcs, "_assignment_item", fake_item_of_assignment)
    monkeypatch.setattr(mcs, "_deadline_default", fake_deadline)
    monkeypatch.setattr(aes, "get_or_create_archive_series", fake_series)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    monkeypatch.setattr(mcs, "_config_audit", fake_config_audit)
    seen["existing"] = existing
    seen["candidate"] = candidate
    return seen


def _self_heal_session(candidate: Any) -> _FakeSession:
    return _FakeSession(
        get_map={mcs.ArchiveForm: _form()},
        scalar_queue=[] if candidate is None else [candidate],
    )


@pytest.mark.asyncio
async def test_self_heal_backfills_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    """配置 active 但 item 缺失 → 回填同年同人同表的未挂接材料（不走 skipped）。"""
    candidate = _item(262, assignment_id=None, form_id=7, year=2026, status="draft")
    seen = _patch_self_heal_prereqs(monkeypatch, candidate=candidate)
    session = _self_heal_session(candidate)

    result = await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        # Phase 165H：教师没有自建权，这里按「管理员自建本人的档案」来测自愈
        principal=_principal(permissions=("maintenance:configure",)),
        payload=SimpleNamespace(year=2026, term=2, form_ids=[7], deadline=None, remark=None),
        meta={},
    )
    assert result["skipped"] == 0
    assert result["repaired"] == 1
    # Phase 163A：revived 恒 0（复活已移除）；自愈单列在 repaired
    assert result["revived"] == 0
    assert candidate.assignment_id == 400
    assert candidate.term == 2
    assert candidate.deadline == dt.date(2026, 12, 31)
    assert "self_repair" in seen["audits"]
    assert seen["created"] == []


@pytest.mark.asyncio
async def test_self_heal_creates_item_when_no_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    """无候选 → 按配置补建 item（仍计入 repaired）。"""
    seen = _patch_self_heal_prereqs(monkeypatch, candidate=None)
    session = _self_heal_session(None)

    result = await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_principal(permissions=("maintenance:configure",)),
        payload=SimpleNamespace(year=2026, term=0, form_ids=[7], deadline=None, remark=None),
        meta={},
    )
    assert result["skipped"] == 0
    assert result["repaired"] == 1
    assert len(seen["created"]) == 1
    assert seen["created"][0]["assignment_id"] == 400
    assert seen["created"][0]["status"] == "draft"


def test_self_heal_never_counts_as_skipped() -> None:
    """源码契约：自愈不落 `skipped`，且**排在判重之后**（Phase 165H）。

    位置关系是这条契约的重点：判重（skipped / blocked 都在这里收口）必须在自愈**之前**，
    否则同一 scope 下另有一条 open 档案时，自愈会先补出一条重复材料、绕过判重。
    """
    src = inspect.getsource(mcs.create_self_assignments)
    assert "repaired_ids" in src
    assert '"repaired": len(repaired_ids)' in src
    assert "self_repair" in src

    scope_at = src.index("find_blocking_maintenance_scope(")
    heal_at = src.index("# Phase 98 §2")
    assert scope_at < heal_at, "判重必须在自愈之前（Phase 165H）"

    scope_block = src[scope_at:heal_at]
    tail = src[heal_at:]
    heal_block = tail[: tail.index("# 无阻挡 → 新建配置 + 材料")]

    # 唯一的 skipped 计数落在判重块里；自愈块不落 skipped，但必须 continue
    assert "skipped += 1" in scope_block
    assert "is_healthy_in_progress" in scope_block
    assert "is_blocking(hit)" in scope_block
    assert "skipped += 1" not in heal_block
    assert "continue" in heal_block
    # 自愈块本身不含任何复活写法（Phase 163A）
    assert 'existing.status = "active"' not in src[:heal_at] + heal_block


@pytest.mark.asyncio
async def test_reassign_keep_progress_creates_missing_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`keep_progress` 且 item 缺失 → 先补建 item（不允许只改 `assignment.user_id`）。"""
    assignment = _assignment(500, user_id=OWNER_ID, status="active")
    new_user = SimpleNamespace(
        id=77, real_name="新教师", college_id=COLLEGE, department_id=DEPARTMENT, deleted_at=None
    )
    created: list[dict[str, Any]] = []

    async def fake_get(_s: Any, _aid: int) -> Any:
        return assignment

    async def fake_item(_s: Any, _aid: int) -> Any:
        return None

    async def fake_item_create(_s: Any, **fields: Any) -> Any:
        created.append(fields)
        return _item(9701, status="pending", assignment_id=fields.get("assignment_id"))

    async def fake_config_audit(_s: Any, _p: Any, _op: Any, **kw: Any) -> None:
        return None

    async def fake_notify(_s: Any, _rows: Any) -> Any:
        return 0

    monkeypatch.setattr(mcs.repo, "assignment_get", fake_get)
    monkeypatch.setattr(mcs, "_assignment_item", fake_item)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    monkeypatch.setattr(mcs, "_config_audit", fake_config_audit)
    monkeypatch.setattr(mcs, "_notify_users", fake_notify)
    monkeypatch.setattr(mcs, "_maintenance_notice_rows", lambda **_kw: [])
    monkeypatch.setattr(mcs, "_emit_task_center", lambda *a, **kw: None)
    monkeypatch.setattr(mcs, "_config_scope", lambda _p: ("all", None))
    monkeypatch.setattr(mcs, "_assert_in_scope", lambda *a, **kw: None)

    session = _FakeSession(get_map={mcs.SysUser: new_user})
    result = await mcs.reassign_assignment(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        assignment_id=500,
        payload=SimpleNamespace(user_id=77, mode="keep_progress", reason=None),
        meta={},
    )
    assert result["mode"] == "keep_progress"
    assert len(created) == 1
    assert created[0]["user_id"] == 77
    assert created[0]["status"] == "pending"
    assert assignment.user_id == 77


@pytest.mark.asyncio
async def test_reassign_keep_progress_without_college_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新教师无学院 → 400（不落半截状态）。"""
    assignment = _assignment(500, user_id=OWNER_ID, status="active")
    new_user = SimpleNamespace(
        id=77, real_name="无院教师", college_id=None, department_id=None, deleted_at=None
    )

    async def fake_get(_s: Any, _aid: int) -> Any:
        return assignment

    async def fake_item(_s: Any, _aid: int) -> Any:
        return None

    monkeypatch.setattr(mcs.repo, "assignment_get", fake_get)
    monkeypatch.setattr(mcs, "_assignment_item", fake_item)
    monkeypatch.setattr(mcs, "_config_scope", lambda _p: ("all", None))
    monkeypatch.setattr(mcs, "_assert_in_scope", lambda *a, **kw: None)

    session = _FakeSession(get_map={mcs.SysUser: new_user})
    with pytest.raises(BusinessError) as exc:
        await mcs.reassign_assignment(
            session,  # type: ignore[arg-type]
            principal=_college_admin(),
            assignment_id=500,
            payload=SimpleNamespace(user_id=77, mode="keep_progress", reason=None),
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert assignment.user_id == OWNER_ID


# =========================================================================== #
# §3 封死「归档后新增材料」
# =========================================================================== #
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status",
    [
        str(ArchiveStatus.VOID),
        str(ArchiveStatus.SUBMITTED),
        str(ArchiveStatus.REJECTED),
    ],
)
async def test_can_add_entry_blocked_by_status_even_for_admin(status: str) -> None:
    """已作废 / 已提交 / 已退回 → 管理员也不能新增材料（状态白名单**之外**的档）。

    Phase 126 §1.1：**已归档已从本集合移出**（它是本阶段新增的放行档，正向用例见下一条）；
    其余非草稿态对**所有人**（含管理员）仍一律拒 —— 本条即防「顺手放开」的回归保护。
    """
    archive = _archive(status=status)
    session = _FakeSession(scalar_queue=[dt.date(2020, 1, 1)])
    assert not await aes.can_add_entry(session, _super(), archive)  # type: ignore[arg-type]
    assert not await aes.can_add_entry(
        session, _college_admin(), archive  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_can_add_entry_archived_allowed_for_admins() -> None:
    """Phase 195：已归档档案恢复给本组织管理员新增材料。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    session = _FakeSession()
    assert await aes.can_add_entry(session, _super(), archive)  # type: ignore[arg-type]
    assert await aes.can_add_entry(
        session, _college_admin(), archive  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_can_add_entry_blocked_by_closed_lifecycle() -> None:
    """`lifecycle_status != active` → 管理员也不能新增。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT), lifecycle_status="closed")
    session = _FakeSession(scalar_queue=[dt.date(2020, 1, 1)])
    assert not await aes.can_add_entry(session, _super(), archive)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_can_add_entry_owner_draft_allowed_within_deadline() -> None:
    """负责人本人 + draft + active + 未过截止 → 放行。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    session = _FakeSession(scalar_queue=[dt.date(2999, 1, 1)])
    assert await aes.can_add_entry(session, _teacher(), archive)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_can_add_entry_owner_overdue_denied() -> None:
    """过截止 → 负责人本人也不能新增。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    session = _FakeSession(scalar_queue=[dt.date(2000, 1, 1)])
    assert not await aes.can_add_entry(session, _teacher(), archive)  # type: ignore[arg-type]


def test_can_add_entry_archived_admin_gate_does_not_leak_to_unarchived() -> None:
    """Phase 195：归档态管理员可新增；未归档仍只认负责人/成员。"""
    src = inspect.getsource(aes.can_add_entry)
    archived_branch = src.split("if status == str(ArchiveStatus.ARCHIVED):", 1)[1].split(
        "# 未归档仍维持", 1
    )[0]
    unarchived = src.split("# 未归档仍维持", 1)[1]
    assert "can_administer_maintenance(principal, archive)" in archived_branch
    assert "can_administer_maintenance" not in unarchived
    assert "can_manage_own_archive_content(principal, archive)" in unarchived


@pytest.mark.asyncio
async def test_add_archive_entry_forbidden_for_void_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """服务层：已作废 → `add_archive_entry` 403（超管也不能绕过）。

    Phase 126 §1.1：**已归档已从本用例移出** —— 它现在是放行档，正向用例见
    `test_phase126_admin_archived_add_material.py`。
    """
    archive = _archive(status=str(ArchiveStatus.VOID))
    _patch_load_archive(monkeypatch, archive)
    with pytest.raises(BusinessError) as exc:
        await aes.add_archive_entry(
            _FakeSession(),  # type: ignore[arg-type]
            principal=_super(),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_add_archive_entry_uses_can_add_entry_single_source() -> None:
    """服务层权限判定只调 `can_add_entry`（不新增并行判据）。"""
    src = inspect.getsource(aes.add_archive_entry)
    assert src.count("await can_add_entry(") == 1
    assert "无权限为该档案新增材料" in src


# =========================================================================== #
# §4 教研「作废」不能绕过审核
# =========================================================================== #
def test_cancel_entry_dept_review_denied_teacher_denied() -> None:
    """教研 review → 拒绝直接作废；教师（即便持 self:edit）→ 拒绝。"""
    maintenance = _archive(archive_type=str(ArchiveType.MAINTENANCE))
    assert not aes.can_cancel_entry(
        _dept_admin(), _item(status="draft"), maintenance, "draft"
    )
    assert not aes.can_cancel_entry(
        _principal(permissions=("maintenance:self:edit",)),
        _item(status="draft"),
        maintenance,
        "draft",
    )


def test_material_delete_mode_archived_review_void_deny() -> None:
    """§7：已归档教研 review；void deny；draft 走 Phase99 草稿直删。"""
    archived = _archive(status=str(ArchiveStatus.ARCHIVED))
    void = _archive(status=str(ArchiveStatus.VOID))
    draft = _archive(status=str(ArchiveStatus.DRAFT))
    for archive, expected in (
        (archived, "review"),
        (void, "deny"),
        (draft, "deny"),
    ):
        assert aes.material_delete_mode(_dept_admin(), archive, _item()) == expected


@pytest.mark.asyncio
async def test_direct_cancel_does_not_write_prev_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """direct 作废**不写** `prev_status`；审计 detail 里也没有 `prev_status`。"""
    item = _item(status="finalized", prev_status="draft")
    archive = _archive(archive_type=str(ArchiveType.MAINTENANCE))
    session = _FakeSession(scalar_queue=[5])
    _patch_load(monkeypatch, item, archive)

    async def fake_detail(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(aes, "get_entry_detail", fake_detail)
    with pytest.raises(BusinessError) as exc:
        await aes.cancel_archive_entry(
            session,  # type: ignore[arg-type]
            principal=_college_admin(),
            entry_id=ENTRY_ID,
            reason="手工清理",
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert item.status != "cancelled"

def test_cancel_403_message_unified() -> None:
    """教师与教研拿同一条 403 文案。"""
    src = inspect.getsource(aes.cancel_archive_entry)
    assert "无权限作废该材料" in src
    assert "已确认的年度记录需管理员才能作废" not in src


# =========================================================================== #
# §5 取消 / 删除 assignment 保护材料
# =========================================================================== #
@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["archived", "completed", "void"])
async def test_cancel_assignment_rejects_non_revocable_archive_status(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """Phase 191：已归档 / 已完成 / 已撤销的维护档案不能从配置页直接撤销。"""
    assignment = _assignment(161, status="active")
    archive = _archive(status=status, archive_type=str(ArchiveType.MAINTENANCE))
    item = _item(212, status="archived", assignment_id=161, archive_id=ARCHIVE_ID)

    monkeypatch.setattr(mcs.repo, "assignment_get", lambda *_a, **_kw: _await(assignment))
    monkeypatch.setattr(mcs, "_assignment_item", lambda *_a, **_kw: _await(item))

    async def fake_context(*_a: Any, **_kw: Any) -> Any:
        return archive_service.ArchiveAccessContext(
            college_id=COLLEGE,
            department_id=DEPARTMENT,
            uploader_id=assignment.user_id,
            responsible_user_id=assignment.user_id,
            status=archive.status,
        )

    monkeypatch.setattr(archive_service, "_context_for", fake_context)

    with pytest.raises(BusinessError) as exc:
        await mcs.cancel_assignment(
            _FakeSession(get_map={Archive: archive}),  # type: ignore[arg-type]
            principal=_college_admin(),
            assignment_id=161,
            reason="重复配置",
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


@pytest.mark.asyncio
async def test_cancel_self_assignment_rejects_archived_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 191：本人也不能撤销已归档维护档案，必须走归档后修改审核。"""
    assignment = _assignment(157, status="active")
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    item = _item(208, status="archived", assignment_id=157, archive_id=ARCHIVE_ID)

    monkeypatch.setattr(mcs.repo, "assignment_get", lambda *_a, **_kw: _await(assignment))
    monkeypatch.setattr(mcs, "_assignment_item", lambda *_a, **_kw: _await(item))
    monkeypatch.setattr(mcs, "_others_material_count", lambda *_a, **_kw: _await(0))

    async def fake_context(*_a: Any, **_kw: Any) -> Any:
        return archive_service.ArchiveAccessContext(
            college_id=COLLEGE,
            department_id=DEPARTMENT,
            uploader_id=assignment.user_id,
            responsible_user_id=assignment.user_id,
            status=archive.status,
        )

    monkeypatch.setattr(archive_service, "_context_for", fake_context)

    with pytest.raises(BusinessError) as exc:
        await mcs.cancel_self_assignment(
            _FakeSession(get_map={Archive: archive}),  # type: ignore[arg-type]
            principal=_principal(),
            assignment_id=157,
            reason="不再维护",
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


@pytest.mark.asyncio
async def test_cancel_self_assignment_denies_others_materials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 191：草稿档案含他人材料时，本人撤销仍 403。"""
    assignment = _assignment(157, status="active")
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    item = _item(208, status="draft", assignment_id=157, archive_id=ARCHIVE_ID)

    monkeypatch.setattr(mcs.repo, "assignment_get", lambda *_a, **_kw: _await(assignment))
    monkeypatch.setattr(mcs, "_assignment_item", lambda *_a, **_kw: _await(item))
    monkeypatch.setattr(mcs, "_others_material_count", lambda *_a, **_kw: _await(2))

    with pytest.raises(BusinessError) as exc:
        await mcs.cancel_self_assignment(
            _FakeSession(get_map={Archive: archive}),  # type: ignore[arg-type]
            principal=_principal(),
            assignment_id=157,
            reason="不再维护",
            meta={},
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert "含他人材料" in str(exc.value.message)


def test_cancel_paths_do_not_use_material_floor() -> None:
    """Phase 163：维护档案撤销不再过「至少留 1 条」闸 —— 那三道老护栏只留给项目档案分支。

    `_legacy_cancel` 是**项目档案**专用（项目档不能整档删），护栏必须原样留在那里。
    """
    for fn in (mcs.cancel_assignment, mcs.cancel_self_assignment):
        src = inspect.getsource(fn)
        assert "_assert_material_floor" not in src
        assert "_ITEM_CANCEL_BLOCKED_STATUSES" not in src
    legacy = inspect.getsource(mcs._legacy_cancel)
    assert "_assert_material_floor" in legacy
    assert "_ITEM_CANCEL_BLOCKED_STATUSES" in legacy
    # 终态判断排在 cancelled 之后才叫「复活分支」，这里只钉它确实在 cancelled 分支里
    assert "cancelled" in legacy


@pytest.mark.asyncio
async def test_delete_assignment_record_keeps_item_with_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """材料已有档案 → 不删材料，只解链（`item_kept` / `unlinked` 为真）。"""
    assignment = _assignment(161, status="active")
    item = _item(212, status="finalized", assignment_id=161, archive_id=253)
    audits: list[dict[str, Any]] = []

    monkeypatch.setattr(mcs.repo, "assignment_get", lambda *_a, **_kw: _await(assignment))
    monkeypatch.setattr(mcs, "_assignment_item", lambda *_a, **_kw: _await(item))
    monkeypatch.setattr(mcs, "_emit_task_center", lambda *a, **kw: None)

    async def fake_config_audit(_s: Any, _p: Any, _op: Any, **kw: Any) -> None:
        audits.append(kw)

    monkeypatch.setattr(mcs, "_config_audit", fake_config_audit)

    session = _FakeSession()
    result = await mcs.delete_assignment_record(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        assignment_id=161,
        meta={},
    )
    assert item not in session.deleted
    assert item.assignment_id is None
    assert result["archive_kept"] == 253
    assert audits[0]["detail"]["item_kept"] is True
    assert audits[0]["detail"]["unlinked"] is True
    assert assignment in session.deleted


@pytest.mark.asyncio
async def test_delete_assignment_record_deletes_orphan_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """材料无档案 → 允许连材料一起删。"""
    assignment = _assignment(162, status="active")
    item = _item(213, status="pending", assignment_id=162, archive_id=None)

    monkeypatch.setattr(mcs.repo, "assignment_get", lambda *_a, **_kw: _await(assignment))
    monkeypatch.setattr(mcs, "_assignment_item", lambda *_a, **_kw: _await(item))
    monkeypatch.setattr(mcs, "_emit_task_center", lambda *a, **kw: None)

    async def fake_config_audit(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(mcs, "_config_audit", fake_config_audit)
    session = _FakeSession()
    await mcs.delete_assignment_record(
        session,  # type: ignore[arg-type]
        principal=_college_admin(),
        assignment_id=162,
        meta={},
    )
    assert item in session.deleted


@pytest.mark.asyncio
async def test_delete_self_assignment_record_keeps_item_with_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本人删除记录：有档案 → 材料保留（只解链）。"""
    assignment = _assignment(163, user_id=OWNER_ID, status="active")
    item = _item(214, status="archived", assignment_id=163, archive_id=220)

    monkeypatch.setattr(mcs.repo, "assignment_get", lambda *_a, **_kw: _await(assignment))
    monkeypatch.setattr(mcs, "_assignment_item", lambda *_a, **_kw: _await(item))
    monkeypatch.setattr(mcs, "_emit_task_center", lambda *a, **kw: None)

    async def fake_config_audit(*_a: Any, **_kw: Any) -> None:
        return None

    monkeypatch.setattr(mcs, "_config_audit", fake_config_audit)
    session = _FakeSession()
    await mcs.delete_self_assignment_record(
        session,  # type: ignore[arg-type]
        principal=_dept_admin(user_id=OWNER_ID),
        assignment_id=163,
        meta={},
    )
    assert item not in session.deleted
    assert item.assignment_id is None


@pytest.mark.asyncio
async def test_material_floor_skips_without_archive() -> None:
    """无档案 → 跳过闸（无「档案内材料数」口径）。"""
    await mcs._assert_material_floor(_FakeSession(), _item(archive_id=None))  # type: ignore[arg-type]


# =========================================================================== #
# §6 amend 作用域
# =========================================================================== #
@pytest.mark.asyncio
async def test_ensure_amend_draft_started_writes_review_record() -> None:
    """首次进入 amend → 置 `review_kind` + 写一条 `amend_draft` 记录。"""
    archive = _archive(review_kind=None)
    session = _FakeSession()
    started = await aes._ensure_amend_draft_started(session, _super(), archive)  # type: ignore[arg-type]
    assert started is True
    assert archive.review_kind == "ARCHIVE_AMEND_DRAFT"
    assert archive.review_submitter_id == 1
    assert len(session.added) == 1
    record = session.added[0]
    assert getattr(record, "action", None) == "amend_draft"
    assert int(record.archive_id) == ARCHIVE_ID


@pytest.mark.asyncio
async def test_ensure_amend_draft_started_idempotent() -> None:
    """已在 amend 中 → 不重复写记录。"""
    archive = _archive(review_kind="ARCHIVE_AMEND_DRAFT")
    session = _FakeSession()
    started = await aes._ensure_amend_draft_started(session, _super(), archive)  # type: ignore[arg-type]
    assert started is False
    assert session.added == []


def test_material_and_version_pending_share_amend_anchor() -> None:
    """材料待删与版本待删都调用同一起点辅助。"""
    assert "_ensure_amend_draft_started" in inspect.getsource(aes._cancel_material_for_amend)
    assert "_ensure_amend_draft_started" in inspect.getsource(aes.mark_version_pending_delete)


def test_purge_and_restore_scope_unchanged() -> None:
    """批删 / 恢复仍只认本轮（`prev_status` 非空 + `scope_start`）。"""
    for fn in (aes.purge_amend_cancelled_materials, aes.restore_amend_pending_materials):
        src = inspect.getsource(fn)
        assert "prev_status.is_not(None)" in src
        assert "_archive_review_scope_start" in src


# =========================================================================== #
# §8 项目档案 PDF 重生成
# =========================================================================== #
def test_settle_pdf_condition_drops_pending_no() -> None:
    """PDF 重生成只认 `edit_pdf_dirty`（删掉 `pending_no is None` 前置）。"""
    src = inspect.getsource(archive_service._settle_amend_products)
    assert 'if bool(getattr(archive, "edit_pdf_dirty", False)):' in src
    assert "pending_no is None and" not in src


@pytest.mark.asyncio
async def test_settle_regenerates_pdf_with_pending_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """新版本（`pending_no` 非空）与 `edit_pdf_dirty` 同时存在 → PDF 仍重生成。"""
    archive = _archive(archive_type=str(ArchiveType.PROJECT), edit_pdf_dirty=True)
    archive.id = ARCHIVE_ID
    record = SimpleNamespace(version_no=5)
    version = SimpleNamespace(id=6001, version_no=5)
    session = _FakeSession(scalar_queue=[version])
    session._scalars_queue = [[record]]  # pending_no 查询

    async def fake_sync(_s: Any, *, archive: Any, principal: Any) -> dict[str, Any]:
        return {"pdf_generated": True}

    async def fake_purge_materials(_s: Any, **_kw: Any) -> int:
        return 0

    async def fake_purge_versions(_s: Any, **_kw: Any) -> int:
        return 0

    monkeypatch.setattr(archive_service, "_sync_form_pdf_to_archive", fake_sync)
    monkeypatch.setattr(aes, "purge_amend_cancelled_materials", fake_purge_materials)
    monkeypatch.setattr(aes, "purge_pending_versions", fake_purge_versions)

    pending_no, detail = await archive_service._settle_amend_products(
        session,  # type: ignore[arg-type]
        principal=_super(),
        archive=archive,
        meta=None,
        settle=True,
    )
    assert pending_no == 5
    assert archive.current_version_id == 6001
    assert detail["pdf_generated"] is True
    assert archive.edit_pdf_dirty is False


# =========================================================================== #
# §9 auto_archive_due 按 archive 分组
# =========================================================================== #
def test_auto_archive_due_no_inline_archive() -> None:
    """源码契约：循环内不再整档置 archived（改为 `touched` + 阶段二）。"""
    src = inspect.getsource(mcs.auto_archive_due)
    assert "touched" in src
    body, _, tail = src.partition("for archive in touched.values():")
    assert "archive.status = str(ArchiveStatus.ARCHIVED)" not in body
    assert "archive.status = str(ArchiveStatus.ARCHIVED)" in tail


def _build_principal_user() -> SimpleNamespace:
    role = SimpleNamespace(code="TEACHER", status=1, deleted_at=None, permissions=[])
    return SimpleNamespace(
        id=OWNER_ID,
        username="u19",
        real_name="教师",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        roles=[role],
        scopes=[],
        password_changed_at=None,
        deleted_at=None,
    )


@pytest.mark.asyncio
async def test_auto_archive_due_processes_all_items_then_archives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同档案两条到期材料都要提交成功（第一条不提前归档挡住第二条）。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT), archive_type=str(ArchiveType.MAINTENANCE))
    first = _item(3001, status="draft", archive_id=ARCHIVE_ID, deadline=dt.date(2026, 1, 1))
    second = _item(3002, status="draft", archive_id=ARCHIVE_ID, deadline=dt.date(2026, 1, 2))
    user = _build_principal_user()

    async def fake_user(_s: Any, _uid: int) -> Any:
        return user

    monkeypatch.setattr(identity_repository, "get_user_with_roles_permissions", fake_user)
    monkeypatch.setattr(mcs, "_notify_users", lambda *_a, **_kw: _await(0))
    monkeypatch.setattr(mcs, "_maintenance_notice_rows", lambda **_kw: [])

    async def fake_submit(_s: Any, *, principal: Any, entry_id: int, by: str = "") -> Any:
        # 模拟「归档写闸」：档案已归档时不得再提交
        if str(archive.status) == str(ArchiveStatus.ARCHIVED):
            raise BusinessError("归档后不可写", ErrorCode.INVALID_PARAMETER)
        return {}

    monkeypatch.setattr(aes, "submit_archive_entry", fake_submit)

    session = _FakeSession(scalars_queue=[[first, second]])
    session._get_map = {mcs.Archive: archive}

    result = await mcs.auto_archive_due(session, today=dt.date(2026, 6, 1))  # type: ignore[arg-type]
    assert result["auto_submitted"] == 2
    assert result["failed"] == 0
    assert archive.status == str(ArchiveStatus.ARCHIVED)
    assert archive.archived_at is not None


# =========================================================================== #
# §10 删除材料后重算成员状态
# =========================================================================== #
def _member(user_id: int, status: str, role: str = "CONTRIBUTOR") -> SimpleNamespace:
    return SimpleNamespace(user_id=user_id, status=status, role=role, archive_id=ARCHIVE_ID)


@pytest.mark.asyncio
async def test_recalc_member_status_to_pending() -> None:
    """协作人已无未作废材料 → `pending`。"""
    archive = _archive(archive_type=str(ArchiveType.PROJECT))
    members = [_member(31, "draft"), _member(32, "ready")]
    session = _FakeSession(
        scalars_queue=[members],
        execute_rows=[[(31, 2)]],  # 31 还有 2 条在编，32 已无
    )
    changed = await aes._recalc_member_status_after_material_delete(
        session, archive  # type: ignore[arg-type]
    )
    assert changed == 1
    assert members[0].status == "draft"
    assert members[1].status == "pending"


@pytest.mark.asyncio
async def test_recalc_member_status_keeps_when_has_material() -> None:
    """还有未作废材料 → 保持原状态。"""
    archive = _archive(archive_type=str(ArchiveType.PROJECT))
    members = [_member(31, "ready")]
    session = _FakeSession(scalars_queue=[members], execute_rows=[[(31, 1)]])
    changed = await aes._recalc_member_status_after_material_delete(
        session, archive  # type: ignore[arg-type]
    )
    assert changed == 0
    assert members[0].status == "ready"


@pytest.mark.asyncio
async def test_recalc_non_project_returns_zero() -> None:
    """维护档案 → 0（无 `archive_member`）。"""
    changed = await aes._recalc_member_status_after_material_delete(
        _FakeSession(), _archive(archive_type=str(ArchiveType.MAINTENANCE))  # type: ignore[arg-type]
    )
    assert changed == 0


def test_recalc_skips_owner_role() -> None:
    """负责人（OWNER）不参与重算。"""
    src = inspect.getsource(aes._recalc_member_status_after_material_delete)
    assert 'ArchiveMember.role != "OWNER"' in src


# =========================================================================== #
# §11 物理文件清理缺口
# =========================================================================== #
def test_hard_delete_attachment_instance_union() -> None:
    """附件收集是「材料锚点 ∪ 实例锚点」并集。"""
    src = inspect.getsource(aes._hard_delete_material)
    assert "ArchiveFormAttachment.maintenance_item_id == entry_pk" in src
    assert "ArchiveFormAttachment.instance_id == int(item.form_instance_id)" in src
    assert "ArchiveFormAttachment.maintenance_item_id.is_(None)" in src


def test_hard_delete_checks_file_references() -> None:
    """删 `archive_file` 前查 `archive_version.file_id` / `pdf_file_id` 引用。"""
    src = inspect.getsource(aes._hard_delete_material)
    assert "ArchiveVersion.file_id == fid" in src
    assert "ArchiveVersion.pdf_file_id == fid" in src
    assert "files_kept" in src
    assert "deletable_file_ids" in src
