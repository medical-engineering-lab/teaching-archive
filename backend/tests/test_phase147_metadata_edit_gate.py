"""Phase 147 §2（2026-10-17 用户裁决 B2）：档案**元数据**编辑权收紧。

裁决原文：「档案元数据（名称 / 编号 / 学年 / 负责人 / 说明）**只有管理员或被授权人能改** ——
教师（含本人负责的档）一律**只读**」。

两条闸门**同源**（都调 `archive_service._can_edit_metadata`）：

1. 能力位 `can_edit_metadata`（前端据此决定「编辑信息」入口 / 只读态）；
2. 服务层 `update_archive()` —— 教师即使绕过 UI 直接打 API，也必须 **403**。

本机无 PostgreSQL：全部打桩（`_get_archive` / `_context_for` / `_config` / `_audit` /
`_emit_archives` / `_to_detail` / `_recalc_for_task_item`），pytest-asyncio 严格模式逐个标记。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import AccessLevel, ArchiveStatus, ArchiveType, DataScope
from app.schemas.archives import ArchiveUpdate
from app.services import archive_service
from app.services.archive_service import ArchiveAccessContext

ARCHIVE_ID = 690
OWNER_ID = 9
OTHER_ID = 12
COLLEGE_ID = 1
DEPT_ID = 3


class _Session:
    """最小 session：`update_archive` 只用到 `flush()`，其余一律不该被调到。"""

    async def flush(self) -> None:
        return None

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本用例不应真的查库")

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本用例不应真的查库")


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = ("archive:update",),
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
    college_id: int | None = COLLEGE_ID,
    department_id: int | None = DEPT_ID,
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


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "教学活动归档",
        "archive_no": f"P-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": COLLEGE_ID,
        "department_id": DEPT_ID,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": str(ArchiveStatus.DRAFT),
    }
    values.update(overrides)
    return Archive(**values)


def _ctx(archive: Archive, *, grant_level: str | None = None) -> ArchiveAccessContext:
    return ArchiveAccessContext(
        college_id=int(archive.college_id),
        department_id=int(archive.department_id),
        uploader_id=int(archive.uploader_id),
        responsible_user_id=int(archive.responsible_user_id),
        status=str(getattr(archive.status, "value", archive.status)),
        grant_level=grant_level,
    )


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    archive: Archive,
    ctx: ArchiveAccessContext,
    *,
    audit_calls: list[dict[str, Any]] | None = None,
) -> None:
    """把 `update_archive` 的外部依赖全部打桩，只留**闸门**与字段写回是真代码。

    `audit_calls` 非空时把审计入参记下来（用来钉「留痕 = 既有 UPDATE 审计的 fields」）。
    """

    async def _get_archive(session: Any, archive_id: int) -> Any:  # noqa: ARG001
        return archive

    async def _context_for(session: Any, principal: Any, arch: Any) -> Any:  # noqa: ARG001
        return ctx

    async def _config(session: Any) -> dict[str, Any]:  # noqa: ARG001
        return {}

    async def _nothing(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        return None

    async def _audit(session: Any, principal: Any, operation: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        if audit_calls is not None:
            audit_calls.append({"operation": operation, **kwargs})
        return None

    async def _false(*args: Any, **kwargs: Any) -> bool:  # noqa: ARG001
        return False

    async def _detail(session: Any, arch: Any) -> Any:  # noqa: ARG001
        return SimpleNamespace(id=int(arch.id), name=arch.name)

    monkeypatch.setattr(archive_service, "_get_archive", _get_archive)
    monkeypatch.setattr(archive_service, "_context_for", _context_for)
    monkeypatch.setattr(archive_service, "_config", _config)
    monkeypatch.setattr(archive_service, "_recalc_for_task_item", _false)
    monkeypatch.setattr(archive_service, "_audit", _audit)
    monkeypatch.setattr(archive_service, "_emit_archives", _nothing)
    monkeypatch.setattr(archive_service, "_to_detail", _detail)


# --------------------------------------------------------------------------- #
# 1) 纯函数口径：谁能改元数据
# --------------------------------------------------------------------------- #
def test_can_edit_metadata_matrix() -> None:
    """超管 / 被授权 / 管理员（默认范围）可改；**本人一律只读**；作废只留超管。"""
    archive = _archive()
    ctx = _ctx(archive)

    # 教师本人（上传人 + 负责人），只有 archive:update、范围 SELF → **False**
    assert archive_service._can_edit_metadata(_principal(), ctx) is False
    # 同一个人升到本室 / 本院 → True
    assert (
        archive_service._can_edit_metadata(
            _principal(data_scope=DataScope.DEPARTMENT), ctx
        )
        is True
    )
    assert (
        archive_service._can_edit_metadata(_principal(data_scope=DataScope.COLLEGE), ctx)
        is True
    )
    # 超管 → True
    assert (
        archive_service._can_edit_metadata(
            _principal(user_id=1, is_super=True, data_scope=DataScope.ALL), ctx
        )
        is True
    )
    # 被授权编辑（grant=edit）→ True，即使只是 SELF 的普通教师
    assert (
        archive_service._can_edit_metadata(_principal(), _ctx(archive, grant_level=str(AccessLevel.EDIT)))
        is True
    )
    # 只读授权（view）不算
    assert (
        archive_service._can_edit_metadata(_principal(), _ctx(archive, grant_level=str(AccessLevel.VIEW)))
        is False
    )
    # 作废档：管理员也不行，只有超管行
    void_archive = _archive(status=str(ArchiveStatus.VOID))
    void_ctx = _ctx(void_archive)
    assert (
        archive_service._can_edit_metadata(
            _principal(data_scope=DataScope.COLLEGE), void_ctx
        )
        is False
    )
    assert (
        archive_service._can_edit_metadata(
            _principal(user_id=1, is_super=True, data_scope=DataScope.ALL), void_ctx
        )
        is True
    )


def test_can_edit_still_allows_owner_for_content() -> None:
    """`can_edit`（内容 / 材料）**不动** —— 本人仍可编辑内容，收窄的只是元数据。"""
    ctx = _ctx(_archive())
    assert archive_service.can_edit(_principal(), ctx) is True


# --------------------------------------------------------------------------- #
# 2) 服务层闸门：教师直接打 API 必须 403
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_update_archive_forbidden_for_teacher_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """教师（本人负责的草稿档）→ `update_archive` 403，档案名未被改。"""
    archive = _archive()
    _wire(monkeypatch, archive, _ctx(archive))

    with pytest.raises(BusinessError) as exc:
        await archive_service.update_archive(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
            payload=ArchiveUpdate(name="教师改的名字"),
            meta={},
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)
    assert "无权编辑该档案信息" in str(exc.value.message)
    assert archive.name == "教学活动归档"


@pytest.mark.asyncio
async def test_update_archive_forbidden_for_void_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已作废档案：学院管理员也不能改（超管除外）。"""
    archive = _archive(status=str(ArchiveStatus.VOID))
    _wire(monkeypatch, archive, _ctx(archive))

    with pytest.raises(BusinessError) as exc:
        await archive_service.update_archive(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(data_scope=DataScope.COLLEGE),
            archive_id=ARCHIVE_ID,
            payload=ArchiveUpdate(name="不该生效"),
            meta={},
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 3) 服务层闸门：管理员 / 被授权人仍可改
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("principal", "expect"),
    [
        (_principal(data_scope=DataScope.DEPARTMENT), "本室管理员"),
        (_principal(data_scope=DataScope.COLLEGE), "本院管理员"),
        (_principal(user_id=1, is_super=True, data_scope=DataScope.ALL), "超管"),
    ],
)
async def test_update_archive_allows_admin(
    monkeypatch: pytest.MonkeyPatch, principal: Principal, expect: str
) -> None:
    """管理员三档都能改元数据（字段真的写回）。"""
    archive = _archive()
    _wire(monkeypatch, archive, _ctx(archive))

    await archive_service.update_archive(
        _Session(),  # type: ignore[arg-type]
        principal=principal,
        archive_id=ARCHIVE_ID,
        payload=ArchiveUpdate(name=f"{expect}改的名字"),
        meta={},
    )
    assert archive.name == f"{expect}改的名字"


