"""Phase 99 §10：assignment 接棒删除的**唯一约束冲突**热修回归。

生产现象（archive 270 / item 271）：

- item 271 `assignment_id = 152`；
- item 277 是同档案 / 同 user / 同 form 的**未挂接**后继材料；
- 旧 `_transfer_assignment_to_successor()` 直接把 `item 277.assignment_id` 设为 152，
  而此刻 `item 271.assignment_id` **仍是** 152；
- PostgreSQL 唯一索引 `uq_maintenance_item_assignment` 冲突 → 前端报
  「数据已存在（唯一约束冲突），请刷新后重试」。

本文件把「**顺序是契约**」钉死：先释放唯一键（原材料置 `None` + flush），
再让接棒材料占用同一配置号。另附行锁纪律与源码顺序守卫。

真并发需要真库（本机无 PG），因此用「带唯一索引语义的会话桩」把旧顺序复现成红、
把新顺序钉成绿，并以 `FOR UPDATE` 的存在作为并发串行点的守卫。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import re
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.auth import Principal
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.models.maintenance import MaintenanceAssignment, MaintenanceItem
from app.services import archive_entry_service as aes

# 生产现场编号（archive 270 / item 271 / successor 277 / assignment 152）
ARCHIVE_ID = 270
ITEM_ID = 271
SUCCESSOR_ID = 277
ASSIGNMENT_ID = 152
OWNER_ID = 6
COLLEGE = 1
DEPARTMENT = 3

_UNIQUE_INDEX = "uq_maintenance_item_assignment"

_AUDITS: list[dict[str, Any]] = []


# --------------------------------------------------------------------------- 桩
def _principal(*, is_super: bool = True) -> Principal:
    return Principal(
        user_id=OWNER_ID,
        username=f"u{OWNER_ID}",
        real_name=f"用户{OWNER_ID}",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        permissions=frozenset(("maintenance:configure",)),
        data_scope=DataScope.SELF,
        is_super=is_super,
    )


def _archive() -> SimpleNamespace:
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no="M-270",
        name="维护档案 270",
        archive_type=str(ArchiveType.MAINTENANCE),
        status=str(ArchiveStatus.ARCHIVED),
        lifecycle_status="active",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        responsible_user_id=OWNER_ID,
        uploader_id=OWNER_ID,
        year=2026,
        edit_pdf_dirty=False,
    )


def _item(
    item_id: int,
    *,
    assignment_id: int | None = None,
    status: str = "finalized",
    year: int = 2024,
    term: int = 0,
    deadline: dt.date | None = None,
) -> MaintenanceItem:
    return MaintenanceItem(
        id=item_id,
        assignment_id=assignment_id,
        form_id=7,
        form_version_id=33,
        entry_id=None,
        user_id=OWNER_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        year=year,
        term=term,
        status=status,
        title=f"材料-{item_id}",
        entry_no=str(item_id),
        archive_id=ARCHIVE_ID,
        form_instance_id=None,
        deadline=deadline,
    )


def _assignment(
    assignment_id: int = ASSIGNMENT_ID,
    *,
    year: int = 2026,
    term: int = 1,
    deadline: dt.date | None = dt.date(2026, 12, 31),
) -> SimpleNamespace:
    return SimpleNamespace(
        id=assignment_id,
        user_id=OWNER_ID,
        form_id=7,
        year=year,
        term=term,
        deadline=deadline,
        status="active",
    )


class _UniqueViolation(RuntimeError):
    """模拟 PostgreSQL 唯一索引 `uq_maintenance_item_assignment` 冲突（异常里有索引名）。"""


class _IndexedSession:
    """带「唯一索引」语义的会话桩：`flush()` 时扫描被跟踪行。

    任一个非空 `assignment_id` 同时出现在两行上 → 抛 `_UniqueViolation`
    （即旧实现必然踩到的 409）。同时记录每次 flush 的行快照与行锁调用。
    """

    def __init__(self, rows: list[Any], *, with_for_update_map: dict[Any, Any] | None = None) -> None:
        self._rows = list(rows)
        self._get_map = dict(with_for_update_map or {})
        self.flushes: list[list[tuple[int, int | None]]] = []
        self.locks: list[tuple[Any, int]] = []

    async def get(self, entity: Any, pk: Any, **kwargs: Any) -> Any:
        if kwargs.get("with_for_update"):
            self.locks.append((entity, int(pk)))
        return self._get_map.get((entity, int(pk))) or self._get_map.get(entity)

    async def flush(self) -> None:
        seen: dict[int, int] = {}
        for row in self._rows:
            aid = row.assignment_id
            if aid is None:
                continue
            if int(aid) in seen:
                raise _UniqueViolation(
                    f'duplicate key value violates unique constraint "{_UNIQUE_INDEX}"'
                )
            seen[int(aid)] = int(row.id)
        self.flushes.append([(int(r.id), r.assignment_id) for r in self._rows])


class _SuccessorSession(_IndexedSession):
    """在 `_IndexedSession` 基础上，让接棒候选查询返回指定对象。"""

    def __init__(
        self,
        rows: list[Any],
        *,
        successor: Any,
        with_for_update_map: dict[Any, Any] | None = None,
    ) -> None:
        super().__init__(rows, with_for_update_map=with_for_update_map)
        self._successor = successor
        self.scalar_calls = 0

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        self.scalar_calls += 1
        return self._successor


def _patch_audit(monkeypatch: pytest.MonkeyPatch) -> None:
    _AUDITS.clear()

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        _AUDITS.append(kwargs)

    monkeypatch.setattr(aes, "_audit", fake_audit)


def _audit_details() -> list[dict[str, Any]]:
    return [dict(a.get("detail", {})) for a in _AUDITS]


def _code_only(func: Any) -> str:
    """剥掉 docstring 与行注释，只留可执行代码（避免注释里的同形文字干扰断言）。"""
    src = inspect.getsource(func)
    src = re.sub(r'""".*?"""', "", src, flags=re.S)
    src = re.sub(r"#.*", "", src)
    return src


# =========================================================================== #
# §10.1 复现：旧顺序必然撞唯一索引
# =========================================================================== #
async def _legacy_transfer(
    session: _IndexedSession,
    *,
    item: Any,
    successor: Any,
    assignment: Any,
) -> int:
    """**错误顺序**（Phase 98 原文的转账三步）：先占用、无释放。

    保留此实现是为了让「修复前必然 409」成为可执行证据，而不是口头描述。
    """
    successor.assignment_id = int(item.assignment_id)
    if assignment is not None:
        successor.year = int(assignment.year)
        successor.term = int(assignment.term)
        successor.deadline = assignment.deadline
    await session.flush()
    return int(successor.id)


def test_old_order_violates_unique_index() -> None:
    """旧顺序（先占用、后释放）→ 唯一索引冲突，即生产 409 的根因。"""
    item = _item(ITEM_ID, assignment_id=ASSIGNMENT_ID)
    successor = _item(SUCCESSOR_ID, assignment_id=None)
    session = _IndexedSession([item, successor])

    with pytest.raises(_UniqueViolation) as exc:
        asyncio.run(
            _legacy_transfer(session, item=item, successor=successor, assignment=_assignment())
        )
    assert _UNIQUE_INDEX in str(exc.value)
    # 旧实现把两行都写成 152（即前端看到的「数据已存在」）
    assert item.assignment_id == ASSIGNMENT_ID
    assert successor.assignment_id == ASSIGNMENT_ID


# =========================================================================== #
# §10.2 修复：先释放唯一键，再占用
# =========================================================================== #
@pytest.mark.asyncio
async def test_transfer_releases_unique_key_before_acquiring(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """正确顺序：原材料置 None + flush → 接棒材料占用 + flush；全程不撞唯一索引。"""
    _patch_audit(monkeypatch)
    item = _item(ITEM_ID, assignment_id=ASSIGNMENT_ID)
    successor = _item(SUCCESSOR_ID, assignment_id=None)
    assignment = _assignment()
    session = _SuccessorSession(
        [item, successor],
        successor=successor,
        with_for_update_map={MaintenanceAssignment: assignment},
    )

    moved = await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=_archive(),
    )

    assert moved == SUCCESSOR_ID
    # 两次 flush 语义：先「两行都空」，再「接棒材料独占 152」——中间态从未重复
    assert session.flushes == [
        [(ITEM_ID, None), (SUCCESSOR_ID, None)],
        [(ITEM_ID, None), (SUCCESSOR_ID, ASSIGNMENT_ID)],
    ]
    # 原材料最终为 None；接棒材料独占配置号
    assert item.assignment_id is None
    assert successor.assignment_id == ASSIGNMENT_ID


@pytest.mark.asyncio
async def test_transfer_syncs_year_term_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """接棒材料同步配置的 year / term / deadline（配置属性随配置号一起搬走）。"""
    _patch_audit(monkeypatch)
    item = _item(ITEM_ID, assignment_id=ASSIGNMENT_ID, year=2024, term=0)
    successor = _item(SUCCESSOR_ID, assignment_id=None, year=2025, term=2)
    assignment = _assignment(year=2026, term=1, deadline=dt.date(2027, 1, 15))
    session = _SuccessorSession(
        [item, successor],
        successor=successor,
        with_for_update_map={MaintenanceAssignment: assignment},
    )

    await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=_archive(),
    )

    assert (successor.year, successor.term, successor.deadline) == (
        2026,
        1,
        dt.date(2027, 1, 15),
    )


@pytest.mark.asyncio
async def test_transfer_audit_uses_captured_assignment_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """审计用**捕获的局部变量**（此刻 `item.assignment_id` 已为 None）。"""
    _patch_audit(monkeypatch)
    item = _item(ITEM_ID, assignment_id=ASSIGNMENT_ID)
    successor = _item(SUCCESSOR_ID, assignment_id=None)
    session = _SuccessorSession(
        [item, successor],
        successor=successor,
        with_for_update_map={MaintenanceAssignment: _assignment()},
    )

    await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=_archive(),
    )

    details = _audit_details()
    assert len(details) == 1
    assert item.assignment_id is None
    assert details[0]["action"] == "assignment_successor_transfer"
    assert details[0]["assignment_id"] == ASSIGNMENT_ID
    assert details[0]["from_item_id"] == ITEM_ID
    assert details[0]["to_item_id"] == SUCCESSOR_ID
    assert details[0]["archive_id"] == ARCHIVE_ID


# =========================================================================== #
# §10.3 行锁纪律（并发串行点）
# =========================================================================== #
@pytest.mark.asyncio
async def test_transfer_locks_item_then_assignment(monkeypatch: pytest.MonkeyPatch) -> None:
    """加锁顺序：候选查询（SQL 级 FOR UPDATE）→ 原材料行 → 配置行。"""
    _patch_audit(monkeypatch)
    item = _item(ITEM_ID, assignment_id=ASSIGNMENT_ID)
    successor = _item(SUCCESSOR_ID, assignment_id=None)
    session = _SuccessorSession(
        [item, successor],
        successor=successor,
        with_for_update_map={MaintenanceAssignment: _assignment()},
    )

    await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=_archive(),
    )

    assert session.locks == [
        (MaintenanceItem, ITEM_ID),
        (MaintenanceAssignment, ASSIGNMENT_ID),
    ]


def test_successor_query_uses_for_update() -> None:
    """接棒候选查询带 `FOR UPDATE`（防止两个删除请求抢到同一条候选）。"""
    captured: dict[str, Any] = {}

    class _Capture:
        async def scalar(self, stmt: Any) -> Any:
            captured["stmt"] = stmt
            return None

    asyncio.run(
        aes._find_assignment_successor(_Capture(), _item(ITEM_ID), _archive())  # type: ignore[arg-type]
    )
    sql = str(
        captured["stmt"].compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "FOR UPDATE" in sql
    # 六条判据仍在
    assert "archive_id = 270" in sql
    assert "user_id = 6" in sql
    assert "form_id = 7" in sql
    assert "status != 'cancelled'" in sql
    assert "assignment_id IS NULL" in sql
    assert "maintenance_item.id != 271" in sql


@pytest.mark.asyncio
async def test_transfer_locks_item_even_when_get_returns_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`session.get` 命中真实行（同一会话返回 `item` 本体）时行为一致。"""
    _patch_audit(monkeypatch)
    item = _item(ITEM_ID, assignment_id=ASSIGNMENT_ID)
    successor = _item(SUCCESSOR_ID, assignment_id=None)
    session = _SuccessorSession(
        [item, successor],
        successor=successor,
        with_for_update_map={
            MaintenanceItem: item,
            MaintenanceAssignment: _assignment(),
        },
    )

    await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=_archive(),
    )

    assert item.assignment_id is None
    assert successor.assignment_id == ASSIGNMENT_ID


