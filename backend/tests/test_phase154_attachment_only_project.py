"""Phase 154 第 2 批 §2：`ATTACHMENT_ONLY`（仅文件）项目档案的下游闭环。

本文件钉住四件事：

1. **成员「确认」不再恒 400**：`mark_member_ready` 把 `form_id IS NULL` 的可见性材料
   纳入 items，并按**文件材料**数判「我这部分搞定了」；
2. **没文件就 400**：文案「请先上传文件材料再确认」；
3. **取消确认对称**：`unconfirm_project_member` 也带 `form_id IS NULL`，否则文件材料
   会永远停在 `ready`；
4. **删文件后成员降级**：`demote_member_ready_without_file` 把「已确认但已无有效文件」
   的成员退回 `pending`（看板不再显示假完成）。

A 通道（`submit_archive`）的**实时校验**只用源码断言钉住 —— 它要跑通需要整套档案 / 成员 /
审核人查询，行为由 `test_phase154_review_freeze.py` 与端到端链路覆盖。
"""

from __future__ import annotations

import inspect
import re
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.sql.elements import BindParameter, BooleanClauseList

from app.core.auth import Principal
from app.core.bootstrap_data import ROLE_PERMISSIONS
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import archive_service
from app.services import maintenance_chain_service as mcs

ARCHIVE_ID = 701
MEMBER_ID = 31
CONTRIBUTOR_ID = 41
OWNER_ID = 9


def _principal(user_id: int = CONTRIBUTOR_ID) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(ROLE_PERMISSIONS["TEACHER"]),
        is_super=False,
        data_scope=DataScope.DEPARTMENT,
    )


