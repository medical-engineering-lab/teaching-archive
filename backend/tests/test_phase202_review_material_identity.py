"""Phase 202：审核材料 DTO 的材料身份字段（后端）。

对应方案 `docs/phase202-review-deleted-material-identification.md` §七。

背景：一份档案里两名成员各交了一份**同一张表**（S7-7），两份材料的 `title` 都为空，
前端回落到 `form_name` ⇒ 审核弹窗出现两行一模一样的「[删除] 现代教育技术开发应用情况」，
审核人无法确认删的是谁的哪一份。DTO 因此补：

- `entry_no` / `owner_user_id` / `owner_name` / `owner_role` / `prev_status`；
- `material_display_name` —— **后端统一生成**，`form_name` 故意不在兜底层级里。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.models.form import ArchiveForm, ArchiveFormAttachment
from app.models.maintenance import MaintenanceItem
from app.services import archive_entry_service, archive_service
from app.services.archive_entry_service import (
    list_review_materials,
    review_material_display_name,
    review_material_identity,
)


def _item(**over: Any) -> SimpleNamespace:
    base = dict(
        id=101,
        title=None,
        entry_no=None,
        prev_status=None,
        user_id=6,
        form_id=75,
        form_instance_id=456,
        status="finalized",
        amend_round_id=None,
    )
    base.update(over)
    return SimpleNamespace(**base)


def _role(code: str) -> SimpleNamespace:
    return SimpleNamespace(code=code)


# --------------------------------------------------------------- §4.1 展示名


def test_display_name_prefers_title() -> None:
    item = _item(title="同行专家评价统计表-王海峰", entry_no="12314-20261023-1537")
    assert (
        review_material_display_name(item, material_id=101)
        == "同行专家评价统计表-王海峰"
    )


def test_display_name_falls_back_to_entry_no_when_title_blank() -> None:
    """`title` 为空 → 用**材料编号**（不是表单名）。"""
    item = _item(title="   ", entry_no="T-1005-20261022-1950")
    assert review_material_display_name(item, material_id=101) == "T-1005-20261022-1950"


def test_display_name_last_resort_is_unnamed_id() -> None:
    """两者都空 → `未命名材料 #id`；**绝不**回落到 `form_name`。"""
    assert review_material_display_name(_item(), material_id=9801) == "未命名材料 #9801"


def test_display_name_never_reads_form_name() -> None:
    """给 item 挂上 `form_name` 也不影响展示名（它不是兜底层级）。"""
    item = _item(form_name="现代教育技术开发应用情况", form_instance_id=1)
    assert review_material_display_name(item, material_id=7) == "未命名材料 #7"


# --------------------------------------------------------------- §4.1 身份字段


def test_identity_resolves_owner_name_and_primary_role() -> None:
    data = review_material_identity(
        _item(user_id=6, entry_no="T-1005-20261022-1950"),
        change_type="DELETED",
        owner_labels={6: ("wanghf", "王海峰")},
        owner_roles={6: [_role("TEACHER"), _role("DEPARTMENT_ADMIN")]},
    )
    assert data["entry_no"] == "T-1005-20261022-1950"
    assert data["owner_user_id"] == 6
    assert data["owner_name"] == "王海峰"
    # 多角色取权级最高（教研 > 教师）
    assert data["owner_role"] == "DEPARTMENT_ADMIN"


def test_identity_falls_back_to_username_when_real_name_missing() -> None:
    data = review_material_identity(
        _item(user_id=8),
        change_type="MODIFIED",
        owner_labels={8: ("chenzg", None)},
        owner_roles={},
    )
    assert data["owner_name"] == "chenzg"
    assert data["owner_role"] is None


def test_identity_survives_unknown_owner() -> None:
    """查不到用户（老数据 / 已删用户）不能报错，字段降级为 `None`。"""
    data = review_material_identity(
        _item(user_id=999), change_type="ADDED", owner_labels={}, owner_roles={}
    )
    assert data["owner_user_id"] == 999
    assert data["owner_name"] is None
    assert data["owner_role"] is None


def test_identity_without_owner_user_id() -> None:
    data = review_material_identity(
        _item(user_id=None), change_type="UNCHANGED", owner_labels={}, owner_roles={}
    )
    assert data["owner_user_id"] is None
    assert data["owner_name"] is None
    assert data["owner_role"] is None


@pytest.mark.parametrize(
    ("change_type", "prev_status", "expected"),
    [
        ("DELETED", "finalized", "finalized"),
        ("DELETED", "draft", "draft"),
        # 非删除行不给 prev_status（给出来只会误导审核人）—— 即便行上确实带了值
        ("MODIFIED", "finalized", None),
        ("ADDED", "finalized", None),
        ("MODIFIED", None, None),
        ("ADDED", None, None),
        ("UNCHANGED", None, None),
    ],
)
def test_identity_prev_status_only_for_deleted(
    change_type: str, prev_status: str | None, expected: str | None
) -> None:
    data = review_material_identity(
        _item(prev_status=prev_status),
        change_type=change_type,
        owner_labels={},
        owner_roles={},
    )
    assert data["prev_status"] == expected


# ------------------------------------------------------- §4.2 / §七：落地装配


class _Rows:
    """`session.execute(...)` / `session.scalars(...)` 的最小返回值。"""

    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalars(self) -> _Rows:
        return self


class _FakeSession:
    """只认 `list_review_materials` 真正会发的 4 类查询；其它一律炸 —— 顺便守 N+1。"""

    def __init__(
        self,
        *,
        items: list[Any],
        forms: list[Any] | None = None,
        revisions: list[Any] | None = None,
        attachments: list[Any] | None = None,
    ) -> None:
        self.items = items
        self.forms = forms or []
        self.revisions = revisions or []
        self.attachments = attachments or []
        self.execute_calls = 0

    async def execute(self, stmt: Any) -> _Rows:
        self.execute_calls += 1
        descs = stmt.column_descriptions
        expr = descs[0].get("expr")
        if expr is MaintenanceItem:
            return _Rows(self.items)
        if len(descs) == 3:  # 每材料最后一条 revision 的聚合查询
            return _Rows(self.revisions)
        raise AssertionError(f"非预期查询（可能是新加的 N+1）：{stmt}")

    async def scalars(self, stmt: Any) -> _Rows:
        descs = stmt.column_descriptions
        expr = descs[0].get("expr")
        if expr is ArchiveForm:
            return _Rows(self.forms)
        if expr is ArchiveFormAttachment:
            return _Rows(self.attachments)
        raise AssertionError(f"非预期查询（可能是新加的 N+1）：{stmt}")


@pytest.fixture()
def _patched(monkeypatch: pytest.MonkeyPatch):
    """打桩权限校验 + 用户标签批量查询（并统计调用次数）。"""
    calls: dict[str, list[list[int]]] = {"labels": [], "roles": []}

    async def fake_ensure(session, *, principal, archive_id):  # noqa: ANN001, ARG001
        return SimpleNamespace(id=archive_id, review_kind=None)

    async def fake_labels(session, user_ids):  # noqa: ANN001, ARG001
        calls["labels"].append(list(user_ids))
        return {6: ("wanghf", "王海峰"), 7: ("chenzg", "陈志郭")}

    async def fake_roles(session, user_ids):  # noqa: ANN001, ARG001
        calls["roles"].append(list(user_ids))
        return {6: [_role("TEACHER")], 7: [_role("TEACHER")]}

    monkeypatch.setattr(archive_service, "ensure_can_view_archive", fake_ensure)
    monkeypatch.setattr(
        archive_entry_service.user_repository, "user_labels", fake_labels, raising=True
    )
    monkeypatch.setattr(
        archive_entry_service.user_repository, "roles_for_users", fake_roles, raising=True
    )
    return calls


@pytest.mark.asyncio
async def test_same_form_two_materials_are_not_merged(_patched) -> None:
    """同一张表的两份材料 → 两行，各自带自己的编号 / 归属人（§12.7.1）。"""
    items = [
        _item(id=101, entry_no="T-1005-20261022-1950", user_id=7),
        _item(id=102, entry_no="1234567890-20261022-1950", user_id=6),
    ]
    forms = [SimpleNamespace(id=75, display_no="S7-7", name="现代教育技术开发应用情况")]
    session = _FakeSession(items=items, forms=forms)

    rows = await list_review_materials(session, principal=SimpleNamespace(), archive_id=5)

    assert len(rows) == 2
    assert [r["material_id"] for r in rows] == [101, 102]
    assert [r["entry_no"] for r in rows] == [
        "T-1005-20261022-1950",
        "1234567890-20261022-1950",
    ]
    assert [r["owner_name"] for r in rows] == ["陈志郭", "王海峰"]
    # 展示名 = 材料编号，**不是**表单名（这正是本次修复的核心）
    assert [r["material_display_name"] for r in rows] == [
        "T-1005-20261022-1950",
        "1234567890-20261022-1950",
    ]
    for row in rows:
        assert row["form_no"] == "S7-7"
        assert row["form_name"] == "现代教育技术开发应用情况"


@pytest.mark.asyncio
async def test_owner_lookup_is_batched_once(_patched) -> None:
    """3 份材料 → 用户标签 / 角色**各只查一次**，且一次带全部 owner id（§4.2 禁 N+1）。"""
    items = [_item(id=i, user_id=uid) for i, uid in ((1, 6), (2, 7), (3, 6))]
    session = _FakeSession(items=items)

    await list_review_materials(session, principal=SimpleNamespace(), archive_id=5)

    assert _patched["labels"] == [[6, 7]]
    assert _patched["roles"] == [[6, 7]]


@pytest.mark.asyncio
async def test_no_owner_lookup_when_items_have_no_owner(_patched) -> None:
    """一条材料的 user_id 都没有 → 不白发一次空查询。"""
    session = _FakeSession(items=[_item(user_id=None)])

    rows = await list_review_materials(session, principal=SimpleNamespace(), archive_id=5)

    assert _patched["labels"] == []
    assert _patched["roles"] == []
    assert rows[0]["owner_user_id"] is None


@pytest.mark.asyncio
async def test_added_and_modified_rows_also_carry_identity(_patched) -> None:
    """新增 / 修改行同样下发 entry_no / owner（§七.5：口径一致）。"""
    items = [_item(id=201, entry_no="T-2001-20261020-1000", user_id=6, status="draft")]
    session = _FakeSession(items=items)

    rows = await list_review_materials(session, principal=SimpleNamespace(), archive_id=5)

    row = rows[0]
    assert row["change_type"] == "UNCHANGED"  # 非「归档后修改」轮次
    assert row["entry_no"] == "T-2001-20261020-1000"
    assert row["owner_user_id"] == 6
    assert row["owner_name"] == "王海峰"
    assert row["material_display_name"] == "T-2001-20261020-1000"


@pytest.mark.asyncio
async def test_delete_review_returns_no_materials(_patched, monkeypatch) -> None:
    """删除申请（整个档案）仍返回空列表 —— 本次改动不动这条口径。"""

    async def fake_ensure(session, *, principal, archive_id):  # noqa: ANN001, ARG001
        return SimpleNamespace(id=archive_id, review_kind="ARCHIVE_DELETE")

    monkeypatch.setattr(archive_service, "ensure_can_view_archive", fake_ensure)
    session = _FakeSession(items=[_item()])

    assert await list_review_materials(session, principal=SimpleNamespace(), archive_id=5) == []
