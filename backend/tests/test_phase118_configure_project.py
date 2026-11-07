# -*- coding: utf-8 -*-
"""Phase 118 · 覆盖率盲区：`maintenance_chain_service.configure_project` 的入口分支。

**本批只加测试，不改实现**（见 `docs/phase118-backend-coverage-closure.md` §4）。

为什么先写这几条：`configure_project` 434 行、`maintenance_chain_service.py` 是**全后端最大盲区**
（缺 1610 语句）。它的**入口守卫链**是最便宜的一段 —— 不需要数据库、不需要真 session，
只要把 `_get_project_archive` 换掉即可覆盖到「状态闸门 / 负责人必填 / 取档案三闸门」。
中段（逐表逐人分配 / 主题范围校验）留在后续批次。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import maintenance_chain_service as mcs

ARCHIVE_ID = 7001
OWNER_ID = 21
COLLEGE = 1
DEPARTMENT = 3
CONFIGURE = ("maintenance:configure",)


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = CONFIGURE,
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        permissions=frozenset(permissions),
        data_scope=DataScope.DEPARTMENT,
        is_super=is_super,
    )


def _archive(
    *,
    status: str = str(ArchiveStatus.DRAFT),
    archive_type: str = str(ArchiveType.PROJECT),
    deleted_at: Any = None,
    archive_mode: str | None = "FORM_ONLY",
    year: int = 2026,
) -> SimpleNamespace:
    # `year` 必须给：中段 `year = int(getattr(payload, "year", 0) or archive.year)`
    # 在 payload 无 year 时回退读 `archive.year`，为 None 会 `int(None)` 崩。
    return SimpleNamespace(
        id=ARCHIVE_ID,
        status=status,
        archive_type=archive_type,
        deleted_at=deleted_at,
        year=year,
        archive_mode=archive_mode,
        responsible_user_id=None,
        project_id=None,
        category_id=None,
    )


class _Session:
    """只够跑到「入口守卫」的最小桩：`get` 给档案，`scalar` 给成员行。"""

    def __init__(self, *, archive: Any = None, member: Any = None) -> None:
        self._archive = archive
        self._member = member

    async def get(self, model: Any, pk: Any, **kwargs: Any) -> Any:  # noqa: ARG002
        return self._archive

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._member


def _patch_archive(monkeypatch: pytest.MonkeyPatch, archive: Any) -> None:
    async def fake_get(session: Any, *, principal: Any, archive_id: int) -> Any:  # noqa: ARG001
        return archive

    monkeypatch.setattr(mcs, "_get_project_archive", fake_get)


# =========================================================================== #
# §1 状态闸门（configure_project 的第一道守卫，:5823）
# =========================================================================== #
@pytest.mark.parametrize(
    "status",
    [str(ArchiveStatus.SUBMITTED), str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.REJECTED)],
)
@pytest.mark.asyncio
async def test_configure_project_rejects_non_editable_status(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """已提交 / 已归档 / 已退回 → **400**（文案回显当前状态 + 出口）。"""
    _patch_archive(monkeypatch, _archive(status=status))

    with pytest.raises(BusinessError) as exc:
        await mcs.configure_project(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            payload=SimpleNamespace(),
            meta={},
        )

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert status in exc.value.message
    assert "不再允许改配置" in exc.value.message


@pytest.mark.asyncio
async def test_configure_project_allows_draft_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """草稿态**不**走状态闸门 —— 缺负责人时才报「请先指定项目负责人」（证明上个用例拦的是状态，不是别的）。"""
    _patch_archive(monkeypatch, _archive(status=str(ArchiveStatus.DRAFT)))

    with pytest.raises(BusinessError) as exc:
        await mcs.configure_project(
            _Session(member=None),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            payload=SimpleNamespace(),
            meta={},
        )

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "请先指定项目负责人" in exc.value.message


# =========================================================================== #
# §2 负责人必填（:5843-5849）
# =========================================================================== #
@pytest.mark.asyncio
async def test_configure_project_requires_owner_when_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """payload 未给负责人 + 档案当前没有 OWNER 行 → 400「请先指定项目负责人」。"""
    _patch_archive(monkeypatch, _archive())
    payload = SimpleNamespace(owner_user_id=None, member_ids=[], form_items=[])

    with pytest.raises(BusinessError) as exc:
        await mcs.configure_project(
            _Session(member=None),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            payload=payload,
            meta={},
        )

    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "请先指定项目负责人" in exc.value.message


@pytest.mark.asyncio
async def test_configure_project_falls_back_to_existing_owner_member(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """payload 未给负责人，但档案**已有** OWNER 行 → 沿用该行（不再报错）。

    走到「模式写回」即证明它越过了负责人闸门 —— 用 `archive.archive_mode` 作观测点。
    """
    archive = _archive()
    _patch_archive(monkeypatch, archive)
    payload = SimpleNamespace(owner_user_id=None, member_ids=[], form_items=[])
    session = _Session(member=SimpleNamespace(user_id=OWNER_ID))

    with pytest.raises(BusinessError) as exc:
        await mcs.configure_project(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            payload=payload,
            meta={},
        )

    # 越过了「请先指定项目负责人」；在后续某处失败（本用例只钉「负责人闸门已通过」）
    assert "请先指定项目负责人" not in exc.value.message
    assert archive.archive_mode == "FORM_ONLY"


# =========================================================================== #
# §3 取档案三闸门（_get_project_archive，:5712）
# =========================================================================== #
@pytest.mark.asyncio
async def test_get_project_archive_not_found() -> None:
    with pytest.raises(BusinessError) as exc:
        await mcs._get_project_archive(  # noqa: SLF001
            _Session(archive=None),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
        )
    assert "项目档案不存在" in exc.value.message


@pytest.mark.asyncio
async def test_get_project_archive_rejects_non_project_type() -> None:
    """维护档案走这个函数 → 400「该档案不是项目档案」。"""
    archive = _archive(archive_type=str(ArchiveType.MAINTENANCE))
    with pytest.raises(BusinessError) as exc:
        await mcs._get_project_archive(  # noqa: SLF001
            _Session(archive=archive),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "不是项目档案" in exc.value.message


@pytest.mark.asyncio
async def test_get_project_archive_requires_owner_or_admin() -> None:
    """既不是超管、也没有 admin 权限、且不是 OWNER 成员 → **403**。"""
    archive = _archive()
    with pytest.raises(BusinessError) as exc:
        await mcs._get_project_archive(  # noqa: SLF001
            _Session(archive=archive, member=None),  # type: ignore[arg-type]
            principal=_principal(permissions=()),
            archive_id=ARCHIVE_ID,
        )
    assert "只有项目负责人" in exc.value.message


@pytest.mark.asyncio
async def test_get_project_archive_admin_bypasses_member_check() -> None:
    """持有 `maintenance:configure` → 直接放行，**不查**成员表。"""
    archive = _archive()
    got = await mcs._get_project_archive(  # noqa: SLF001
        _Session(archive=archive, member=None),  # type: ignore[arg-type]
        principal=_principal(permissions=CONFIGURE),
        archive_id=ARCHIVE_ID,
    )
    assert got is archive
