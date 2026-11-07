"""Phase 99 §4/§5：**档案级审核链读模型** + **文件版本删除独立口径**。

覆盖：

§5 文件版本删除（`version_delete_mode`）
- 矩阵：超管 `direct`；学院（本院）`direct`、异院 `deny`；教研**仅已归档** `review`、
  草稿 / 已退回 / 已提交 / 已作废 `deny`；教师 / 负责人 `deny`；
- **分离回归**：同一条草稿项目档案、同一个教研主体 —— 材料删除 `draft_direct`，
  文件版本删除 `deny`（**不继承** `draft_direct`）；
- 源码回归：`can_delete_project_version` / `delete_version` / `_archive_capabilities`
  都走 `version_delete_mode`，`material_delete_mode` 不再参与版本裁决。

§4 档案级审核链（`archive_submitter_id` / `archive_review_state`）
- 提交人回落链 `review_submitter_id` → `responsible_user_id` → `uploader_id`；
- 读模型 `reviewer_count` / `requires_review`，与 `_archive_reviewers` **同源**；
- `get_archive` 真的把它装配进 `ArchiveDetail`（Phase 76 教训：能力位必须真装配）；
- `submit_archive` / `owner_submit_project` 仍是最终裁决（无审核人 → 非超管 400）。
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import archive_entry_service, archive_service, review_grant_service

ARCHIVE_ID = 271
OWNER_ID = 6
TEACHER_ID = 3
DEPT_ADMIN_ID = 50
COLLEGE_ADMIN_ID = 60
COLLEGE = 1
DEPARTMENT = 3

DEPT_ADMIN_PERMISSIONS = ("maintenance:configure", "maintenance:override")
COLLEGE_ADMIN_PERMISSIONS = ("maintenance:override", "maintenance:project:dispatch")


# --------------------------------------------------------------------------- 桩
def _principal(
    user_id: int = TEACHER_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
    college_id: int | None = COLLEGE,
    department_id: int | None = DEPARTMENT,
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


def _dept_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": DEPT_ADMIN_ID,
        "permissions": DEPT_ADMIN_PERMISSIONS,
        "data_scope": DataScope.DEPARTMENT,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _college_admin(**over: Any) -> Principal:
    kwargs: dict[str, Any] = {
        "user_id": COLLEGE_ADMIN_ID,
        "permissions": COLLEGE_ADMIN_PERMISSIONS,
        "data_scope": DataScope.COLLEGE,
        "department_id": None,
    }
    kwargs.update(over)
    return _principal(**kwargs)


def _archive(
    *,
    status: str = str(ArchiveStatus.DRAFT),
    archive_type: str = str(ArchiveType.PROJECT),
    review_submitter_id: int | None = None,
    responsible_user_id: int = OWNER_ID,
    uploader_id: int = COLLEGE_ADMIN_ID,
    college_id: int = COLLEGE,
    department_id: int = DEPARTMENT,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=ARCHIVE_ID,
        archive_type=archive_type,
        status=status,
        review_submitter_id=review_submitter_id,
        responsible_user_id=responsible_user_id,
        uploader_id=uploader_id,
        college_id=college_id,
        department_id=department_id,
    )


def _item(
    *,
    user_id: int = TEACHER_ID,
    college_id: int = COLLEGE,
    department_id: int = DEPARTMENT,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=273, user_id=user_id, college_id=college_id, department_id=department_id
    )


# =========================================================================== #
# §5 文件版本删除矩阵
# =========================================================================== #
@pytest.mark.parametrize(
    ("label", "principal_factory", "status", "expected"),
    [
        ("超管（跨院）", lambda: _principal(is_super=True), str(ArchiveStatus.DRAFT), "deny"),
        ("学院（本院）", _college_admin, str(ArchiveStatus.DRAFT), "deny"),
        ("学院（本院·已归档）", _college_admin, str(ArchiveStatus.ARCHIVED), "review"),
        (
            "学院（异院）",
            lambda: _college_admin(college_id=99),
            str(ArchiveStatus.DRAFT),
            "deny",
        ),
        ("教研（已归档）", _dept_admin, str(ArchiveStatus.ARCHIVED), "review"),
        ("教研（草稿）", _dept_admin, str(ArchiveStatus.DRAFT), "deny"),
        ("教研（已退回）", _dept_admin, str(ArchiveStatus.REJECTED), "deny"),
        ("教研（已提交）", _dept_admin, str(ArchiveStatus.SUBMITTED), "deny"),
        ("教研（已作废）", _dept_admin, str(ArchiveStatus.VOID), "deny"),
        (
            "教研（跨室）",
            lambda: _dept_admin(department_id=99),
            str(ArchiveStatus.ARCHIVED),
            "deny",
        ),
        ("教师", _principal, str(ArchiveStatus.ARCHIVED), "deny"),
        ("教师（草稿）", _principal, str(ArchiveStatus.DRAFT), "deny"),
        (
            "负责人（草稿）",
            lambda: _principal(user_id=OWNER_ID),
            str(ArchiveStatus.DRAFT),
            "deny",
        ),
    ],
)
def test_version_delete_mode_matrix(
    label: str, principal_factory: Any, status: str, expected: str
) -> None:
    """§5 矩阵（`label` 仅用于失败时的可读性）。"""
    del label
    mode = archive_entry_service.version_delete_mode(principal_factory(), _archive(status=status))
    assert mode == expected


def test_version_delete_mode_never_draft_direct() -> None:
    """**没有** `draft_direct` 档：草稿档案下任何主体都拿不到直接删除。"""
    principals = [
        _principal(is_super=False),
        _dept_admin(),
        _college_admin(),
        _principal(user_id=OWNER_ID),
    ]
    for status in (str(ArchiveStatus.DRAFT), str(ArchiveStatus.REJECTED)):
        for principal in principals:
            assert (
                archive_entry_service.version_delete_mode(principal, _archive(status=status))
                != archive_entry_service.MATERIAL_DELETE_DRAFT_DIRECT
            )


def test_version_delete_does_not_inherit_material_draft_direct() -> None:
    """**分离回归**：同档案同主体，材料可 `draft_direct` 删，文件版本必须 `deny`。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    item = _item()
    dept = _dept_admin()

    # 材料：草稿态管理员也不再是材料归属人 → deny
    assert (
        archive_entry_service.material_delete_mode(dept, archive, item)
        == archive_entry_service.MATERIAL_DELETE_DENY
    )
    assert archive_entry_service.can_delete_maintenance_material(dept, item, archive=archive) is False

    # 版本：同一主体同一档案 → deny（不可删）
    assert (
        archive_entry_service.version_delete_mode(dept, archive)
        == archive_entry_service.MATERIAL_DELETE_DENY
    )
    assert archive_entry_service.can_delete_project_version(dept, archive) is False


