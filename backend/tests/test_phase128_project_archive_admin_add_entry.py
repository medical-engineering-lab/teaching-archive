"""Phase 128：**管理员可为已归档的项目档案补材料**（2026-10-16 用户裁决）。

口径（见 `docs/decisions/DR-007-admin-add-material-on-archived-archive.md` §适用范围）：

- `can_add_entry`（**唯一真源**）的**项目档案**分支：「已归档」**不再对管理员关闭** ——
  与维护档案同款（Phase 126 §1.1）。管理员 = `maintenance:configure|override` 本范围 / 超管。
- **两条不变**（与维护档案同款）：
  · `void` 对**所有人**锁死；
  · `lifecycle_status != 'active'`（维护已结束）在**管理员判据之前** —— 管理员也不能绕过。
- **项目成员（非管理员）+ 已归档 → 仍 `False`**（只读，补材料走「归档后修改申请」）。

⚠️ 本批**部分推翻** Phase 88 §2.3「项目归档是真归档锁」里"连管理员也不行"那半。
同族的 `test_phase64_maintenance_archive.py::test_ensure_project_archive_is_read_only`
的 `can_add_entry` 断言已随之翻转 —— 但该用例**其余断言全部保留**，它们证明的是
「ensure 只读返回 / **不自动建档**」（与「能否加材料」是两回事）。

本机没有 PostgreSQL，全部用打桩 session + monkeypatch 验证服务层口径；pytest-asyncio 严格模式。
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.services import archive_entry_service as aes

ARCHIVE_ID = 528
OWNER_ID = 9

SELF_EDIT = ("maintenance:self:edit",)
CONFIGURE = ("maintenance:configure",)
OVERRIDE = ("maintenance:override",)


class _NullSession:
    """项目档案分支在**管理员**路径上不用 session；成员路径由 monkeypatch 接管。"""

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = SELF_EDIT,
    is_super: bool = False,
    college_id: int | None = 1,
    department_id: int | None = 3,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=college_id,
        department_id=department_id,
        permissions=frozenset(permissions),
        is_super=is_super,
    )


def _super() -> Principal:
    return _principal(user_id=1, permissions=(), is_super=True)


def _college_admin() -> Principal:
    return _principal(user_id=88, permissions=OVERRIDE, college_id=1)


def _dept_admin() -> Principal:
    return _principal(user_id=77, permissions=CONFIGURE, department_id=3)


def _member() -> Principal:
    """项目**成员**（协作人）：只有 `maintenance:self:edit`，**不是**管理员。"""
    return _principal(user_id=OWNER_ID, permissions=SELF_EDIT)


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "正常流程项目档案 2027 软件教研室",
        "archive_no": f"P-OBJ-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2027,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": str(ArchiveStatus.ARCHIVED),
        "series_key": None,
        "lifecycle_status": "active",
    }
    values.update(overrides)
    return Archive(**values)


def _stub_member(monkeypatch: pytest.MonkeyPatch, *, is_member: bool) -> dict[str, int]:
    calls = {"n": 0}

    async def fake_is_member(session: Any, principal: Principal, archive: Any) -> bool:  # noqa: ARG001
        calls["n"] += 1
        return is_member

    monkeypatch.setattr(aes, "is_archive_member", fake_is_member)
    return calls


# --------------------------------------------------------------------------- #
# a) 已归档项目档案 + 三种管理员 → True（本批的核心）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_archived_project_allows_all_admin_kinds() -> None:
    """Phase 195：已归档项目档案恢复给本组织管理员新增材料。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    session = _NullSession()

    assert await aes.can_add_entry(session, _super(), archive) is True
    assert await aes.can_add_entry(session, _college_admin(), archive) is True
    assert await aes.can_add_entry(session, _dept_admin(), archive) is True


# --------------------------------------------------------------------------- #
# b) ⚠️ 反向保护：**项目成员 + 已归档 → 仍 False**
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_archived_project_still_denies_member(monkeypatch: pytest.MonkeyPatch) -> None:
    """项目成员（非管理员）+ 已归档 → **仍只读**；且**不该去查成员表**（在闸门处就短路）。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    calls = _stub_member(monkeypatch, is_member=True)

    assert await aes.can_add_entry(_NullSession(), _member(), archive) is False
    assert calls["n"] == 0, "已归档的项目成员应在状态闸处短路，不必查 archive_member"


# --------------------------------------------------------------------------- #
# c) `void` 对所有人锁死（含管理员）
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_void_project_denies_everyone() -> None:
    """已作废项目档案 → **连超管也拒**（与维护档案同款：作废不是"可补材料"的档）。"""
    archive = _archive(status=str(ArchiveStatus.VOID))
    session = _NullSession()

    assert await aes.can_add_entry(session, _super(), archive) is False
    assert await aes.can_add_entry(session, _college_admin(), archive) is False
    assert await aes.can_add_entry(session, _dept_admin(), archive) is False


# --------------------------------------------------------------------------- #
# d) `lifecycle_status != active` 仍在管理员之前
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_closed_lifecycle_denies_admin() -> None:
    """维护已结束（`lifecycle_status=closed`）→ 管理员也拒（生命周期闸仍**先于**管理员判据）。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED), lifecycle_status="closed")

    assert await aes.can_add_entry(_NullSession(), _super(), archive) is False
    assert await aes.can_add_entry(_NullSession(), _college_admin(), archive) is False


# --------------------------------------------------------------------------- #
# e) 未归档不回归：项目成员 + draft → True
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_draft_project_still_allows_member(monkeypatch: pytest.MonkeyPatch) -> None:
    """项目成员 + `draft`（未归档）→ True —— Phase 88 §2.3 的原行为不回归。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    calls = _stub_member(monkeypatch, is_member=True)

    assert await aes.can_add_entry(_NullSession(), _member(), archive) is True
    assert calls["n"] == 1, "未归档的项目成员应走到成员判据"


@pytest.mark.asyncio
async def test_draft_project_denies_non_member(monkeypatch: pytest.MonkeyPatch) -> None:
    """非成员 + draft → False（原行为不回归）。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    _stub_member(monkeypatch, is_member=False)

    assert await aes.can_add_entry(_NullSession(), _member(), archive) is False


# --------------------------------------------------------------------------- #
# f) 源码契约：项目档案分支里，`ARCHIVED` 判据必须在**管理员判据之后**
# --------------------------------------------------------------------------- #
def test_source_contract_archived_admin_gate_is_explicit() -> None:
    """项目档案：归档态管理员显式放行；未归档仍只认项目成员。"""
    src = inspect.getsource(aes.can_add_entry)
    archived_branch = src.split("if status == str(ArchiveStatus.ARCHIVED):", 1)[1].split(
        "# 未归档仍维持", 1
    )[0]
    member_branch = src.split("if is_project_archive(archive):", 1)[1].split(
        "if not is_maintenance_archive", 1
    )[0]
    assert "can_administer_maintenance(principal, archive)" in archived_branch
    assert "is_archive_member" in member_branch
