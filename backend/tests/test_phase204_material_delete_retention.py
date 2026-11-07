"""Phase 204 §B：材料删除改为「整档保留」，配置失去承载者时随材料取消。

本文件守四件事（对应 `docs/phase204-remaining-archive-remediation.md` §三）：

1. **不再以「唯一承载」阻断删除** —— 无接棒 → `assignment.status='cancelled'` + 审计
   `assignment_cancelled_material_deleted`（六字段 + reason），材料照常删；
2. **审计要能回答「这条配置为什么没了」** —— owner / form / reason 必须落库；
   姓名查不到降级为 `None`，绝不因此阻断删除；
3. **「至少留一份」只有一份判据** —— 整档口径（不按 user_id / form_id 分人算）；
4. **批删被挡住要回传** —— `blocked` 出参 + 审核响应 `entries_purge_blocked`，
   不再「静默跳过却返回成功」。

历史口径见 `docs/decisions/DR-001-material-delete-no-successor.md`（已被 DR-015 取代）。
"""

from __future__ import annotations

import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope
from app.models.maintenance import MaintenanceAssignment
from app.services import archive_entry_service as aes
from app.services import archive_service

ARCHIVE_ID = 951
ITEM_ID = 9511
ASSIGNMENT_ID = 177
OWNER_ID = 9

AUDITS: list[dict[str, Any]] = []


# --------------------------------------------------------------------------- 桩


def _principal() -> Principal:
    return Principal(
        user_id=1,
        username="admin",
        real_name="管理员",
        college_id=1,
        department_id=3,
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=True,
    )


def _archive() -> SimpleNamespace:
    return SimpleNamespace(id=ARCHIVE_ID, name="维护档案 951", archive_no="M-951")


def _item(*, status: str = "finalized", assignment_id: int | None = ASSIGNMENT_ID) -> Any:
    return SimpleNamespace(
        id=ITEM_ID,
        archive_id=ARCHIVE_ID,
        form_id=7,
        user_id=OWNER_ID,
        status=status,
        title="发展史-1",
        assignment_id=assignment_id,
    )


def _assignment(*, status: str = "active", user_id: int = OWNER_ID) -> Any:
    return SimpleNamespace(id=ASSIGNMENT_ID, user_id=user_id, form_id=7, status=status)


class _Session:
    """取消配置路径的最小桩：`get`（配置/材料）+ `execute`（姓名查询）+ `flush`。"""

    def __init__(
        self,
        *,
        assignment: Any = None,
        user_rows: list[tuple[Any, str, str]] | None = None,
        execute_raises: bool = False,
    ) -> None:
        self._assignment = assignment
        self._user_rows = list(user_rows or [])
        self._execute_raises = execute_raises
        self.flushed = 0
        self.locks: list[tuple[Any, int]] = []

    async def get(self, entity: Any, pk: Any, **kwargs: Any) -> Any:
        if kwargs.get("with_for_update"):
            self.locks.append((entity, int(pk)))
        if entity is MaintenanceAssignment:
            return self._assignment
        return None

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        if self._execute_raises:
            raise RuntimeError("模拟查姓名失败")
        rows = self._user_rows

        class _Result:
            def all(self) -> list[Any]:
                return list(rows)

        return _Result()

    async def flush(self) -> None:
        self.flushed += 1


class _CountSession:
    """`_ensure_not_last_material` 只需要一次 `scalar(count)`。"""

    def __init__(self, live: int) -> None:
        self._live = live

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._live


@pytest.fixture(autouse=True)
def _silence(monkeypatch: pytest.MonkeyPatch) -> None:
    AUDITS.clear()

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        AUDITS.append(dict(kwargs.get("detail") or {}))

    monkeypatch.setattr(aes, "_audit", fake_audit)


# --------------------------------------------------------------------------- ① 取消配置 + 审计