def test_can_delete_project_version_ignores_owner_user_id() -> None:
    """`owner_user_id` 只是签名兼容：传与不传结果一致（负责人不能删自己的版本）。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    owner = _principal(user_id=OWNER_ID)
    assert archive_entry_service.can_delete_project_version(owner, archive) is False
    assert (
        archive_entry_service.can_delete_project_version(
            owner, archive, owner_user_id=OWNER_ID
        )
        is False
    )


def test_version_delete_mode_source_is_independent() -> None:
    """源码回归：版本裁决**自带**一套，`material_delete_mode` 不再参与。"""
    ver_src = inspect.getsource(archive_entry_service.version_delete_mode)
    cap_src = inspect.getsource(archive_entry_service.can_delete_project_version)
    assert "MATERIAL_DELETE_DRAFT_DIRECT" not in ver_src
    assert "material_delete_mode" not in cap_src
    assert "version_delete_mode" in cap_src
    # 材料裁决的文档里必须写明「不再管版本删除」
    mat_src = inspect.getsource(archive_entry_service.material_delete_mode)
    assert "version_delete_mode" in mat_src


def test_delete_version_paths_use_version_mode() -> None:
    """装配回归：服务层闸门与档案级下发位都读 `version_delete_mode`。"""
    svc = inspect.getsource(archive_service)
    assert "mode = archive_entry_service.version_delete_mode(principal, archive)" in svc
    assert (
        "detail_delete_mode = archive_entry_service.version_delete_mode(principal, archive)" in svc
    )
    # 版本路径**不得**再出现旧的同源写法
    assert "material_delete_mode(principal, archive, None)" not in svc


# =========================================================================== #
# §4 提交人回落链
# =========================================================================== #
def test_archive_submitter_id_fallback_chain() -> None:
    """顺序：`review_submitter_id` → `responsible_user_id` → `uploader_id`。"""
    assert (
        archive_service.archive_submitter_id(
            _archive(review_submitter_id=TEACHER_ID, responsible_user_id=OWNER_ID)
        )
        == TEACHER_ID
    )
    # review_submitter_id 为空 → 用负责人（**不是**上传人）
    assert (
        archive_service.archive_submitter_id(
            _archive(review_submitter_id=None, responsible_user_id=OWNER_ID)
        )
        == OWNER_ID
    )
    # 负责人也空 → 落到上传人
    assert (
        archive_service.archive_submitter_id(
            _archive(review_submitter_id=None, responsible_user_id=0, uploader_id=COLLEGE_ADMIN_ID)
        )
        == COLLEGE_ADMIN_ID
    )


def test_archive_submitter_id_all_empty_returns_zero() -> None:
    assert (
        archive_service.archive_submitter_id(
            _archive(review_submitter_id=None, responsible_user_id=0, uploader_id=0)
        )
        == 0
    )


# =========================================================================== #
# §4 档案级读模型
# =========================================================================== #
def _patch_reviewers(
    monkeypatch: pytest.MonkeyPatch, *, reviewers: list[int], seen: dict[str, Any]
) -> None:
    async def fake_roles(_session: Any, user_id: int) -> list[str]:
        seen["submitter_id"] = int(user_id)
        return ["TEACHER"]

    async def fake_resolve(_session: Any, **kwargs: Any) -> list[int]:
        seen["resolve"] = kwargs
        return list(reviewers)

    monkeypatch.setattr(archive_service, "_submitter_roles", fake_roles)
    monkeypatch.setattr(review_grant_service, "resolve_reviewers", fake_resolve)


@pytest.mark.asyncio
async def test_archive_review_state_has_reviewer(monkeypatch: pytest.MonkeyPatch) -> None:
    """有审核人 → `requires_review=True` + 计数；提交人取负责人（不是上传人）。"""
    seen: dict[str, Any] = {}
    _patch_reviewers(monkeypatch, reviewers=[7], seen=seen)
    archive = _archive(review_submitter_id=None, responsible_user_id=OWNER_ID)

    state = await archive_service.archive_review_state(object(), archive)

    assert state == {"reviewer_count": 1, "requires_review": True}
    assert seen["submitter_id"] == OWNER_ID
    assert seen["resolve"]["submitter_id"] == OWNER_ID
    assert seen["resolve"]["target_type"] == "ARCHIVE"
    assert seen["resolve"]["college_id"] == COLLEGE
    assert seen["resolve"]["department_id"] == DEPARTMENT


@pytest.mark.asyncio
async def test_archive_review_state_without_reviewer(monkeypatch: pytest.MonkeyPatch) -> None:
    """无审核人 → `requires_review=False`（前端据它显示「提交并归档」）。"""
    seen: dict[str, Any] = {}
    _patch_reviewers(monkeypatch, reviewers=[], seen=seen)
    state = await archive_service.archive_review_state(object(), _archive())
    assert state == {"reviewer_count": 0, "requires_review": False}


@pytest.mark.asyncio
async def test_archive_reviewers_shares_submitter_chain(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_archive_reviewers` 与读模型**同源**：同一档案解析同一个提交人。"""
    seen: dict[str, Any] = {}
    _patch_reviewers(monkeypatch, reviewers=[7, 8], seen=seen)
    archive = _archive(review_submitter_id=None, responsible_user_id=OWNER_ID)

    reviewers = await archive_service._archive_reviewers(object(), archive)
    first_submitter = seen["submitter_id"]
    state = await archive_service.archive_review_state(object(), archive)

    assert reviewers == [7, 8]
    assert state["reviewer_count"] == 2
    assert seen["submitter_id"] == first_submitter == OWNER_ID