@pytest.mark.asyncio
async def test_concurrent_loser_does_not_double_transfer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """并发败者：候选已被胜者占用（带锁查询返回 None）→ **取消配置**，绝不再转一次。

    本用例原名 `test_concurrent_loser_gets_400_when_candidate_taken`（DR-001 的 400 口径）。
    Phase 204 §B 后没有 400 了，但**真正的守卫不变**：败者不能再把同一个配置号搬到别处
    —— 唯一索引 `uq_maintenance_item_assignment` 依然不可能被踩。
    """
    _patch_audit(monkeypatch)
    item = _item(ITEM_ID, assignment_id=ASSIGNMENT_ID)
    assignment = _assignment()
    session = _SuccessorSession(
        [item], successor=None, with_for_update_map={MaintenanceAssignment: assignment}
    )

    class _Exec:
        def all(self) -> list[Any]:
            return []

    async def _execute(_stmt: Any) -> _Exec:
        return _Exec()

    session.execute = _execute  # type: ignore[attr-defined]

    moved = await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=_archive(),
    )

    assert moved is None
    assert item.assignment_id == ASSIGNMENT_ID  # 败者未动配置号（没有第二次转移）
    assert assignment.status == "cancelled"
    # 只发生「取消配置」那一次写入，没有「释放 → 占用」的两段写入
    assert len(session.flushes) == 1
    actions = [d.get("action") for d in _audit_details()]
    assert "assignment_successor_transfer" not in actions
    assert "assignment_cancelled_material_deleted" in actions