@pytest.mark.asyncio
async def test_cancel_writes_six_field_audit_with_owner_name() -> None:
    assignment = _assignment()
    session = _Session(assignment=assignment, user_rows=[(OWNER_ID, "u9", "张老师")])
    item = _item()

    await aes._cancel_assignment_for_deleted_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=_archive(),
        assignment_id=ASSIGNMENT_ID,
    )

    assert assignment.status == "cancelled"
    assert session.flushed == 1
    assert session.locks == [(MaintenanceAssignment, ASSIGNMENT_ID)], "配置行必须加锁"
    detail = AUDITS[-1]
    assert detail["action"] == "assignment_cancelled_material_deleted"
    assert detail["assignment_id"] == ASSIGNMENT_ID
    assert detail["material_id"] == ITEM_ID
    assert detail["archive_id"] == ARCHIVE_ID
    assert detail["owner_user_id"] == OWNER_ID
    assert detail["owner_name"] == "张老师"
    assert detail["form_id"] == 7
    assert detail["reason"] == "material_deleted_without_successor"


@pytest.mark.asyncio
async def test_cancel_still_succeeds_when_name_lookup_fails() -> None:
    """查姓名失败只是降级为 `None` —— **绝不能因为附属信息把删除拖下水**。"""
    assignment = _assignment()
    session = _Session(assignment=assignment, execute_raises=True)

    await aes._cancel_assignment_for_deleted_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(),
        archive=_archive(),
        assignment_id=ASSIGNMENT_ID,
    )

    assert assignment.status == "cancelled"
    assert AUDITS[-1]["owner_name"] is None
    assert AUDITS[-1]["owner_user_id"] == OWNER_ID


@pytest.mark.asyncio
async def test_cancel_is_idempotent_for_already_cancelled_assignment() -> None:
    assignment = _assignment(status="cancelled")
    session = _Session(assignment=assignment)

    await aes._cancel_assignment_for_deleted_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(),
        archive=_archive(),
        assignment_id=ASSIGNMENT_ID,
    )

    assert session.flushed == 0, "已取消的配置不再写库（幂等）"
    assert AUDITS and AUDITS[-1]["action"] == "assignment_cancelled_material_deleted"


@pytest.mark.asyncio
async def test_cancel_tolerates_missing_assignment_row() -> None:
    """悬挂引用（配置行已被物理删）→ 只告警 + 留审计，不阻断删材料。"""
    session = _Session(assignment=None)

    await aes._cancel_assignment_for_deleted_material(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(),
        archive=_archive(),
        assignment_id=ASSIGNMENT_ID,
    )

    assert session.flushed == 0
    detail = AUDITS[-1]
    assert detail["form_id"] == 7, "配置行不在时用材料自己的 form_id 兜底"
    assert detail["owner_user_id"] == OWNER_ID


@pytest.mark.asyncio
async def test_transfer_without_successor_returns_none_after_cancel() -> None:
    """`_transfer_assignment_to_successor` 的契约：无接棒 → 取消 + 返回 `None`（不再抛 400）。"""
    assignment = _assignment()
    session = _Session(assignment=assignment)
    item = _item()

    async def no_successor(_s: Any, _i: Any, _a: Any) -> Any:
        return None

    original = aes._find_assignment_successor
    aes._find_assignment_successor = no_successor  # type: ignore[assignment]
    try:
        moved = await aes._transfer_assignment_to_successor(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            item=item,
            archive=_archive(),
        )
    finally:
        aes._find_assignment_successor = original  # type: ignore[assignment]

    assert moved is None
    assert assignment.status == "cancelled"
    assert item.assignment_id == ASSIGNMENT_ID


@pytest.mark.asyncio
async def test_no_assignment_means_no_cancel_no_audit() -> None:
    """材料本就没挂配置 → 什么都不做（既不加锁也不写审计）。"""
    session = _Session(assignment=None)
    moved = await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(assignment_id=None),
        archive=_archive(),
    )
    assert moved is None
    assert session.locks == []
    assert AUDITS == []


# --------------------------------------------------------------------------- ② 至少留一份


@pytest.mark.asyncio
async def test_last_material_guard_uses_unified_copy() -> None:
    session = _CountSession(live=1)
    with pytest.raises(BusinessError) as exc:
        await aes._ensure_not_last_material(
            session,  # type: ignore[arg-type]
            _item(status="finalized"),
            _archive(),
        )
    assert exc.value.message == "该档案只剩一份材料，不能删除；如需清空，请删除整个档案"
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


