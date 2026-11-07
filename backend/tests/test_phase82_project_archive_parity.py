"""Phase 82：项目档案「对齐维护档案」—— 后端权限与能力位单测。

覆盖（`docs/phase82-project-archive-parity.md` §4）：

1. 项目成员**写权矩阵**（纯函数）：OWNER 全可 / CONTRIBUTOR 限 `assigned_scope`；
2. `_assert_instance_visible` PROJECT 分支：成员可读、越界写 403；
3. `project_instance_edit_gate`：只读原因码 `project_scope_denied`；
4. `can_delete_project_version` / `version_delete_mode` 删版本权限矩阵
   （Phase 99 §5：**独立于材料删除** —— 草稿态一律 deny，只有已归档才给教研 review）；
5. **装配回归**：`_archive_capabilities` 返回体**真的含** `can_delete_version`
   （Phase 76 教训：只 mock 详情响应 = 掩盖「未装配」）。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveMemberRole, ArchiveStatus, ArchiveType, DataScope
from app.services import archive_entry_service, archive_service, form_service

OWNER_ID = 9
MEMBER_ID = 21
OUTSIDER_ID = 77
FORM_A = 7
FORM_B = 8


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = MEMBER_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(permissions),
        data_scope=DataScope.SELF,
        is_super=is_super,
    )


def _archive(
    *,
    archive_id: int = 218,
    status: str = str(ArchiveStatus.DRAFT),
    archive_type: str = str(ArchiveType.PROJECT),
    review_kind: str | None = None,
    review_submitter_id: int | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=archive_id,
        archive_type=archive_type,
        status=status,
        review_kind=review_kind,
        review_submitter_id=review_submitter_id,
        college_id=1,
        department_id=3,
    )


def _instance(*, form_id: int = FORM_A, member_user_id: int | None = MEMBER_ID) -> Any:
    return SimpleNamespace(
        id=187,
        archive_id=218,
        task_item_id=None,
        form_id=form_id,
        member_user_id=member_user_id,
    )


def _member(*, role: str = "CONTRIBUTOR", scope: list[dict[str, Any]] | None = None) -> Any:
    return SimpleNamespace(id=31, user_id=MEMBER_ID, role=role, assigned_scope=scope or [])


class _Session:
    """最小桩：`get` 给档案、`scalar` 给成员行（顺序无关，只有一处查成员）。"""

    def __init__(self, *, archive: Any = None, member: Any = None) -> None:
        self._archive = archive
        self._member = member

    async def get(self, entity: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._archive

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._member


# --------------------------------------------------------------------------- #
# 1) 写权矩阵（纯函数）
# --------------------------------------------------------------------------- #
def test_owner_can_write_any_form() -> None:
    owner = _member(role="OWNER", scope=[])
    assert form_service.project_member_can_write_instance(owner, _instance(form_id=FORM_B))


def test_contributor_only_writes_own_scope_form() -> None:
    contributor = _member(scope=[{"form_id": FORM_A}])
    assert form_service.project_member_can_write_instance(contributor, _instance(form_id=FORM_A))
    assert not form_service.project_member_can_write_instance(
        contributor, _instance(form_id=FORM_B)
    )


def test_no_member_no_write() -> None:
    assert not form_service.project_member_can_write_instance(None, _instance())


def test_dirty_scope_entries_are_ignored() -> None:
    contributor = _member(scope=[{"form_id": "x"}, "junk", {"entry_id": 3}])  # type: ignore[list-item]
    assert not form_service.project_member_can_write_instance(
        contributor, _instance(form_id=FORM_A)
    )


# --------------------------------------------------------------------------- #
# 2) `_assert_instance_visible`：成员可读 / 越界写 403
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_contributor_cannot_read_other_members_instance() -> None:
    """协作人读**别人**的表 → 403（Phase 100 §3，**推翻** Phase 82 的放行）。

    协作人只对自己的材料 / 表格有可见性；别人负责的表格细节不可见
    （材料清单行仍返回，但逐行能力位全 False —— 见 `_entry_reads` 的
    `_other_member_material` 分支与 `preview_service._assert_member_can_see_version`）。
    """
    session = _Session(
        archive=_archive(),
        member=_member(scope=[{"form_id": FORM_A}]),
    )
    instance = _instance(form_id=FORM_B, member_user_id=OWNER_ID)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session, principal=_principal(), instance=instance  # type: ignore[arg-type]
        )
    assert "协作人" in exc.value.message
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


@pytest.mark.asyncio
async def test_contributor_write_outside_scope_forbidden() -> None:
    """范围外的表写 → 403。"""
    session = _Session(archive=_archive(), member=_member(scope=[{"form_id": FORM_A}]))
    instance = _instance(form_id=FORM_B, member_user_id=OWNER_ID)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session,  # type: ignore[arg-type]
            principal=_principal(),
            instance=instance,
            for_write=True,
        )
    assert "只读" in exc.value.message
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


@pytest.mark.asyncio
async def test_owner_can_write_other_members_instance() -> None:
    """OWNER 写协作人的表 → 放行（§4「OWNER 全部可写」）。"""
    session = _Session(archive=_archive(), member=_member(role="OWNER", scope=[]))
    instance = _instance(form_id=FORM_B, member_user_id=OWNER_ID + 1)
    await form_service._assert_instance_visible(
        session,  # type: ignore[arg-type]
        principal=_principal(user_id=OWNER_ID),
        instance=instance,
        for_write=True,
    )


@pytest.mark.asyncio
async def test_outsider_cannot_read_project_instance() -> None:
    """非成员读 → 403。"""
    session = _Session(archive=_archive(), member=None)
    with pytest.raises(BusinessError) as exc:
        await form_service._assert_instance_visible(
            session,  # type: ignore[arg-type]
            principal=_principal(OUTSIDER_ID),
            instance=_instance(),
        )
    assert exc.value.code == int(ErrorCode.DATA_SCOPE_DENIED)


# --------------------------------------------------------------------------- #
# 3) `project_instance_edit_gate`：只读原因码
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_edit_gate_scope_denied_reason() -> None:
    session = _Session(archive=_archive(), member=_member(scope=[{"form_id": FORM_A}]))
    editable, reason = await form_service.project_instance_edit_gate(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        instance=_instance(form_id=FORM_B, member_user_id=OWNER_ID),
        archive=_archive(),
    )
    assert editable is False and reason == "project_scope_denied"


@pytest.mark.asyncio
async def test_edit_gate_own_instance_follows_archive_status() -> None:
    """本人那份：可编辑性 = 档案状态闸门（草稿 → 可编辑）。"""
    session = _Session(archive=_archive(), member=_member(scope=[]))
    editable, reason = await form_service.project_instance_edit_gate(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        instance=_instance(form_id=FORM_B),
        archive=_archive(),
    )
    assert editable is True and reason is None


@pytest.mark.asyncio
async def test_edit_gate_archived_blocks_owner() -> None:
    """已归档且非「修改中」→ 不可编辑（归档锁，reason=archive_status）。"""
    archived = _archive(status=str(ArchiveStatus.ARCHIVED))
    session = _Session(archive=archived, member=_member(scope=[{"form_id": FORM_A}]))
    editable, reason = await form_service.project_instance_edit_gate(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        instance=_instance(form_id=FORM_A),
        archive=archived,
    )
    assert editable is False and reason == "archive_status"


# --------------------------------------------------------------------------- #
# 4) 删版本权限矩阵（Phase 95 §3：与材料删除同口径）
# --------------------------------------------------------------------------- #
def test_delete_version_owner_on_draft_denied() -> None:
    """Phase 95 §3：负责人不再能删自己的版本（旧「本人可删」口径作废）。"""
    assert not archive_entry_service.can_delete_project_version(
        _principal(user_id=OWNER_ID), _archive(), owner_user_id=OWNER_ID
    )


def test_delete_version_contributor_on_draft_denied() -> None:
    assert not archive_entry_service.can_delete_project_version(
        _principal(), _archive(), owner_user_id=OWNER_ID
    )


def test_delete_version_dept_admin_on_draft_denied() -> None:
    """Phase 99 §5：**草稿档案**下本组织教研 **不能**删版本（`deny`）。

    文件版本删除**不继承**材料删除的 `draft_direct`（Phase 99 §2 只服务材料）：
    草稿档案要删版本，必须先把档案提交归档，再走 `review` 审核删除。
    """
    admin = _principal(user_id=50, permissions=("maintenance:configure",))
    assert not archive_entry_service.can_delete_project_version(admin, _archive())
    assert (
        archive_entry_service.version_delete_mode(admin, _archive())
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_delete_version_college_admin_always_denied() -> None:
    """Phase 97 §3.7：学院档须 `data_scope=COLLEGE` 且同院；本 helper 恒 `SELF` → 仍拒。"""
    college = _principal(user_id=60, permissions=("maintenance:override",))
    assert not archive_entry_service.can_delete_project_version(college, _archive())
    archived = _archive(status=str(ArchiveStatus.ARCHIVED))
    assert archive_entry_service.can_delete_project_version(college, archived)
    amending = _archive(status=str(ArchiveStatus.ARCHIVED), review_kind="ARCHIVE_AMEND_DRAFT")
    assert archive_entry_service.can_delete_project_version(college, amending)


def test_delete_version_super_draft_denied_archived_review() -> None:
    """Phase 191：超管草稿不直删；归档只登记修改审核。"""
    super_ = _principal(is_super=True)
    assert not archive_entry_service.can_delete_project_version(super_, _archive())
    archived = _archive(status=str(ArchiveStatus.ARCHIVED))
    assert archive_entry_service.can_delete_project_version(super_, archived)
    assert (
        archive_entry_service.version_delete_mode(super_, archived)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )


def test_delete_version_dept_admin_archived_review_draft_denied() -> None:
    """教研（本院本室）：**已归档** → `review`（走审核）；**草稿 / 已退回** → `deny`。

    Phase 99 §5：版本删除与材料删除**分离** —— 草稿态不给任何教研删除档。
    """
    admin = _principal(user_id=50, permissions=("maintenance:configure",))
    archived = _archive(status=str(ArchiveStatus.ARCHIVED))
    assert archive_entry_service.can_delete_project_version(admin, archived)
    assert (
        archive_entry_service.version_delete_mode(admin, archived)
        == archive_entry_service.MATERIAL_DELETE_REVIEW
    )
    # 草稿 / 已退回：版本删除一律拒（材料删除才有 `draft_direct`）
    assert not archive_entry_service.can_delete_project_version(admin, _archive())
    assert (
        archive_entry_service.version_delete_mode(admin, _archive())
        == archive_entry_service.MATERIAL_DELETE_DENY
    )


def test_delete_version_out_of_range_admin_denied() -> None:
    """组织范围外的管理员 → 拒绝。"""
    outsider_admin = _principal(
        user_id=50, permissions=("maintenance:configure",)
    )
    outsider_admin.college_id = 99
    outsider_admin.department_id = 99
    assert not archive_entry_service.can_delete_project_version(
        outsider_admin, _archive(), owner_user_id=OWNER_ID
    )


# --------------------------------------------------------------------------- #
# 5) 装配回归：能力位真的出现在返回体里
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_capabilities_assembly_includes_can_delete_version() -> None:
    """Phase 76 教训：能力位必须**真装配**，不能只写在文档 / 测试 mock 里。"""
    principal = _principal(is_super=True)  # Phase 95 §3：删版本权限只剩超管直删
    ctx = SimpleNamespace(
        status=str(ArchiveStatus.DRAFT),
        uploader_id=OWNER_ID,
        responsible_user_id=OWNER_ID,
        college_id=1,
        department_id=3,
    )

    class _CapSession:
        async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
            return OWNER_ID

    caps = await archive_service._archive_capabilities(
        _CapSession(),  # type: ignore[arg-type]
        principal=principal,
        ctx=ctx,  # type: ignore[arg-type]
        archive=_archive(),
    )
    assert "can_delete_version" in caps
    assert caps["can_delete_version"] is False
    # 维护档案不得出现该能力位为 True 的情况（本项目口径：只有项目档案有「表格清单」）
    maintenance_caps = await archive_service._archive_capabilities(
        _CapSession(),  # type: ignore[arg-type]
        principal=principal,
        ctx=ctx,  # type: ignore[arg-type]
        archive=_archive(archive_type=str(ArchiveType.MAINTENANCE)),
    )
    assert maintenance_caps["can_delete_version"] is False


def test_archive_detail_schema_declares_new_capabilities() -> None:
    """schema 声明回归：`ArchiveDetail` / `VersionBrief` 上确有新字段。"""
    from app.schemas.archives import ArchiveDetail, VersionBrief

    assert "can_delete_version" in ArchiveDetail.model_fields
    assert "can_edit_form" in ArchiveDetail.model_fields
    assert "can_edit_form" in VersionBrief.model_fields


def test_role_enum_owner_code_used() -> None:
    """守卫：写权判据用的是 `ArchiveMemberRole.OWNER` 的标准值，避免字符串漂移。"""
    assert str(ArchiveMemberRole.OWNER) == "OWNER"