# =========================================================================== #
# §10.4 边界：无接棒 400 / 无配置不接棒
# =========================================================================== #
@pytest.mark.asyncio
async def test_transfer_without_successor_cancels_assignment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """找不到 successor → **取消配置并返回 None**（Phase 204 §B，不再 400 阻断）。

    本用例原名 `test_transfer_without_successor_keeps_400_message`（2026-10-13 DR-001
    口径：文案不变、材料不删）。2026-10-23 用户裁决推翻：配置失去承载者时随材料一起
    取消，材料照常删除 —— 否则「唯一一份材料 + 已离职」的档案永远清不掉。
    见 `docs/decisions/DR-015-material-delete-cancels-orphan-assignment.md`。
    """
    _patch_audit(monkeypatch)
    item = _item(ITEM_ID, assignment_id=ASSIGNMENT_ID)
    assignment = _assignment()
    session = _SuccessorSession(
        [item], successor=None, with_for_update_map={MaintenanceAssignment: assignment}
    )

    class _Exec:
        def all(self) -> list[Any]:
            return []

    async def _execute(_stmt: Any) -> _Exec:
        return _Exec()

    session.execute = _execute  # type: ignore[attr-defined]

    moved = await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,
        archive=_archive(),
    )

    assert moved is None
    assert assignment.status == "cancelled"
    assert item.assignment_id == ASSIGNMENT_ID, "材料仍占着配置号（转移分支没走）"
    assert session.flushes, "取消配置必须落一次 flush"
    actions = [d.get("action") for d in _audit_details()]
    assert "assignment_cancelled_material_deleted" in actions


