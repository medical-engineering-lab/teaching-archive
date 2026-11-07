"""Phase 87：维护档案列表对齐（`docs/phase87-maintenance-list-parity.md`）。

本文件只锁**后端契约**（前端在 `frontend/src/phase87MaintenanceListParity.spec.ts`）：

- **§2.1 立项人**：`MaintenanceItemRead` / `MaintenanceAssignmentRow` 各带
  `initiator_id / initiator_name / initiator_role`；取值 = **发起人**
  （项目档案 → `task_batch.created_by`；维护档案 → `maintenance_assignment.created_by`），
  两处都取不到 → 该 key 不出现（前端显示「—」），**历史不回填**。
  纯函数 `build_initiator_sources` 是唯一真源（项目档案优先）。
- **§2.5 孤儿补建**：新增 `ensure_archive_for_item`（幂等）——
  已建好直接返回；仅附件只补 `archive_id`；`cancelled` 拒建（400）。
- **§3 端点**：`POST /maintenance/items/{item_id}/ensure-archive` 已注册。

本机无 PostgreSQL，全部打桩；pytest-asyncio 严格模式逐个标 `@pytest.mark.asyncio`。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.api.v1.endpoints import maintenance as maintenance_ep
from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope
from app.models.maintenance import MaintenanceItem
from app.schemas.maintenance import MaintenanceAssignmentRow, MaintenanceItemRead
from app.services import maintenance_chain_service as svc

ITEM_ID = 901
ARCHIVE_ID = 181
ASSIGNMENT_ID = 55
OWNER_ID = 9
BATCH_CREATOR_ID = 3
ASSIGN_CREATOR_ID = 4
FORM_ID = 7


def _principal(user_id: int = OWNER_ID) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset({"maintenance:self:edit"}),
        data_scope=DataScope.SELF,
        is_super=False,
    )


def _item(**overrides: Any) -> MaintenanceItem:
    values: dict[str, Any] = {
        "id": ITEM_ID,
        "form_id": FORM_ID,
        "user_id": OWNER_ID,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "term": 0,
        "status": "draft",
        "assignment_id": ASSIGNMENT_ID,
        "archive_id": None,
        "form_instance_id": None,
    }
    values.update(overrides)
    return MaintenanceItem(**values)


class _Session:
    """`ensure_archive_for_item` 用到的最小会话：get(表) / scalar(复用实例) / flush。"""

    def __init__(self, *, form: Any | None = None, instance_id: int | None = None) -> None:
        self._form = form
        self._instance_id = instance_id
        self.gets: list[Any] = []
        self.flushed = 0

    async def get(self, model: Any, ident: Any) -> Any:
        self.gets.append((model, ident))
        return self._form

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._instance_id

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(all=list)

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本用例不应真的查库")

    async def flush(self) -> None:
        self.flushed += 1


# --------------------------------------------------------------------------- #
# §2.1 Schema 契约：三个字段都在
# --------------------------------------------------------------------------- #
def test_item_read_schema_declares_initiator_fields() -> None:
    for name in ("initiator_id", "initiator_name", "initiator_role"):
        assert name in MaintenanceItemRead.model_fields


def test_assignment_row_schema_declares_initiator_fields() -> None:
    for name in ("initiator_id", "initiator_name", "initiator_role"):
        assert name in MaintenanceAssignmentRow.model_fields


# --------------------------------------------------------------------------- #
# §2.1 `build_initiator_sources`（纯函数 · 唯一真源）
# --------------------------------------------------------------------------- #
def test_project_archive_initiator_wins_over_assignment() -> None:
    """项目档案 → 立项人取 `task_batch.created_by`（学院/教研室立项人），优先于配置创建人。"""
    out = svc.build_initiator_sources(
        [(ITEM_ID, ARCHIVE_ID, ASSIGNMENT_ID)],
        assignment_creators={ASSIGNMENT_ID: ASSIGN_CREATOR_ID},
        batch_creators={ARCHIVE_ID: BATCH_CREATOR_ID},
    )
    assert out == {ITEM_ID: BATCH_CREATOR_ID}


def test_maintenance_falls_back_to_assignment_creator() -> None:
    """维护档案（不在 batch_creators 里）→ 取 `maintenance_assignment.created_by`。"""
    out = svc.build_initiator_sources(
        [(ITEM_ID, ARCHIVE_ID, ASSIGNMENT_ID)],
        assignment_creators={ASSIGNMENT_ID: ASSIGN_CREATOR_ID},
        batch_creators={},
    )
    assert out == {ITEM_ID: ASSIGN_CREATOR_ID}


def test_archive_without_batch_falls_back_to_assignment() -> None:
    """有 `archive_id` 但该档案不是项目档案 → 仍回落维护配置创建人（不误判为空）。"""
    out = svc.build_initiator_sources(
        [(ITEM_ID, ARCHIVE_ID, ASSIGNMENT_ID)],
        assignment_creators={ASSIGNMENT_ID: ASSIGN_CREATOR_ID},
        batch_creators={999: BATCH_CREATOR_ID},  # 另一条档案的批次创建人
    )
    assert out == {ITEM_ID: ASSIGN_CREATOR_ID}


def test_missing_both_sources_key_absent() -> None:
    """两处都取不到 → **不出现该 key**（前端显示「—」，不做历史回填）。"""
    out = svc.build_initiator_sources(
        [(ITEM_ID, None, None)],
        assignment_creators={},
        batch_creators={},
    )
    assert out == {}


def test_null_archive_id_skips_batch_lookup() -> None:
    """`archive_id` 为空 → 直接走配置创建人（不因 None 崩溃）。"""
    out = svc.build_initiator_sources(
        [(ITEM_ID, None, ASSIGNMENT_ID)],
        assignment_creators={ASSIGNMENT_ID: ASSIGN_CREATOR_ID},
        batch_creators={},
    )
    assert out == {ITEM_ID: ASSIGN_CREATOR_ID}


# --------------------------------------------------------------------------- #
# §2.5 `ensure_archive_for_item` —— 幂等
# --------------------------------------------------------------------------- #
@pytest.fixture()
def _stub_load_mine(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    box: dict[str, Any] = {}

    async def fake_load(session: Any, *, principal: Any, item_id: int) -> MaintenanceItem:  # noqa: ARG001
        return box["item"]

    monkeypatch.setattr(svc, "_load_mine", fake_load)
    return box


@pytest.mark.asyncio
async def test_cancelled_item_is_rejected(
    _stub_load_mine: dict[str, Any],
) -> None:
    _stub_load_mine["item"] = _item(status="cancelled")
    with pytest.raises(BusinessError) as exc:
        await svc.ensure_archive_for_item(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(),
            item_id=ITEM_ID,
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


@pytest.mark.asyncio
async def test_already_built_item_is_idempotent(
    monkeypatch: pytest.MonkeyPatch, _stub_load_mine: dict[str, Any]
) -> None:
    """已有 `archive_id` + `form_instance_id` → 直接返回，**不重复建档**。"""
    _stub_load_mine["item"] = _item(archive_id=ARCHIVE_ID, form_instance_id=778)
    created: list[Any] = []

    async def fake_create(session: Any, **kwargs: Any) -> dict[str, Any]:  # noqa: ARG001
        created.append(kwargs)
        return {"archive_id": ARCHIVE_ID, "form_instance_id": None}

    monkeypatch.setattr(svc, "_create_archive_for_item", fake_create)
    monkeypatch.setattr(svc, "_create_plain_archive_for_item", fake_create)

    session = _Session(form=SimpleNamespace(id=FORM_ID, name="表", category_id=12))
    result = await svc.ensure_archive_for_item(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item_id=ITEM_ID,
        meta={},
    )
    assert result == {
        "archive_id": ARCHIVE_ID,
        "form_instance_id": 778,
        "created": False,
    }
    assert created == []  # 未触发任何建档


@pytest.mark.asyncio
async def test_plain_orphan_builds_archive_only(
    monkeypatch: pytest.MonkeyPatch, _stub_load_mine: dict[str, Any]
) -> None:
    """仅附件孤儿（`form_id is None`）→ 只补 `archive_id`，无在线表格实例。"""
    item = _item(form_id=None, archive_id=None)
    _stub_load_mine["item"] = item
    calls: list[Any] = []

    async def fake_plain(session: Any, *, principal: Any, item: Any, meta: Any) -> dict[str, Any]:  # noqa: ARG001
        calls.append(item)
        item.archive_id = ARCHIVE_ID  # 模拟真实建档回填
        return {"archive_id": ARCHIVE_ID, "form_instance_id": None}

    monkeypatch.setattr(svc, "_create_plain_archive_for_item", fake_plain)

    result = await svc.ensure_archive_for_item(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        item_id=ITEM_ID,
        meta={},
    )
    assert result == {
        "archive_id": ARCHIVE_ID,
        "form_instance_id": None,
        "created": False,
    }
    assert calls == [item]

    # 幂等：第二次调用不再建档
    await svc.ensure_archive_for_item(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        item_id=ITEM_ID,
        meta={},
    )
    assert calls == [item]


@pytest.mark.asyncio
async def test_form_orphan_builds_archive_and_instance(
    monkeypatch: pytest.MonkeyPatch, _stub_load_mine: dict[str, Any]
) -> None:
    """有表孤儿 → 走共享单源：建档 + 开空白实例（`created=True`）。"""
    _stub_load_mine["item"] = _item(archive_id=None, form_instance_id=None)
    created_archive: list[Any] = []
    opened: list[dict[str, Any]] = []

    async def fake_create(session: Any, *, principal: Any, item: Any, form: Any, meta: Any) -> dict[str, Any]:  # noqa: ARG001
        created_archive.append(form)
        item.archive_id = ARCHIVE_ID
        return {"archive_id": ARCHIVE_ID, "form_instance_id": None}

    async def fake_open(session: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        opened.append(kwargs)
        return SimpleNamespace(id=778)

    monkeypatch.setattr(svc, "_create_archive_for_item", fake_create)
    monkeypatch.setattr("app.services.form_service.open_manual_instance", fake_open)

    session = _Session(form=SimpleNamespace(id=FORM_ID, name="表", category_id=12))
    result = await svc.ensure_archive_for_item(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item_id=ITEM_ID,
        meta={},
    )
    assert result == {
        "archive_id": ARCHIVE_ID,
        "form_instance_id": 778,
        "created": True,
    }
    assert len(created_archive) == 1
    assert opened and opened[0]["member_user_id"] == OWNER_ID


# --------------------------------------------------------------------------- #
# §3 端点注册
# --------------------------------------------------------------------------- #
def test_ensure_archive_endpoint_registered() -> None:
    paths = {
        (getattr(route, "path", ""), tuple(sorted(getattr(route, "methods", set()) or ())))
        for route in maintenance_ep.router.routes
    }
    assert ("/maintenance/items/{item_id}/ensure-archive", ("POST",)) in paths


def test_ensure_archive_for_item_exported() -> None:
    assert "ensure_archive_for_item" in svc.__all__
