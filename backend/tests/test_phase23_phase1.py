"""Phase 23 第一阶段（A1/A3/A4）守卫测试。

A1：SELF（教师）在本人所属组织下可建档，跨组织仍拒绝；
A3：my_tasks 返回「待我审核」，且排除本人负责项、无 task:review 时为空；
A4：ArchiveRead 暴露当前版本转换状态，ArchiveDetail 暴露版本链。
"""

from __future__ import annotations

import asyncio

import pytest
from app.core.auth import Principal
from app.core.bootstrap_data import ALL_PERMISSION_CODES, ROLE_PERMISSIONS
from app.core.errors import ErrorCode
from app.models.enums import DataScope
from app.schemas.archives import ArchiveDetail, ArchiveRead
from app.schemas.tasks import MyTasksResult
from app.services import archive_service


def _principal(
    user_id: int = 7,
    scope: DataScope = DataScope.SELF,
    roles: tuple[str, ...] = ("TEACHER",),
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="教师",
        college_id=10,
        department_id=20,
        roles=roles,
        permissions=frozenset(ROLE_PERMISSIONS.get(roles[0], ALL_PERMISSION_CODES)),
        data_scope=scope,
    )


class _NullSession:
    """最小可跑会话桩：审核链会读业务日期（`session.scalar`）与组织名（`session.execute`）。"""

    @staticmethod
    async def scalar(_stmt):
        return None

    @staticmethod
    async def execute(_stmt):
        return _NullResult()


class _NullResult:
    @staticmethod
    def scalars() -> _NullScalars:
        return _NullScalars()

    @staticmethod
    def scalar_one_or_none():
        return None


class _NullScalars:
    @staticmethod
    def all():
        return []


# --------------------------------------------------------------------------- #
# A1：教师上传（SELF 组织范围）
# --------------------------------------------------------------------------- #
def test_self_scope_can_create_in_own_org() -> None:
    """教师（SELF）在本人所属学院/教研室下建档放行——此前 100% 被拒。"""
    teacher = _principal()
    archive_service._ensure_org_in_scope(teacher, 10, 20)  # type: ignore[attr-defined] # noqa: SLF001
    archive_service._ensure_org_in_scope(teacher, 10, None)  # type: ignore[attr-defined] # noqa: SLF001


def test_self_scope_rejects_other_org() -> None:
    """跨组织（别的教研室/别的学院）仍拒绝。"""
    teacher = _principal()
    for college_id, department_id in ((10, 99), (99, 20), (99, 99)):
        with pytest.raises(Exception) as exc:  # noqa: B017, PT011
            archive_service._ensure_org_in_scope(  # type: ignore[attr-defined] # noqa: SLF001
                teacher, college_id, department_id
            )
        assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# A3：待我审核
# --------------------------------------------------------------------------- #
def test_my_tasks_has_review_items_field() -> None:
    """响应契约新增 review_items（前端「待我审核」区块的数据源）。"""
    result = MyTasksResult()
    assert result.review_items == []
    assert result.review_archives == []
    dumped = result.model_dump()
    assert "review_items" in dumped
    assert "review_archives" in dumped


def test_reviewable_items_requires_permission_and_scope(monkeypatch) -> None:
    """无 task:review 或 SELF 范围 → 无待审项（与服务端审核守卫一致）。"""
    from app.services import task_service

    teacher = _principal(scope=DataScope.SELF)
    assert asyncio.run(task_service._reviewable_items(_NullSession(), teacher)) == []  # type: ignore[attr-defined] # noqa: SLF001

    admin_no_perm = Principal(
        user_id=8,
        username="admin8",
        real_name="管理员",
        college_id=10,
        department_id=20,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset({"task:view"}),
        data_scope=DataScope.DEPARTMENT,
    )
    assert asyncio.run(task_service._reviewable_items(_NullSession(), admin_no_perm)) == []  # type: ignore[attr-defined] # noqa: SLF001