@pytest.mark.asyncio
async def test_last_material_guard_allows_when_two_alive() -> None:
    session = _CountSession(live=2)
    await aes._ensure_not_last_material(
        session,  # type: ignore[arg-type]
        _item(status="finalized"),
        _archive(),
    )  # 不抛即通过


@pytest.mark.asyncio
async def test_last_material_guard_counts_cancelled_target_as_zero() -> None:
    """目标本身已 `cancelled` → 不占名额，剩 1 条存活也允许继续。"""
    session = _CountSession(live=1)
    await aes._ensure_not_last_material(
        session,  # type: ignore[arg-type]
        _item(status="cancelled"),
        _archive(),
    )


def _code_only(func: Any) -> str:
    """剥掉 docstring 与行注释，只留可执行代码（注释里提到 user_id 不算判据）。"""
    import re

    src = inspect.getsource(func)
    src = re.sub(r'""".*?"""', "", src, flags=re.S)
    return re.sub(r"#.*", "", src)


def test_last_material_guard_is_archive_wide() -> None:
    """判据只看「档案 + 未作废」，**不按 user_id / form_id 分人分表算**（Phase 203 §2）。"""
    src = _code_only(aes._ensure_not_last_material)
    assert "MaintenanceItem.archive_id == int(archive.id)" in src
    assert "MaintenanceItem.status != STATUS_CANCELLED" in src
    assert "user_id" not in src, "负责人 / 协作人不参与保留判断"
    assert "form_id" not in src, "form_id 不参与保留判断"


def test_only_once_last_material_guard_exists() -> None:
    """只允许一份守卫：`maintenance_chain_service` 必须**复用**，不许自造第二份判据。"""
    from app.services import maintenance_chain_service as mcs

    src = inspect.getsource(mcs)
    assert "archive_entry_service._ensure_not_last_material" in src
    assert "只剩一份材料" in src, "撤销配置入口按子串改写文案，判据仍是同一份"


# --------------------------------------------------------------------------- ③ blocked 回传


def test_review_response_carries_entries_purge_blocked() -> None:
    """两个审核分支都必须把 blocked 传进去、并写进 `sync_detail`。"""
    src = inspect.getsource(archive_service._settle_amend_products)
    assert src.count("purge_amend_cancelled_materials(") == 2
    assert src.count("blocked=purge_blocked") == 2
    assert src.count('sync_detail["entries_purge_blocked"] = purge_blocked') == 2


@pytest.mark.asyncio
async def test_purge_appends_blocked_entry_with_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive()
    blocked_item = _item(status="cancelled")
    blocked_item.prev_status = "finalized"
    session = _Session()

    class _Rows:
        def all(self) -> list[Any]:
            return [blocked_item]

    async def fake_scalars(_stmt: Any) -> _Rows:
        return _Rows()

    session.scalars = fake_scalars  # type: ignore[attr-defined]

    from app.services import form_service

    async def fake_scope(_s: Any, _a: Any) -> dt.datetime:
        return dt.datetime(2026, 10, 1, tzinfo=dt.UTC)

    async def fake_hard(_s: Any, **_kw: Any) -> Any:
        raise BusinessError(
            ErrorCode.INVALID_PARAMETER, "该档案只剩一份材料，不能删除；如需清空，请删除整个档案"
        )

    monkeypatch.setattr(form_service, "_archive_review_scope_start", fake_scope)
    monkeypatch.setattr(aes, "_hard_delete_material", fake_hard)

    reported: list[dict[str, Any]] = []
    n = await aes.purge_amend_cancelled_materials(
        session,  # type: ignore[arg-type]
        archive=archive,
        principal=_principal(),
        blocked=reported,
    )
    assert n == 0
    assert reported == [
        {"entry_id": ITEM_ID, "reason": "该档案只剩一份材料，不能删除；如需清空，请删除整个档案"}
    ]