@pytest.mark.asyncio
async def test_update_archive_leaves_trace_only_in_audit_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """元数据修改**不进审核队列**（最懒口径）：直接生效，留痕只在既有 `UPDATE` 审计的 `fields`。

    不许有人为了「留痕」再造 diff 表 / 审核单 —— 一旦有人加，这条会先红。
    """
    archive = _archive()
    calls: list[dict[str, Any]] = []
    _wire(monkeypatch, archive, _ctx(archive), audit_calls=calls)

    await archive_service.update_archive(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(data_scope=DataScope.DEPARTMENT),
        archive_id=ARCHIVE_ID,
        payload=ArchiveUpdate(name="新名称", description="新说明"),
        meta={},
    )

    # 留痕 = 一条 UPDATE 审计，detail 里只有**字段名列表**（没有前后值、没有 diff）
    assert len(calls) == 1
    assert calls[0]["detail"] == {"fields": ["description", "name"]}
    # 直接生效：档案仍是 draft，没有被推进审核 / 归档
    assert archive.status == str(ArchiveStatus.DRAFT)
    assert archive.name == "新名称"


@pytest.mark.asyncio
async def test_update_archive_allows_granted_editor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """被授权编辑（`grant_level=edit`）的普通教师 → 可改（B2 的「被授权人」）。"""
    archive = _archive()
    _wire(monkeypatch, archive, _ctx(archive, grant_level=str(AccessLevel.EDIT)))

    await archive_service.update_archive(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        payload=ArchiveUpdate(description="被授权人改的说明"),
        meta={},
    )
    assert archive.description == "被授权人改的说明"
