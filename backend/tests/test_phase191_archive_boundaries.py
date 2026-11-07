# -*- coding: utf-8 -*-
"""Phase 191：档案撤销边界与材料操作边界。"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.api.v1.endpoints import archives as archive_api
from app.api.v1.endpoints import maintenance as maintenance_api
from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.schemas.archives import ArchiveRevokeRequest
from app.services import archive_entry_service as aes
from app.services import archive_service
from app.services import maintenance_chain_service as mcs


def _principal(
    user_id: int = 6,
    *,
    college_id: int | None = 1,
    department_id: int | None = 3,
    data_scope: DataScope = DataScope.SELF,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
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


def _archive(
    status: str = str(ArchiveStatus.DRAFT),
    *,
    archive_type: str = str(ArchiveType.MAINTENANCE),
    uploader_id: int = 6,
    responsible_user_id: int = 6,
) -> Any:
    return SimpleNamespace(
        id=191,
        status=status,
        archive_type=archive_type,
        uploader_id=uploader_id,
        responsible_user_id=responsible_user_id,
        review_kind=None,
        lifecycle_status="active",
        college_id=1,
        department_id=3,
    )


def _ctx(archive: Any) -> archive_service.ArchiveAccessContext:
    return archive_service.ArchiveAccessContext(
        college_id=1,
        department_id=3,
        uploader_id=archive.uploader_id,
        responsible_user_id=archive.responsible_user_id,
        status=str(archive.status),
    )


def test_archive_page_revoke_capability_is_disabled_for_all_roles() -> None:
    archive = _archive()
    principals = (
        _principal(6),
        _principal(20, data_scope=DataScope.DEPARTMENT, permissions=("maintenance:configure",)),
        _principal(1, data_scope=DataScope.ALL, is_super=True),
    )
    for principal in principals:
        assert archive_service.can_revoke_archive(principal, archive, _ctx(archive)) is False
        assert (
            archive_service.revoke_blocked_reason(principal, archive, _ctx(archive))
            == "撤销只能在维护配置中由管理员操作"
        )


def test_review_chain_reason_keeps_priority() -> None:
    archive = _archive()
    archive.review_kind = "ARCHIVE_AMEND_DRAFT"
    assert archive_service.can_revoke_archive(_principal(6), archive, _ctx(archive)) is False
    assert "审核中" in (
        archive_service.revoke_blocked_reason(_principal(6), archive, _ctx(archive)) or ""
    )


class _RevokeSession:
    def __init__(self, archive: Any) -> None:
        self.archive = archive

    async def get(self, _model: Any, _pk: int) -> Any:
        return self.archive


@pytest.mark.asyncio
async def test_public_archive_revoke_is_denied_even_for_super(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive()
    called = False

    async def fake_apply(*_a: Any, **_kw: Any) -> dict[str, Any]:
        nonlocal called
        called = True
        return {"revoked": True}

    monkeypatch.setattr(mcs, "_apply_archive_revocation", fake_apply)
    super_admin = _principal(1, data_scope=DataScope.ALL, is_super=True)
    with pytest.raises(BusinessError) as exc:
        await mcs.revoke_archive(
            _RevokeSession(archive),  # type: ignore[arg-type]
            principal=super_admin,
            archive_id=191,
            reason="测试",
            meta={},
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)
    assert called is False


@pytest.mark.asyncio
async def test_config_revoke_requires_config_admin_permission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive()
    archive_id = 191
    applied: list[dict[str, Any]] = []

    async def fake_context(*_a: Any, **_kw: Any) -> Any:
        return _ctx(archive)

    async def fake_delete(*_a: Any, **kw: Any) -> dict[str, Any]:
        applied.append(kw)
        return {"revoked": True, "status": "deleted"}

    monkeypatch.setattr(archive_service, "_context_for", fake_context)
    monkeypatch.setattr(mcs, "revoke_maintenance_archive_core", fake_delete)

    admin = _principal(
        20,
        data_scope=DataScope.DEPARTMENT,
        permissions=("maintenance:configure",),
    )
    result = await mcs.revoke_archive(
        _RevokeSession(archive),  # type: ignore[arg-type]
        principal=admin,
        archive_id=archive_id,
        reason="配置页撤销",
        meta={},
        allow_config_admin=True,
    )
    assert result["revoked"] is True
    assert result["status"] == "deleted"
    assert applied and applied[0]["source"] == "config"

    with pytest.raises(BusinessError) as exc:
        await mcs.revoke_archive(
            _RevokeSession(archive),  # type: ignore[arg-type]
            principal=_principal(6),
            archive_id=archive_id,
            reason="教师撤销",
            meta={},
            allow_config_admin=True,
        )
    assert exc.value.code == int(ErrorCode.PERMISSION_DENIED)


def test_void_archive_remains_viewable() -> None:
    archive = _archive(status=str(ArchiveStatus.VOID))
    assert archive_service.can_view(_principal(6), _ctx(archive)) is True


def test_project_submit_only_current_responsible_owner() -> None:
    archive = _archive(
        archive_type=str(ArchiveType.PROJECT),
        uploader_id=8,
        responsible_user_id=6,
    )
    assert archive_service.can_submit_project_archive(_principal(6), archive) is True
    assert archive_service.can_submit_project_archive(_principal(8), archive) is False
    assert archive_service.can_submit_project_archive(_principal(1, is_super=True), archive) is False


def test_material_delete_does_not_allow_admin_direct_delete() -> None:
    archive = _archive()
    item = SimpleNamespace(user_id=6, college_id=1, department_id=3)
    admin = _principal(
        20,
        data_scope=DataScope.DEPARTMENT,
        permissions=("maintenance:configure",),
    )
    assert aes.material_delete_mode(_principal(6), archive, item) == "draft_direct"
    assert aes.material_delete_mode(admin, archive, item) == "deny"

    archive.status = str(ArchiveStatus.ARCHIVED)
    assert aes.material_delete_mode(admin, archive, item) == "review"
    assert aes.material_delete_mode(_principal(1, is_super=True), archive, item) == "review"


@pytest.mark.asyncio
async def test_non_owner_super_cannot_add_material() -> None:
    archive = _archive()
    archive.id = 191
    assert not await aes.can_add_entry(SimpleNamespace(), _principal(1, is_super=True), archive)


def test_revoke_reason_is_required_and_trimmed() -> None:
    with pytest.raises(ValidationError):
        ArchiveRevokeRequest(reason="   ")
    assert ArchiveRevokeRequest(reason="  重复配置  ").reason == "重复配置"


@pytest.mark.asyncio
async def test_delete_service_rejects_unarchived_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(status="draft")

    async def get_archive(*args: Any, **kwargs: Any) -> Any:
        return archive

    async def get_context(*args: Any, **kwargs: Any) -> Any:
        return _ctx(archive)

    monkeypatch.setattr(archive_service, "_get_archive", get_archive)
    monkeypatch.setattr(archive_service, "_context_for", get_context)
    with pytest.raises(BusinessError) as exc:
        await archive_service.delete_or_request(
            SimpleNamespace(),
            principal=_principal(1, is_super=True),
            archive_id=191,
            reason="清理",
            meta={},
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    assert "仅已归档" in exc.value.message


@pytest.mark.asyncio
async def test_discard_draft_endpoint_routes_to_manual_draft_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """未提交手工草稿的丢弃入口已恢复，并由服务层做最终能力守卫。"""
    called: list[tuple[int, int]] = []

    async def fake_discard(_session: Any, **kwargs: Any) -> Any:
        called.append((kwargs["archive_id"], kwargs["principal"].user_id))
        return SimpleNamespace(
            model_dump=lambda: {
                "archive_id": kwargs["archive_id"],
                "discarded": True,
                "materials": 1,
                "files_removed": 0,
            }
        )

    monkeypatch.setattr(archive_service, "discard_draft_archive", fake_discard)
    request = SimpleNamespace(scope={})
    principal = _principal(6)
    out = await archive_api.discard_draft_archive(
        191, request, SimpleNamespace(), principal
    )
    assert called == [(191, 6)]
    assert out["data"]["discarded"] is True


@pytest.mark.asyncio
async def test_admin_assignment_delete_endpoint_stays_disabled() -> None:
    """配置面板的普通 assignment 删除仍下线；本人终态记录走 self 专用路径。"""
    request = SimpleNamespace(scope={})
    principal = _principal(1, is_super=True)
    with pytest.raises(BusinessError) as exc:
        await maintenance_api.delete_assignment_record(11, request, SimpleNamespace(), principal)
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)


@pytest.mark.asyncio
async def test_terminal_self_assignment_delete_routes_to_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """本人终态维护记录清理入口已恢复；configuration 守卫在服务层。"""
    called: list[tuple[int, int]] = []

    async def fake_delete(_session: Any, **kwargs: Any) -> dict[str, Any]:
        called.append((kwargs["assignment_id"], kwargs["principal"].user_id))
        return {"assignment_id": kwargs["assignment_id"], "deleted": True, "archive_kept": 191}

    monkeypatch.setattr(mcs, "delete_self_assignment_record", fake_delete)
    request = SimpleNamespace(scope={})
    principal = _principal(6, permissions=("maintenance:configure",))
    out = await maintenance_api.delete_self_assignment_record(
        11, request, SimpleNamespace(), principal
    )
    assert called == [(11, 6)]
    assert out["data"]["deleted"] is True


@pytest.mark.asyncio
async def test_terminal_project_record_delete_routes_to_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """已归档 / 已撤销项目记录删除入口已恢复，组织范围与终态由服务层强制。"""
    called: list[tuple[int, int]] = []

    async def fake_delete(_session: Any, **kwargs: Any) -> dict[str, Any]:
        called.append((kwargs["archive_id"], kwargs["principal"].user_id))
        return {"archive_id": kwargs["archive_id"], "deleted": True}

    monkeypatch.setattr(mcs, "delete_project_record", fake_delete)
    request = SimpleNamespace(scope={})
    principal = _principal(6, permissions=("maintenance:project:config",))
    out = await maintenance_api.delete_project_record(191, request, SimpleNamespace(), principal)
    assert called == [(191, 6)]
    assert out["data"]["deleted"] is True


def test_terminal_record_capability_matrix() -> None:
    """教研 / 学院可清理本人终态记录；教师和进行中记录一律不放行。"""
    dept = _principal(6, permissions=("maintenance:configure",))
    college = _principal(7, permissions=("maintenance:override",))
    teacher = _principal(8, permissions=("maintenance:self:edit",))
    kwargs = dict(
        archive_status="archived",
        assignment_status="active",
        item_status="archived",
        has_assignment=True,
        has_archive=True,
    )
    assert mcs._can_delete_self_record(dept, archive_type="MAINTENANCE", **kwargs) is True
    assert mcs._can_delete_self_record(college, archive_type="PROJECT", **kwargs) is True
    assert mcs._can_delete_self_record(teacher, archive_type="MAINTENANCE", **kwargs) is False
    assert (
        mcs._can_delete_self_record(
            dept,
            archive_type="MAINTENANCE",
            archive_status="draft",
            assignment_status="active",
            item_status="draft",
            has_assignment=True,
            has_archive=True,
        )
        is False
    )