def _archive(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "仅文件项目",
        "archive_no": f"PROJ-{ARCHIVE_ID}",
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "archive_mode": "ATTACHMENT_ONLY",
        "status": str(ArchiveStatus.DRAFT),
        "review_kind": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _member(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": MEMBER_ID,
        "archive_id": ARCHIVE_ID,
        "user_id": CONTRIBUTOR_ID,
        "role": "CONTRIBUTOR",
        "status": "draft",
        "assigned_scope": [],
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _file_item(**overrides: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": 9001,
        "archive_id": ARCHIVE_ID,
        "user_id": CONTRIBUTOR_ID,
        "form_id": None,
        "form_instance_id": None,
        "status": "draft",
        "submitted_at": None,
        "title": "新建 Word.docx",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class _Rows(list):
    """`ScalarResult` 的最小替身：`all()` / `first()`（会话桩按实体分派）。"""

    def all(self) -> list[Any]:
        return list(self)

    def first(self) -> Any:
        return self[0] if self else None


class _Session:
    """最小会话桩：`get` / `scalars` / `flush` 就够。

    `scalars()` 按 `Select` 的**首列实体**分派 —— 查 `ArchiveMember` 返回成员，
    其余（`MaintenanceItem` 等）返回 `items`。这样做是为了让
    `demote_member_ready_without_file()` 里的「查成员」与「查材料」共用同一个桩。
    """

    def __init__(self, *, member: Any = None, items: list[Any] | None = None) -> None:
        self.member = member
        self.items = items or []
        self.flushed = 0

    async def get(self, model: Any, pk: Any, **kwargs: Any) -> Any:
        return self.member

    async def scalars(self, *args: Any, **kwargs: Any) -> _Rows:
        from app.models.archive import ArchiveMember

        stmt = args[0] if args else None
        entity = None
        try:
            desc = getattr(stmt, "column_descriptions", None) or []
            if desc:
                entity = desc[0].get("entity")
        except Exception:  # pragma: no cover - 桩的兜底
            entity = None
        if entity is ArchiveMember:
            return _Rows([self.member] if self.member is not None else [])
        return _Rows(self.items)

    async def flush(self) -> None:
        self.flushed += 1


@pytest.fixture(autouse=True)
def _no_audit(monkeypatch: pytest.MonkeyPatch) -> None:
    """审计 / 任务中心推送 / 档案取用一律打桩（本文件只验判定）。"""

    async def fake_project_archive(session: Any, *, principal: Any, archive_id: int) -> Any:
        return _archive()

    async def fake_audit(*args: Any, **kwargs: Any) -> None:
        return None

    def fake_emit(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(mcs, "_project_archive_for_member", fake_project_archive)
    monkeypatch.setattr(mcs, "_project_audit", fake_audit)
    monkeypatch.setattr(mcs, "_emit_task_center", fake_emit)


# --------------------------------------------------------------------------- #
# 1) 计数口径：文件材料（不是旧 archive_member_attachment）
# --------------------------------------------------------------------------- #
def test_member_file_material_counts_query_shape() -> None:
    raw = inspect.getsource(mcs._member_file_material_counts)
    assert "MaintenanceItem.archive_id == int(archive_id)" in raw
    assert "MaintenanceItem.form_id.is_(None)" in raw
    assert 'MaintenanceItem.status != "cancelled"' in raw
    assert "ArchiveFormAttachment.deleted_at.is_(None)" in raw
    # 旧表不再参与统计
    assert "ArchiveMemberAttachment" not in raw


def test_old_member_attachment_channel_is_gone() -> None:
    for name in (
        "_member_attachment_counts",
        "list_member_attachments",
        "upload_member_attachment",
        "delete_member_attachment",
    ):
        assert not hasattr(mcs, name), f"{name} 应已随成员附件通道下线"


# --------------------------------------------------------------------------- #
# 2) 成员「确认」：有文件才放行
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_mark_member_ready_accepts_file_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member = _member()
    item = _file_item()
    session = _Session(member=member, items=[item])

    async def fake_counts(session: Any, *, archive_id: int, member_ids: list[int]) -> dict[int, int]:
        return {int(member.id): 1}

    monkeypatch.setattr(mcs, "_member_file_material_counts", fake_counts)
    result = await mcs.mark_member_ready(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        member_id=MEMBER_ID,
        meta={},
    )
    assert result["status"] == "ready"
    assert member.status == "ready"
    assert item.status == "ready"
    assert session.flushed >= 1


@pytest.mark.asyncio
async def test_mark_member_ready_without_file_is_400(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member = _member()
    session = _Session(member=member, items=[_file_item()])

    async def fake_counts(session: Any, *, archive_id: int, member_ids: list[int]) -> dict[int, int]:
        return {}

    monkeypatch.setattr(mcs, "_member_file_material_counts", fake_counts)
    with pytest.raises(BusinessError) as exc:
        await mcs.mark_member_ready(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            member_id=MEMBER_ID,
            meta={},
        )
    assert exc.value.code == ErrorCode.INVALID_PARAMETER
    assert "请先上传文件材料再确认" in str(exc.value)
    assert member.status == "draft"


@pytest.mark.asyncio
async def test_mark_member_ready_no_items_is_400() -> None:
    """名下**一条材料都没有** → 提示找负责人，不再报「附件模式请先上传附件」。"""
    session = _Session(member=_member(), items=[])
    with pytest.raises(BusinessError) as exc:
        await mcs.mark_member_ready(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            member_id=MEMBER_ID,
            meta={},
        )
    assert "该成员名下没有可维护的材料" in str(exc.value)


@pytest.mark.asyncio
async def test_mark_member_ready_includes_null_form_item() -> None:
    """`items` 查询必须带 `form_id IS NULL`（旧查询只按 assigned_scope 取表 → 永远取不到）。"""
    raw = inspect.getsource(mcs.mark_member_ready)
    assert "MaintenanceItem.form_id.is_(None)" in raw


# --------------------------------------------------------------------------- #
# 3) 取消确认对称
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_unconfirm_reverts_file_material_items() -> None:
    member = _member(status="ready")
    item = _file_item(status="ready")
    session = _Session(member=member, items=[item])
    result = await mcs.unconfirm_project_member(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        member_id=MEMBER_ID,
        meta={},
    )
    assert result["status"] == "draft"
    assert item.status == "draft"
    assert item.submitted_at is None


def test_unconfirm_query_includes_null_form_item() -> None:
    raw = inspect.getsource(mcs.unconfirm_project_member)
    assert "MaintenanceItem.form_id.is_(None)" in raw


# --------------------------------------------------------------------------- #
# 3.5) 已作废材料不能被「确认」复活（Phase 154 收口）
# --------------------------------------------------------------------------- #
#: 内存里的「数据库」——只实现 `MaintenanceItem` 的最小子集：
#: `where()` 收下比较表达式，取回时按列名求值。用来在**没有 PostgreSQL** 的情况下
#: 真实验证 `mark_member_ready` 的 WHERE 子句（桩不筛行，等于没测）。
_IDENTIFIER = re.compile(r"MaintenanceItem\.(\w+)")


def _eval_clause(clause: Any, item: Any) -> bool:
    from sqlalchemy.sql import operators
    from sqlalchemy.sql.elements import Null

    if isinstance(clause, BooleanClauseList):
        values = [_eval_clause(c, item) for c in clause.clauses]
        return any(values) if clause.operator is operators.or_ else all(values)

    left = clause.left
    right = clause.right
    column = getattr(left, "name", None) or _IDENTIFIER.findall(str(left))[0]
    actual = getattr(item, column)
    op = clause.operator

    if isinstance(right, BindParameter):
        expected = right.value
        if op is operators.eq:
            return bool(actual == expected)
        if op is operators.ne:
            return bool(actual != expected)
        if op is operators.in_op:
            return bool(actual in list(expected))
        if op is operators.not_in_op:
            return bool(actual not in list(expected))
    if isinstance(right, Null):
        # `col IS NULL` / `col IS NOT NULL`（`form_id.is_(None)` 落在这一支）
        if op is operators.is_:
            return actual is None
        if op is operators.is_not:
            return actual is not None
    raise AssertionError(f"桩不认识的子句：{clause!r}")


def _clause_columns(stmt: Any) -> list[str]:
    """`where()` 里出现的列名（桩 `_eval_clause` 已按名求值，这里给出可读清单）。"""
    return [getattr(c.left, "name", "") for c in stmt._where_criteria]


class _FilteringItemSession(_Session):
    """按真实 WHERE 子句筛行 —— 钉「cancelled 不能复活」必须让查询真的生效。"""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.queries: list[Any] = []

    async def scalars(self, *args: Any, **kwargs: Any) -> _Rows:
        from app.models.archive import ArchiveMember

        stmt = args[0] if args else None
        if stmt is not None and stmt.column_descriptions[0].get("entity") is ArchiveMember:
            return await super().scalars(*args, **kwargs)
        self.queries.append(stmt)
        clauses = list(stmt._where_criteria)
        return _Rows([i for i in self.items if all(_eval_clause(c, i) for c in clauses)])


@pytest.mark.asyncio
async def test_mark_member_ready_does_not_revive_cancelled_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """成员名下「1 条 cancelled + 1 条有效文件」→ 确认后 cancelled 仍是 cancelled。"""
    member = _member()
    cancelled = _file_item(id=9002, status="cancelled", title="已作废的截图.png")
    valid = _file_item(id=9003, status="draft", title="有效材料.docx")
    session = _FilteringItemSession(member=member, items=[cancelled, valid])

    async def fake_counts(session: Any, *, archive_id: int, member_ids: list[int]) -> dict[int, int]:
        return {int(member.id): 1}

    monkeypatch.setattr(mcs, "_member_file_material_counts", fake_counts)
    result = await mcs.mark_member_ready(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        member_id=MEMBER_ID,
        meta={},
    )
    assert cancelled.status == "cancelled", "已作废材料被 mark_member_ready 复活了"
    assert cancelled.submitted_at is None
    assert valid.status == "ready"
    assert result["status"] == "ready"
    assert result["item_count"] == 1, "item_count 不应把已作废材料算进去"


@pytest.mark.asyncio
async def test_unconfirm_does_not_touch_cancelled_item() -> None:
    """取消确认同样只退回 `ready` 的行；已作废材料原样不动。"""
    member = _member(status="ready")
    cancelled = _file_item(id=9002, status="cancelled")
    ready_item = _file_item(id=9003, status="ready")
    session = _FilteringItemSession(member=member, items=[cancelled, ready_item])
    result = await mcs.unconfirm_project_member(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        member_id=MEMBER_ID,
        meta={},
    )
    assert cancelled.status == "cancelled"
    assert ready_item.status == "draft"
    assert result["item_count"] == 1


def test_both_member_queries_exclude_cancelled() -> None:
    """源码口径的双保险：两条对称查询都必须写 `status != "cancelled"`。"""
    for fn in (mcs.mark_member_ready, mcs.unconfirm_project_member):
        raw = inspect.getsource(fn)
        assert 'MaintenanceItem.status != "cancelled"' in raw, f"{fn.__name__} 没排除已作废材料"


# --------------------------------------------------------------------------- #
# 4) 删文件后成员降级
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_demote_member_when_no_file_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member = _member(status="ready")
    session = _Session(member=member)

    async def fake_counts(session: Any, *, archive_id: int, member_ids: list[int]) -> dict[int, int]:
        return {}

    monkeypatch.setattr(mcs, "_member_file_material_counts", fake_counts)
    result = await mcs.demote_member_ready_without_file(
        session,  # type: ignore[arg-type]
        archive_id=ARCHIVE_ID,
        user_id=CONTRIBUTOR_ID,
    )
    assert result["demoted"] is True
    assert member.status == "pending"


@pytest.mark.asyncio
async def test_demote_keeps_ready_when_file_still_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    member = _member(status="ready")
    session = _Session(member=member)

    async def fake_counts(session: Any, *, archive_id: int, member_ids: list[int]) -> dict[int, int]:
        return {int(member.id): 1}

    monkeypatch.setattr(mcs, "_member_file_material_counts", fake_counts)
    result = await mcs.demote_member_ready_without_file(
        session,  # type: ignore[arg-type]
        archive_id=ARCHIVE_ID,
        user_id=CONTRIBUTOR_ID,
    )
    assert result["demoted"] is False
    assert member.status == "ready"


@pytest.mark.asyncio
async def test_demote_ignores_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """负责人不在「确认」体系里 —— 查不到 CONTRIBUTOR 成员就什么都不做。"""
    session = _Session(member=None)
    result = await mcs.demote_member_ready_without_file(
        session,  # type: ignore[arg-type]
        archive_id=ARCHIVE_ID,
        user_id=OWNER_ID,
    )
    assert result["demoted"] is False


def test_delete_material_wires_demote_only_for_file_materials() -> None:
    from app.services import archive_entry_service as aes

    raw = inspect.getsource(aes._sync_member_ready_after_file_loss)
    assert '!= "ATTACHMENT_ONLY"' in raw
    assert "demote_member_ready_without_file" in raw

    caller = inspect.getsource(aes.delete_maintenance_material)
    assert "_sync_member_ready_after_file_loss(" in caller
    # 两条路径（真删 / 登记待删）都要降级
    assert caller.count("_sync_member_ready_after_file_loss(") == 2


# --------------------------------------------------------------------------- #
# 5) A 通道实时校验（源码口径）
# --------------------------------------------------------------------------- #
def test_submit_archive_rechecks_file_materials() -> None:
    raw = inspect.getsource(archive_service.submit_archive)
    assert "_member_file_material_counts" in raw
    assert "ATTACHMENT_ONLY" in raw
    assert "尚未上传文件材料" in raw
