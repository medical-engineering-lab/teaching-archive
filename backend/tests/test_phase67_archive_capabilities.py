"""Phase 67：档案详情「档案级能力位」回归（口径见 `docs/phase67-archive-detail-ia-v2.md` §6.1）。

本机无 PostgreSQL，直接对纯逻辑层 `archive_service._archive_capabilities` 打桩验证，
不依赖真实数据库：

- `can_edit_metadata`：**2026-10-17 裁决 B2** 起 = 超管 / 被授权（`grant_level=edit`）/
  （`archive:update` 且落在默认数据范围）；再叠「未归档未作废 或 超管」。
  **教师（含本人上传 / 本人负责的档）一律只读** —— 不再有「本人」分支；
- `can_submit_project`：**项目档案** + 非超管 + 可编辑；
- `can_manage_archive`：超管；或 `archive:delete` 且落在**默认**数据范围内；
- `can_review_archive`：审核资格走**审核授权**（`_archive_reviewers`），
  且**仅 `submitted` 状态**才查库（成本控制），自审禁止。
"""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.archive import Archive
from app.models.enums import AccessLevel, ArchiveType, DataScope
from app.schemas.archives import ArchiveDetail
from app.services import archive_service
from app.services.archive_service import ArchiveAccessContext

# 本文件混有同步（schema / 矩阵）与异步（打桩）用例，而 pytest-asyncio 处于严格模式：
# 异步用例逐个 `@pytest.mark.asyncio`，**不要**用模块级 pytestmark（会把同步用例刷成告警）。

ARCHIVE_ID = 151
OWNER_ID = 9
ADMIN_ID = 5
REVIEWER_ID = 41
OUTSIDER_ID = 88


class _FakeSession:
    """本文件只需要 session 存在（查库的 `_archive_reviewers` 一律被打桩）。"""

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本用例不应真的查库")

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        # Phase 82：`_archive_capabilities` 为项目档案新增「取 OWNER」查询 ——
        # 返回 None 即「无负责人」，对既有断言无影响。
        return None


def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = (),
    is_super: bool = False,
    data_scope: DataScope = DataScope.SELF,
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
        data_scope=data_scope,
        is_super=is_super,
    )


def _archive(**overrides: Any) -> Archive:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "教学活动",
        "archive_no": f"P-{ARCHIVE_ID}",
        "category_id": 12,
        "college_id": 1,
        "department_id": 3,
        "year": 2026,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "archive_type": str(ArchiveType.PROJECT),
        "status": "draft",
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


async def _caps(
    principal: Principal, archive: Archive, *, grant_level: str | None = None
) -> dict[str, bool]:
    return await archive_service._archive_capabilities(
        _FakeSession(),  # type: ignore[arg-type]
        principal=principal,
        ctx=_ctx(archive, grant_level=grant_level),
        archive=archive,
    )


