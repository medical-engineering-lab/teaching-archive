"""Phase 107：维护档案「提交」**前置提示** —— 后端契约。

口径见 `docs/phase107-submit-precheck-hint.md`：

- **唯一文案函数** `submit_maintenance_blocked_reason(precheck)` —— 三态：
  没有材料 / 有表格材料未填写 / 仅附件型没有附件；可提交时 `None`；
- `submit_maintenance_archive` 的 400 **复用同一函数**（不再硬编码第二份文案）；
- `ArchiveDetail` 新增 `submit_maintenance_blocked_reason` /
  `submit_maintenance_missing_entry_ids`，**只对维护档案 + 有提交资格**装配。

本机无 PostgreSQL（`conftest.py` 把 `DATABASE_URL` 指向不可用端口），全部用打桩 + monkeypatch。
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.archive import Archive
from app.models.enums import ArchiveStatus, ArchiveType
from app.schemas.archives import ArchiveDetail
from app.services import archive_entry_service as aes
from app.services import archive_service

ARCHIVE_ID = 151
OWNER_ID = 9
OTHER_ID = 77


# --------------------------------------------------------------------------- #
# 打桩
# --------------------------------------------------------------------------- #
def _principal(
    user_id: int = OWNER_ID,
    *,
    permissions: tuple[str, ...] = ("maintenance:self:edit",),
    is_super: bool = False,
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        is_super=is_super,
        permissions=frozenset(permissions),
    )


def _archive(*, status: str = "draft", archive_type: str = "MAINTENANCE") -> Archive:
    archive = Archive(
        id=ARCHIVE_ID,
        name="教学活动",
        archive_no="M-151",
        year=2026,
        category_id=12,
        college_id=1,
        department_id=3,
        responsible_user_id=OWNER_ID,
        uploader_id=OWNER_ID,
        status=status,
        archive_type=archive_type,
        lifecycle_status="active",
    )
    archive.deleted_at = None
    return archive


def _precheck(
    *,
    items: list[Any] | None = None,
    has_form_materials: bool = False,
    all_have_revision: bool = False,
    has_attachments: bool = False,
    missing: list[int] | None = None,
) -> dict[str, Any]:
    return {
        "items": list(items or []),
        "has_form_materials": has_form_materials,
        "all_have_revision": all_have_revision,
        "has_attachments": has_attachments,
        "missing_revision_ids": list(missing or []),
    }


def _detail() -> ArchiveDetail:
    now = dt.datetime(2026, 10, 11, tzinfo=dt.UTC)
    return ArchiveDetail(
        id=ARCHIVE_ID,
        name="教学活动",
        archive_no="M-151",
        category_id=12,
        college_id=1,
        department_id=3,
        year=2026,
        responsible_user_id=OWNER_ID,
        uploader_id=OWNER_ID,
        status=ArchiveStatus.DRAFT,
        created_at=now,
        updated_at=now,
        archive_type=str(ArchiveType.MAINTENANCE),
    )


class _Session:
    """最小假会话 —— 本文件不真的查库（precheck / capabilities 全被打桩）。"""

    async def flush(self) -> None:
        return None


# --------------------------------------------------------------------------- #
# 1) 唯一文案函数：三态 + 可提交
# --------------------------------------------------------------------------- #
def test_blocked_reason_no_material() -> None:
    """① 完全没有材料 → 「还没有材料，无法提交」。"""
    assert aes.submit_maintenance_blocked_reason(_precheck()) == "还没有材料，无法提交"


def test_blocked_reason_unfilled_form_materials() -> None:
    """② 有表格材料且有未填写的 → 「还有 N 份材料未填写，无法提交」。"""
    reason = aes.submit_maintenance_blocked_reason(
        _precheck(
            items=[object(), object()],
            has_form_materials=True,
            all_have_revision=False,
            missing=[701, 702],
        )
    )
    assert reason == "还有 2 份材料未填写，无法提交"


def test_blocked_reason_attachment_only_without_attachment() -> None:
    """③ 只有附件材料且没有附件 → 「还没有上传附件，无法提交」。"""
    reason = aes.submit_maintenance_blocked_reason(
        _precheck(items=[object()], has_form_materials=False, has_attachments=False)
    )
    assert reason == "还没有上传附件，无法提交"


@pytest.mark.parametrize(
    "case",
    [
        # 有表格材料且全部有版本 → 可提交
        dict(items=[object()], has_form_materials=True, all_have_revision=True),
        # 仅附件型但有附件 → 可提交
        dict(items=[object()], has_form_materials=False, has_attachments=True),
    ],
)
def test_blocked_reason_none_when_submittable(case: dict[str, Any]) -> None:
    assert aes.submit_maintenance_blocked_reason(_precheck(**case)) is None


def test_blocked_reason_empty_items_wins_over_attachment_branch() -> None:
    """「完全没有材料」优先于「仅附件无附件」—— 空档案不该说「还没上传附件」。"""
    reason = aes.submit_maintenance_blocked_reason(
        _precheck(items=[], has_form_materials=False, has_attachments=False)
    )
    assert reason == "还没有材料，无法提交"


def test_blocked_reason_is_exported() -> None:
    assert "submit_maintenance_blocked_reason" in aes.__all__


# --------------------------------------------------------------------------- #
# 2) 提交接口的 400 复用同一函数（不再硬编码第二份文案）
# --------------------------------------------------------------------------- #
async def _submit_with_precheck(monkeypatch: pytest.MonkeyPatch, precheck: dict[str, Any]) -> str:
    archive = _archive()

    async def fake_load(_session: Any, _archive_id: int) -> Archive:
        return archive

    async def fake_precheck(_session: Any, *, archive: Archive) -> dict[str, Any]:  # noqa: ARG001
        return precheck

    monkeypatch.setattr(aes, "_load_archive", fake_load)
    monkeypatch.setattr(aes, "maintenance_submit_precheck", fake_precheck)
    with pytest.raises(BusinessError) as exc:
        await aes.submit_maintenance_archive(
            _Session(), principal=_principal(), archive_id=ARCHIVE_ID  # type: ignore[arg-type]
        )
    assert exc.value.code == int(ErrorCode.INVALID_PARAMETER)
    return exc.value.message


@pytest.mark.asyncio
async def test_submit_400_uses_shared_wording_unfilled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有未填写材料 → 400 文案 = 文案函数产出（不再是「没有材料无法提交」）。"""
    message = await _submit_with_precheck(
        monkeypatch,
        _precheck(
            items=[object()],
            has_form_materials=True,
            all_have_revision=False,
            missing=[702, 703],
        ),
    )
    assert message == "还有 2 份材料未填写，无法提交"