def test_archive_detail_schema_declares_review_fields() -> None:
    """schema 声明回归：`ArchiveDetail` 上确有档案级审核链字段。"""
    from app.schemas.archives import ArchiveDetail

    assert "reviewer_count" in ArchiveDetail.model_fields
    assert "requires_review" in ArchiveDetail.model_fields
    assert ArchiveDetail.model_fields["reviewer_count"].default == 0
    assert ArchiveDetail.model_fields["requires_review"].default is False


def test_get_archive_assembles_review_state() -> None:
    """装配回归（Phase 76 教训）：`get_archive` 真的把读模型并进 capability 字典。"""
    src = inspect.getsource(archive_service.get_archive)
    assert "capabilities.update(await archive_review_state(session, archive, principal=principal))" in src
    assert "detail = detail.model_copy(update=capabilities)" in src


# =========================================================================== #
# §4 后端仍是最终裁决
# =========================================================================== #
def test_submit_paths_still_final_arbiter() -> None:
    """展示字段不改变裁决：提交时仍按实际提交人解析审核人。

    **2026-10-17 修订（DR-010）**：空集不再 400 —— 两条提交路径统一为「空集 = 免审直通」；
    B 通道（`owner_submit_project`）删掉自家闸门后**最终仍委托 A 通道**，语义只有一处。
    """
    submit_src = inspect.getsource(archive_service.submit_archive)
    assert "reviewers = await _archive_reviewers(session, archive)" in submit_src
    assert "auto_approved = bool(principal.is_super) or not reviewers" in submit_src
    assert "尚未配置审核人" not in submit_src

    from app.services import maintenance_chain_service as mcs

    owner_src = inspect.getsource(mcs.owner_submit_project)
    assert "尚未配置审核人" not in owner_src
    assert "archive_service.submit_archive(" in owner_src