@pytest.fixture(autouse=True)
def _no_real_reviewer_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_archive_reviewers` 走真实仓储要打库 —— 单测里只放行 REVIEWER_ID。"""

    async def fake_reviewers(session: Any, archive: Any) -> list[int]:  # noqa: ARG001
        return [REVIEWER_ID]

    monkeypatch.setattr(archive_service, "_archive_reviewers", fake_reviewers)


# --------------------------------------------------------------------------- #
# 1) Schema 契约
# --------------------------------------------------------------------------- #
def test_detail_schema_declares_four_capability_fields() -> None:
    detail = ArchiveDetail(
        id=1,
        name="x",
        archive_no="P-1",
        category_id=1,
        college_id=1,
        department_id=1,
        year=2026,
        responsible_user_id=OWNER_ID,
        uploader_id=OWNER_ID,
        status="draft",
        created_at="2026-10-06T10:00:00",
        updated_at="2026-10-06T10:00:00",
    )
    for name in (
        "can_edit_metadata",
        "can_submit_project",
        "can_manage_archive",
        "can_review_archive",
    ):
        assert getattr(detail, name) is False


# --------------------------------------------------------------------------- #
# 2) can_edit_metadata
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_edit_metadata_follows_update_code_and_status() -> None:
    """2026-10-17 裁决 B2：元数据编辑权 = **管理员 / 被授权人**；**本人（SELF）一律只读**。

    旧断言（`archive:update` 且未归档 → True）在 B2 下**必然反转**：
    `_principal()` 默认 `data_scope=SELF`，正是「教师本人」这个身份。
    """
    # ① 只有 archive:update、数据范围 SELF（普通教师 / 本人负责的档）→ **False**
    updater = _principal(permissions=("archive:update",))
    assert (await _caps(updater, _archive(status="draft")))["can_edit_metadata"] is False
    # ② 同一个人升到**本室**（DEPARTMENT 同室）→ 可改；归档 / 作废除外
    dept = _principal(permissions=("archive:update",), data_scope=DataScope.DEPARTMENT)
    assert (await _caps(dept, _archive(status="draft")))["can_edit_metadata"] is True
    assert (await _caps(dept, _archive(status="archived")))["can_edit_metadata"] is False
    assert (await _caps(dept, _archive(status="void")))["can_edit_metadata"] is False
    # ③ **本院**（COLLEGE 同院）→ 可改
    college = _principal(permissions=("archive:update",), data_scope=DataScope.COLLEGE)
    assert (await _caps(college, _archive(status="draft")))["can_edit_metadata"] is True
    # ④ 超管不受「已归档不可改」限制
    superp = _principal(user_id=1, is_super=True, data_scope=DataScope.ALL)
    assert (await _caps(superp, _archive(status="archived")))["can_edit_metadata"] is True
    # ⑤ 无 archive:update 且无授权 → 否
    assert (await _caps(_principal(), _archive()))["can_edit_metadata"] is False


@pytest.mark.asyncio
async def test_edit_metadata_granted_editor_can_edit() -> None:
    """被授权（`grant_level=edit`）→ 可改元数据，即使只是 SELF 的普通教师。"""
    teacher = _principal(permissions=("archive:update",))
    assert (
        await _caps(teacher, _archive(), grant_level=str(AccessLevel.EDIT))
    )["can_edit_metadata"] is True
    # 只读授权（VIEW）不算：授权是 VIEW 时仍只读
    assert (
        await _caps(teacher, _archive(), grant_level=str(AccessLevel.VIEW))
    )["can_edit_metadata"] is False


@pytest.mark.asyncio
async def test_edit_metadata_teacher_own_archive_is_readonly() -> None:
    """教师**本人负责 / 本人上传**的草稿档 → 元数据只读（B2 的核心裁决）。"""
    owner = _principal()  # user_id=OWNER_ID，正是 archive.uploader_id / responsible_user_id
    assert (await _caps(owner, _archive(status="draft")))["can_edit_metadata"] is False
    # 无 archive:update 的负责人同样只读（不因「本人」而放行）
    assert (
        await _caps(_principal(permissions=()), _archive(status="draft"))
    )["can_edit_metadata"] is False


# --------------------------------------------------------------------------- #
# 3) can_submit_project
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_submit_project_requires_project_type_and_edit_right() -> None:
    owner = _principal()  # 本人是上传人 → can_edit 真
    assert (await _caps(owner, _archive()))["can_submit_project"] is True
    # 非本人且无管理范围 → 否
    assert (
        await _caps(_principal(user_id=OUTSIDER_ID), _archive())
    )["can_submit_project"] is False
    # 已作废不可编辑 → 否
    assert (await _caps(owner, _archive(status="void")))["can_submit_project"] is False
    # 超管免审，不给入口
    superp = _principal(user_id=1, is_super=True, data_scope=DataScope.ALL)
    assert (await _caps(superp, _archive()))["can_submit_project"] is False
    # 维护档案（series_key 非空）即便 archive_type=PROJECT 也不算项目档案
    maintenance = _archive(archive_type=str(ArchiveType.MAINTENANCE), series_key="MAINT:1")
    assert (await _caps(owner, maintenance))["can_submit_project"] is False
    # 带 series_key 的项目档案同样排除（Phase 64 稳定分组键优先）
    project_series = _archive(series_key="MAINT:1")
    assert (await _caps(owner, project_series))["can_submit_project"] is False


@pytest.mark.asyncio
async def test_rejected_project_owner_still_has_submit_capability() -> None:
    """Phase 166：**已退回（`rejected`）的负责人仍有提交能力位** —— 前端「重新提交」的前提。

    后端从头到尾都允许退回后重提：状态闸只认 `ARCHIVE_SUBMITTABLE_STATUSES`（含 `rejected`），
    `can_submit_project` 只看「非审核中 + 非超管 + 可编辑」，**不排除 `rejected`**。
    所以「退回后没有提交入口」的根因只在前端旧条件 `status === 'draft'`；
    这条用例把后端口径钉住，防止有人为了让前端说真话而反过来收紧能力位。
    """
    owner = _principal()
    assert (await _caps(owner, _archive(status="rejected")))["can_submit_project"] is True
    # 审核中不给（否则用户会重复提交）
    assert (await _caps(owner, _archive(status="submitted")))["can_submit_project"] is False
    # 退回 ≠ 谁都能提：不在数据范围 / 不可编辑的人仍是 False（协作人看不到提交按钮）
    assert (
        await _caps(_principal(user_id=OUTSIDER_ID), _archive(status="rejected"))
    )["can_submit_project"] is False


def test_submit_gate_admits_draft_only() -> None:
    """`submit_archive()` 的状态闸 = `ARCHIVE_SUBMITTABLE_STATUSES`，且不硬编码 `draft`。

    本机无 PostgreSQL，无法跑真库的提交流程；这里退一步钉住**判据本身**：
    Phase 200 起集合只剩 `draft`（`rejected` 不再是业务状态，首次提交退回即 `draft`），
    以及「闸门只认这个集合」的源码契约。
    """
    assert set(archive_service.ARCHIVE_SUBMITTABLE_STATUSES) == {"draft"}
    src = inspect.getsource(archive_service.submit_archive)
    assert "archive.status not in ARCHIVE_SUBMITTABLE_STATUSES" in src
    # 服务层不许出现「只认 draft」的硬编码闸门（前端 Phase 166 的根因别在服务层复现）
    assert '"draft"' not in src
    assert "'draft'" not in src


# --------------------------------------------------------------------------- #
# 4) can_manage_archive
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_manage_archive_requires_delete_code_and_default_range() -> None:
    admin = _principal(
        user_id=ADMIN_ID,
        permissions=("archive:delete",),
        data_scope=DataScope.COLLEGE,
    )
    assert (await _caps(admin, _archive()))["can_manage_archive"] is True
    # 跨院 → 否
    cross = _principal(
        user_id=ADMIN_ID,
        permissions=("archive:delete",),
        data_scope=DataScope.COLLEGE,
        college_id=2,
    )
    assert (await _caps(cross, _archive()))["can_manage_archive"] is False
    # 无 archive:delete → 否
    plain = _principal(data_scope=DataScope.COLLEGE)
    assert (await _caps(plain, _archive()))["can_manage_archive"] is False
    # 超管 → 是
    superp = _principal(user_id=1, is_super=True, data_scope=DataScope.ALL)
    assert (await _caps(superp, _archive()))["can_manage_archive"] is True


# --------------------------------------------------------------------------- #
# 5) can_review_archive
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_review_archive_requires_reviewer_grant_and_not_self() -> None:
    reviewer = _principal(
        user_id=REVIEWER_ID,
        permissions=("archive:review",),
        data_scope=DataScope.COLLEGE,
    )
    assert (await _caps(reviewer, _archive(status="submitted")))["can_review_archive"] is True

    # 无审核权 → 否
    assert (
        await _caps(_principal(user_id=REVIEWER_ID, data_scope=DataScope.COLLEGE), _archive(status="submitted"))
    )["can_review_archive"] is False

    # 自审禁止：提交人恰好是本人
    self_submitter = _principal(
        user_id=OWNER_ID,
        permissions=("archive:review",),
        data_scope=DataScope.COLLEGE,
    )
    submitted_by_me = _archive(status="submitted", uploader_id=OWNER_ID)
    assert (await _caps(self_submitter, submitted_by_me))["can_review_archive"] is False

    # 不在审核人授权范围内（_archive_reviewers 不含本人）→ 否
    other = _principal(
        user_id=777,
        permissions=("archive:review",),
        data_scope=DataScope.COLLEGE,
    )
    assert (await _caps(other, _archive(status="submitted")))["can_review_archive"] is False


@pytest.mark.asyncio
async def test_review_capability_only_computed_when_submitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """非 `submitted` 状态不得查审核人集合（详情接口是热路径）。"""
    called: list[int] = []

    async def spy(session: Any, archive: Any) -> list[int]:  # noqa: ARG001
        called.append(1)
        return [REVIEWER_ID]

    monkeypatch.setattr(archive_service, "_archive_reviewers", spy)
    reviewer = _principal(
        user_id=REVIEWER_ID,
        permissions=("archive:review",),
        data_scope=DataScope.COLLEGE,
    )

    for status in ("draft", "archived", "rejected", "void"):
        caps = await _caps(reviewer, _archive(status=status))
        assert caps["can_review_archive"] is False
    assert called == []

    caps = await _caps(reviewer, _archive(status="submitted"))
    assert caps["can_review_archive"] is True
    assert len(called) == 1