@pytest.mark.asyncio
async def test_transfer_without_assignment_is_noop() -> None:
    """原材料没有 assignment → 直接返回，不查候选、不加锁、不 flush。"""

    class _Boom(_IndexedSession):
        async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
            raise AssertionError("无配置时不该查接棒候选")

    session = _Boom([])
    moved = await aes._transfer_assignment_to_successor(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=_item(ITEM_ID, assignment_id=None),
        archive=_archive(),
    )
    assert moved is None
    assert session.locks == []
    assert session.flushes == []


# =========================================================================== #
# §10.5 源码顺序守卫（矩阵断不出「先后顺序」）
# =========================================================================== #
def test_transfer_source_order_is_contract() -> None:
    """捕获 → 释放 → 释放后 flush → 占用 → 再 flush；且不再回读 `item.assignment_id`。"""
    code = _code_only(aes._transfer_assignment_to_successor)
    assert code.count("int(item.assignment_id)") == 1  # 只允许「捕获」那一次
    i_capture = code.index("assignment_id = int(item.assignment_id)")
    i_release = code.index("source.assignment_id = None")
    i_acquire = code.index("successor.assignment_id = assignment_id")
    i_flush_after = code.index("await session.flush()", i_acquire)
    assert i_capture < i_release < i_acquire < i_flush_after
    # 释放与占用之间必须有一次 flush（唯一键的真空期）
    assert "await session.flush()" in code[i_release:i_acquire]
    # 旧写法（直接赋值 + 无释放）不得回潮
    assert "successor.assignment_id = int(item.assignment_id)" not in code


def test_successor_query_source_has_for_update() -> None:
    """候选查询的 `.with_for_update()` 不得被删（否则并发会抢到同一候选）。"""
    code = _code_only(aes._find_assignment_successor)
    assert ".order_by(MaintenanceItem.id.desc())" in code
    assert ".with_for_update()" in code