class _Grant:
    """review_grant 行桩：_reviewable_items 只取 scope_level 与 org_id。"""

    def __init__(self, scope_level: str, org_id: int) -> None:
        self.scope_level = scope_level
        self.org_id = org_id


def _patch_grants(monkeypatch, grants: list[_Grant]) -> None:
    from app.services import review_grant_service

    async def _fake(session, *, user_id):  # noqa: ANN001, ANN202
        return grants

    monkeypatch.setattr(review_grant_service, "active_grants_for_user", _fake)


def test_reviewable_items_requires_active_grant(monkeypatch) -> None:
    """2026-10-01 起审核权完全由「审核授权」决定：无有效授权 → 待审队列为空。"""
    from app.services import task_service
    from app.repositories import task_repository

    called = {"hit": False}

    async def _fake(session, **kwargs):  # noqa: ANN001, ANN202
        called["hit"] = True
        return []

    monkeypatch.setattr(task_repository, "list_reviewable_items", _fake)

    admin = Principal(
        user_id=8,
        username="admin8",
        real_name="管理员",
        college_id=10,
        department_id=20,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=DataScope.DEPARTMENT,
    )
    asyncio.run(task_service._reviewable_items(_NullSession(), admin))  # type: ignore[attr-defined] # noqa: SLF001
    assert not called["hit"]

    # 有授权但授权层级既不是学院也不是教研室（如 TEACHER）→ 仍不查库
    _patch_grants(monkeypatch, [_Grant("TEACHER", 20)])
    asyncio.run(task_service._reviewable_items(_NullSession(), admin))  # type: ignore[attr-defined] # noqa: SLF001
    assert not called["hit"]


def test_reviewable_items_excludes_self(monkeypatch) -> None:
    """有学院级授权：进入待审查询，且必然排除本人（exclude_user_id=本人）。"""
    from app.services import task_service
    from app.repositories import task_repository

    captured: dict[str, object] = {}

    async def _fake(session, **kwargs):  # noqa: ANN001, ANN202
        captured.update(kwargs)
        return []

    monkeypatch.setattr(task_repository, "list_reviewable_items", _fake)
    _patch_grants(monkeypatch, [_Grant("COLLEGE_ADMIN", 10)])

    admin = Principal(
        user_id=8,
        username="admin8",
        real_name="管理员",
        college_id=10,
        department_id=20,
        roles=("COLLEGE_ADMIN",),
        permissions=frozenset(ALL_PERMISSION_CODES),
        data_scope=DataScope.COLLEGE,
    )
    result = asyncio.run(task_service._reviewable_items(_NullSession(), admin))  # type: ignore[attr-defined] # noqa: SLF001
    assert result == []
    assert captured["exclude_user_id"] == 8
    assert captured["limit"] == 300


# --------------------------------------------------------------------------- #
# A4：转换状态与版本链契约
# --------------------------------------------------------------------------- #
def test_archive_read_exposes_conversion_status() -> None:
    read = ArchiveRead(
        id=1,
        name="档案",
        archive_no="A-1",
        category_id=1,
        college_id=10,
        department_id=20,
        year=2026,
        responsible_user_id=7,
        uploader_id=7,
        status="draft",
        created_at="2026-09-29T00:00:00+00:00",
        updated_at="2026-09-29T00:00:00+00:00",
        current_version_status="processing",
    )
    assert read.current_version_status == "processing"


def test_archive_detail_exposes_versions() -> None:
    base = ArchiveRead(
        id=1,
        name="档案",
        archive_no="A-1",
        category_id=1,
        college_id=10,
        department_id=20,
        year=2026,
        responsible_user_id=7,
        uploader_id=7,
        status="draft",
        created_at="2026-09-29T00:00:00+00:00",
        updated_at="2026-09-29T00:00:00+00:00",
    )
    detail = ArchiveDetail(**base.model_dump())
    assert detail.versions == []