@pytest.mark.asyncio
async def test_submit_400_uses_shared_wording_empty_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = await _submit_with_precheck(monkeypatch, _precheck())
    assert message == "还没有材料，无法提交"


@pytest.mark.asyncio
async def test_submit_400_uses_shared_wording_attachment_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = await _submit_with_precheck(
        monkeypatch, _precheck(items=[object()], has_form_materials=False)
    )
    assert message == "还没有上传附件，无法提交"


def test_submit_source_no_hardcoded_wording() -> None:
    """源码审查：那两句**错文案**已从 `submit_maintenance_archive` 里彻底消失。"""
    import inspect

    source = inspect.getsource(aes.submit_maintenance_archive)
    assert "没有材料无法提交" not in source
    assert "没有材料也无法提交" not in source
    assert "submit_maintenance_blocked_reason(precheck)" in source


# --------------------------------------------------------------------------- #
# 3) 详情装配：blocked_reason / missing_entry_ids
# --------------------------------------------------------------------------- #
async def _get_archive(
    monkeypatch: pytest.MonkeyPatch,
    *,
    archive: Archive,
    principal: Principal,
    precheck: dict[str, Any],
) -> ArchiveDetail:
    async def fake_get(_session: Any, _archive_id: int, include_deleted: bool = False) -> Archive:  # noqa: ARG001
        return archive

    async def fake_ctx(*_a: Any, **_k: Any) -> Any:
        return object()

    async def fake_detail(*_a: Any, **_k: Any) -> ArchiveDetail:
        return _detail()

    async def fake_caps(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {}

    async def fake_review_state(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {}

    async def fake_precheck(_session: Any, *, archive: Archive) -> dict[str, Any]:  # noqa: ARG001
        return precheck

    monkeypatch.setattr(archive_service, "_get_archive", fake_get)
    monkeypatch.setattr(archive_service, "_context_for", fake_ctx)
    monkeypatch.setattr(archive_service, "can_view", lambda *a, **k: True)
    monkeypatch.setattr(archive_service, "_to_detail", fake_detail)
    monkeypatch.setattr(archive_service, "_archive_capabilities", fake_caps)
    monkeypatch.setattr(archive_service, "archive_review_state", fake_review_state)
    monkeypatch.setattr(aes, "maintenance_submit_precheck", fake_precheck)
    # 项目档案会走「表格清单」分支 → 一并打桩（本文件只关心提交前置两个字段）
    from app.services import form_service

    async def fake_project_caps(*_a: Any, **_k: Any) -> dict[int, bool]:
        return {}

    async def fake_project_any(*_a: Any, **_k: Any) -> bool:
        return False

    monkeypatch.setattr(form_service, "project_version_capabilities", fake_project_caps)
    monkeypatch.setattr(form_service, "project_can_edit_any_form", fake_project_any)
    return await archive_service.get_archive(
        _Session(),  # type: ignore[arg-type]
        principal=principal,
        archive_id=ARCHIVE_ID,
    )


@pytest.mark.asyncio
async def test_detail_carries_blocked_reason_and_missing_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """维护档案 + 有资格 + 前置不通过 → 两个字段都下发。"""
    detail = await _get_archive(
        monkeypatch,
        archive=_archive(),
        principal=_principal(),
        precheck=_precheck(
            items=[object()],
            has_form_materials=True,
            all_have_revision=False,
            missing=[702, 703],
        ),
    )
    assert detail.submit_maintenance_blocked_reason == "还有 2 份材料未填写，无法提交"
    assert detail.submit_maintenance_missing_entry_ids == [702, 703]


@pytest.mark.asyncio
async def test_detail_blocked_reason_null_when_submittable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """有资格且前置通过 → `blocked_reason=null` 且 `missing_entry_ids=[]`。"""
    detail = await _get_archive(
        monkeypatch,
        archive=_archive(),
        principal=_principal(),
        precheck=_precheck(items=[object()], has_form_materials=True, all_have_revision=True),
    )
    assert detail.submit_maintenance_blocked_reason is None
    assert detail.submit_maintenance_missing_entry_ids == []


@pytest.mark.asyncio
async def test_detail_missing_ids_empty_when_blocked_by_empty_archive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """空档案（无材料）→ 有 reason，但 `missing_entry_ids` 仍是空（没有可高亮的行）。"""
    detail = await _get_archive(
        monkeypatch,
        archive=_archive(),
        principal=_principal(),
        precheck=_precheck(),
    )
    assert detail.submit_maintenance_blocked_reason == "还没有材料，无法提交"
    assert detail.submit_maintenance_missing_entry_ids == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "archive",
    [
        # 无资格：别人（非负责人 / 非管理员）
        None,
        # 无资格：已提交
        _archive(status=str(ArchiveStatus.SUBMITTED)),
        # 无资格：已归档
        _archive(status=str(ArchiveStatus.ARCHIVED)),
        # 无资格：项目档案（不是维护档案）
        _archive(archive_type=str(ArchiveType.PROJECT)),
    ],
)
async def test_detail_matrix_only_for_qualified_maintenance(
    monkeypatch: pytest.MonkeyPatch, archive: Archive | None
) -> None:
    """`can_attempt_submit_maintenance × blocked_reason` 组合矩阵：**无资格一律不下发**。"""
    target = archive if archive is not None else _archive()
    principal = _principal(user_id=OTHER_ID) if archive is None else _principal()
    detail = await _get_archive(
        monkeypatch,
        archive=target,
        principal=principal,
        precheck=_precheck(items=[object()], has_form_materials=False, has_attachments=False),
    )
    assert detail.submit_maintenance_blocked_reason is None
    assert detail.submit_maintenance_missing_entry_ids == []


@pytest.mark.asyncio
async def test_detail_skips_precheck_without_submit_permission(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """没资格时**不该查库**（precheck 不应被调用）—— 避免详情页白付一次查询成本。"""
    called: list[int] = []

    async def fake_precheck(_session: Any, *, archive: Archive) -> dict[str, Any]:  # noqa: ARG001
        called.append(1)
        return _precheck()

    async def fake_get(_session: Any, _archive_id: int, include_deleted: bool = False) -> Archive:  # noqa: ARG001
        return _archive(status=str(ArchiveStatus.ARCHIVED))

    async def fake_ctx(*_a: Any, **_k: Any) -> Any:
        return object()

    async def fake_detail(*_a: Any, **_k: Any) -> ArchiveDetail:
        return _detail()

    async def fake_caps(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {}

    async def fake_review_state(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(archive_service, "_get_archive", fake_get)
    monkeypatch.setattr(archive_service, "_context_for", fake_ctx)
    monkeypatch.setattr(archive_service, "can_view", lambda *a, **k: True)
    monkeypatch.setattr(archive_service, "_to_detail", fake_detail)
    monkeypatch.setattr(archive_service, "_archive_capabilities", fake_caps)
    monkeypatch.setattr(archive_service, "archive_review_state", fake_review_state)
    monkeypatch.setattr(aes, "maintenance_submit_precheck", fake_precheck)

    await archive_service.get_archive(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )
    assert called == []