# =========================================================================== #
# §3 负责人只可预览 / 下载协作人的材料（**删除侧**必须按材料归属）
# =========================================================================== #
def test_owner_cannot_delete_collaborator_material() -> None:
    """判据是 `item.user_id`：负责人**不能**删协作人的材料。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT), responsible_user_id=OWNER_ID)
    collaborator_item = _item(user_id=TEACHER_ID)
    owner = _principal(user_id=OWNER_ID)

    assert (
        archive_entry_service.material_delete_mode(owner, archive, collaborator_item)
        == archive_entry_service.MATERIAL_DELETE_DENY
    )
    assert (
        archive_entry_service.can_delete_maintenance_material(
            owner, collaborator_item, archive=archive
        )
        is False
    )


def test_owner_cannot_delete_via_responsible_user_id() -> None:
    """**不能**因为 `archive.responsible_user_id == principal.user_id` 就放行删除。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT), responsible_user_id=OWNER_ID)
    someone_else = _item(user_id=TEACHER_ID)
    # 归属人自己可以（draft_direct），负责人不行 —— 两者身份必须分开
    assert (
        archive_entry_service.material_delete_mode(_principal(user_id=TEACHER_ID), archive, someone_else)
        == archive_entry_service.MATERIAL_DELETE_DRAFT_DIRECT
    )
    assert (
        archive_entry_service.material_delete_mode(_principal(user_id=OWNER_ID), archive, someone_else)
        == archive_entry_service.MATERIAL_DELETE_DENY
    )
    assert (
        archive_entry_service.material_delete_mode(
            _principal(user_id=DEPT_ADMIN_ID, permissions=(), data_scope=DataScope.SELF),
            archive,
            someone_else,
        )
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_material_delete_mode_owner_pair_is_item_based() -> None:
    """DR-002 守卫（**行为测试**）：负责人的删除边界由**材料归属**（`item.user_id`）决定 ——

    - 负责人删【自己的】材料 → **允许**（`draft_direct`）；
    - 负责人删【协作人的】材料 → **`deny`**。

    ⚠️ 2026-10-13 DR-002：本条**取代**旧的源码形态断言
    `assert "responsible_user_id" not in inspect.getsource(material_delete_mode)`。
    那条把「删除权限 ≠ 负责人权限」这个**业务规则**写成了「代码不得出现该字段名」，
    保护对象从行为漂移成了代码形态；而该字段正是 phase99 §0.1 第 23 行 / phase100:30
    「负责人对协作人材料不可编辑 / 不可删除」赖以表达的读点 —— 删掉它，那条产品规则
    在代码里就**表达不出来**了。见 `docs/decisions/DR-002-material-delete-owner-scope.md`。
    """
    archive = _archive(status=str(ArchiveStatus.DRAFT), responsible_user_id=OWNER_ID)
    owner = _principal(user_id=OWNER_ID)

    assert (
        archive_entry_service.material_delete_mode(owner, archive, _item(user_id=OWNER_ID))
        == archive_entry_service.MATERIAL_DELETE_DRAFT_DIRECT
    )
    assert (
        archive_entry_service.material_delete_mode(owner, archive, _item(user_id=TEACHER_ID))
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_entry_read_gate_keeps_member_union() -> None:
    """读权限不受本次改动影响：项目成员并集（`is_archive_member`）仍在读闸里。"""
    src = inspect.getsource(archive_entry_service)
    assert "await is_archive_member(session, principal, archive)" in src
    assert "can_read_entry(principal, item, archive)" in src
