"""Phase 192：新建材料预览串档 —— 材料预览目标与整档 PDF 拆分语义。

对应 docs/phase192-material-preview-target.md §三/§六：

1. `_entry_reads()` 不再把 `archive.current_version_id` 当成材料自己的预览目标：
   新增 `entry_pdf_version_id` / `archive_pdf_version_id` / `preview_kind` /
   `preview_target_id` / `preview_blocked_reason`，判定顺序固定——
   自身 PDF → 在线表格实例 → 文件材料附件 → none；
2. `can_preview` 收紧为「有预览目标 AND 可读 AND 非协作人看别人材料」；
3. `pdf_version_id` **保留旧语义**（自身 PDF，项目档负责人回落整档）仅供下载兼容。

桩法沿用 test_phase91 / test_phase100 的队列式 FakeSession（查询顺序）：
0) 项目成员身份（`project_member_read_scope`，仅项目档案；维护档案短路跳过）
1) 版本计数 2) 最新版本 3) 附件计数 4) ArchiveMember 行
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import DataScope
from app.repositories import user_repository
from app.services import archive_entry_service as aes

OWNER_ID = 5
OTHER_ID = 99
ITEM_ID = 11
ARCHIVE_PDF_ID = 555
ENTRY_PDF_ID = 777
INSTANCE_ID = 195


# --------------------------------------------------------------------------- #
# 最小桩（沿用 phase91 / phase100 风格）
# --------------------------------------------------------------------------- #
def _async_return(value: Any):
    async def _f(*args: Any, **kwargs: Any) -> Any:
        return value

    return _f


class _Res:
    """同时支持 .all() / .scalars() / .first() 的最小结果桩。"""

    def __init__(self, rows: Any) -> None:
        self._rows = list(rows)

    def all(self) -> list:
        return list(self._rows)

    def scalars(self) -> "_Res":
        return self

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalar_one(self) -> Any:
        return self._rows[0] if self._rows else 0

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None


class _QueueSession:
    """队列式假 session：execute 按调用顺序弹出预设结果（打空回落空结果）。"""

    def __init__(self, results: list[_Res]) -> None:
        self._queue = list(results)

    async def execute(self, *args: Any, **kwargs: Any) -> _Res:
        if not self._queue:
            return _Res([])
        return self._queue.pop(0)

    async def scalar(self, *args: Any, **kwargs: Any) -> Any:
        res = await self.execute(*args, **kwargs)
        return res.scalar_one_or_none()

    def add(self, obj: Any) -> None:  # pragma: no cover - 读路径用不到
        pass

    async def flush(self) -> None:  # pragma: no cover - 读路径用不到
        pass


def _principal(*, user_id: int = OWNER_ID, super_: bool = False) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name="用户",
        roles=["SUPER_ADMIN"] if super_ else ["TEACHER"],
        permissions=frozenset(),
        data_scope=DataScope.ALL if super_ else DataScope.SELF,
        is_super=super_,
        college_id=None,
        department_id=None,
    )


def _archive(**over: Any) -> SimpleNamespace:
    """项目档案（含整档当前 PDF 字段）；传 archive_type="MAINTENANCE" 变维护档。"""
    base: dict[str, Any] = {
        "id": 7,
        "status": "draft",
        "college_id": 10,
        "department_id": 20,
        "uploader_id": OWNER_ID,
        "responsible_user_id": OWNER_ID,
        "archive_no": "A-001",
        "name": "测试档案",
        "year": 2026,
        "task_item_id": None,
        "maintenance_item_id": None,
        "archive_type": "PROJECT",
        "archive_mode": "FORM_ONLY",
        "review_kind": None,
        "review_submitter_id": None,
        "current_version_id": None,
        "updated_at": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _item(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": ITEM_ID,
        "archive_id": 7,
        "user_id": OWNER_ID,
        "form_id": None,
        "form_instance_id": None,
        "year": 2026,
        "term": 1,
        "status": "draft",
        "deadline": None,
        "remark": None,
        "title": "材料A",
        "entry_no": None,
        "submitted_at": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _rev(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": 101,
        "maintenance_item_id": ITEM_ID,
        "revision_no": 1,
        "change_type": "save",
        "created_by": OWNER_ID,
        "created_at": None,
        "pdf_version_id": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _wire_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        user_repository,
        "user_labels",
        _async_return(
            {OWNER_ID: ("wang", "王老师"), OTHER_ID: ("li", "李老师")}
        ),
    )


def _entry_rows(
    monkeypatch: pytest.MonkeyPatch,
    *,
    archive: SimpleNamespace,
    items: list[SimpleNamespace],
    revisions: list[SimpleNamespace] | None = None,
    attach_counts: list[tuple[int, int]] | None = None,
    member_scope: list[tuple[str, str]] | None = None,
    members: list[SimpleNamespace] | None = None,
) -> list[dict[str, Any]]:
    """按 _entry_reads 的查询顺序排队列（维护档案首查短路 → 不入队成员身份）。"""
    _wire_labels(monkeypatch)
    queue: list[_Res] = []
    if str(archive.archive_type) == "PROJECT":
        queue.append(_Res(list(member_scope or [])))
    queue.append(_Res([(int(i.id), 1) for i in items if revisions]))
    queue.append(_Res(list(revisions or [])))
    queue.append(_Res(list(attach_counts or [])))
    queue.append(_Res(list(members or [])))
    return asyncio.run(
        aes._entry_reads(
            _QueueSession(queue),  # type: ignore[arg-type]
            principal=_principal(),
            archive=archive,
            items=items,
        )
    )


def _member(user_id: int = OTHER_ID, role: str = "CONTRIBUTOR") -> SimpleNamespace:
    return SimpleNamespace(id=31, archive_id=7, user_id=user_id, role=role, status="ready")


# --------------------------------------------------------------------------- #
# §六 1：项目材料有自身 PDF → entry_pdf（且不被整档 PDF 抢走）
# --------------------------------------------------------------------------- #
def test_entry_pdf_wins_over_archive_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(current_version_id=ARCHIVE_PDF_ID)
    rev = _rev(pdf_version_id=ENTRY_PDF_ID, change_type=aes.CHANGE_SUBMIT)
    (row,) = _entry_rows(monkeypatch, archive=archive, items=[_item()], revisions=[rev])
    assert row["preview_kind"] == "entry_pdf"
    assert row["preview_target_id"] == ENTRY_PDF_ID
    assert row["entry_pdf_version_id"] == ENTRY_PDF_ID
    assert row["archive_pdf_version_id"] == ARCHIVE_PDF_ID
    assert row["can_preview"] is True
    assert row["preview_blocked_reason"] is None


# --------------------------------------------------------------------------- #
# §六 2：项目材料只有 form_instance_id → form_instance
# --------------------------------------------------------------------------- #
def test_form_instance_kind_when_no_own_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(current_version_id=ARCHIVE_PDF_ID)
    (row,) = _entry_rows(
        monkeypatch, archive=archive, items=[_item(form_id=81, form_instance_id=INSTANCE_ID)]
    )
    assert row["preview_kind"] == "form_instance"
    assert row["preview_target_id"] == INSTANCE_ID
    assert row["entry_pdf_version_id"] is None
    assert row["can_preview"] is True


# --------------------------------------------------------------------------- #
# §六 3：新建材料无 PDF、无实例 → none + can_preview=False + 原因二分
# --------------------------------------------------------------------------- #
def test_new_form_material_without_content_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(current_version_id=ARCHIVE_PDF_ID)
    (row,) = _entry_rows(monkeypatch, archive=archive, items=[_item(form_id=81)])
    assert row["preview_kind"] == "none"
    assert row["preview_target_id"] is None
    assert row["can_preview"] is False
    assert row["preview_blocked_reason"] == "该材料尚未填写内容"


def test_new_file_material_without_upload_is_none(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(current_version_id=ARCHIVE_PDF_ID)
    (row,) = _entry_rows(monkeypatch, archive=archive, items=[_item(form_id=None)])
    assert row["preview_kind"] == "none"
    assert row["can_preview"] is False
    assert row["preview_blocked_reason"] == "该材料还没有上传文件"


# --------------------------------------------------------------------------- #
# §六 4：整档 PDF 存在、但材料没有自己的 PDF → 绝不进入 entry_pdf
# --------------------------------------------------------------------------- #
def test_archive_pdf_never_becomes_entry_preview(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(current_version_id=ARCHIVE_PDF_ID)
    (row,) = _entry_rows(monkeypatch, archive=archive, items=[_item(form_id=81)])
    assert row["preview_kind"] != "entry_pdf"
    assert row["preview_target_id"] != ARCHIVE_PDF_ID
    assert row["entry_pdf_version_id"] is None


# --------------------------------------------------------------------------- #
# §六 5：文件材料有附件 → material_file（目标 = 材料本身）
# --------------------------------------------------------------------------- #
def test_material_file_with_attachments(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive()
    (row,) = _entry_rows(
        monkeypatch,
        archive=archive,
        items=[_item(form_id=None)],
        attach_counts=[(ITEM_ID, 1)],
    )
    assert row["preview_kind"] == "material_file"
    assert row["preview_target_id"] == ITEM_ID
    assert row["can_preview"] is True
    assert row["preview_blocked_reason"] is None


# --------------------------------------------------------------------------- #
# §六 6：协作人看别人材料 → 无预览（即使对方材料有目标）
# --------------------------------------------------------------------------- #
def test_contributor_cannot_preview_other_member_material(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(current_version_id=ARCHIVE_PDF_ID)
    (row,) = _entry_rows(
        monkeypatch,
        archive=archive,
        items=[_item(user_id=OTHER_ID, form_id=81, form_instance_id=INSTANCE_ID)],
        member_scope=[("CONTRIBUTOR", "ready")],
        members=[_member()],
    )
    # 目标仍如实下发（form_instance），但能力位关死、原因写明
    assert row["preview_kind"] == "form_instance"
    assert row["can_preview"] is False
    assert row["preview_blocked_reason"] == "无权预览该材料内容"
    assert row["archive_pdf_version_id"] is None  # 协作人受限视角不下发整档 PDF


# --------------------------------------------------------------------------- #
# §六 7：维护档案原有预览逻辑不变（自身 PDF → form_instance → material_file）
# --------------------------------------------------------------------------- #
def test_maintenance_archive_own_pdf_still_entry_pdf(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(archive_type="MAINTENANCE")
    rev = _rev(pdf_version_id=ENTRY_PDF_ID)
    (row,) = _entry_rows(monkeypatch, archive=archive, items=[_item()], revisions=[rev])
    assert row["preview_kind"] == "entry_pdf"
    assert row["preview_target_id"] == ENTRY_PDF_ID
    assert row["archive_pdf_version_id"] is None  # 维护档案无整档 PDF 概念


def test_maintenance_archive_instance_still_form_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    archive = _archive(archive_type="MAINTENANCE")
    (row,) = _entry_rows(
        monkeypatch, archive=archive, items=[_item(form_id=2, form_instance_id=INSTANCE_ID)]
    )
    assert row["preview_kind"] == "form_instance"
    assert row["can_preview"] is True


# --------------------------------------------------------------------------- #
# §六 8：pdf_version_id 整档下载兼容行为不变（预览收紧不得波及下载）
# --------------------------------------------------------------------------- #
def test_pdf_version_id_download_fallback_intact(monkeypatch: pytest.MonkeyPatch) -> None:
    archive = _archive(current_version_id=ARCHIVE_PDF_ID)
    (row,) = _entry_rows(monkeypatch, archive=archive, items=[_item(form_id=81)])
    # 下载兼容：负责人行的 pdf_version_id 仍回落整档（Phase 105 语义原样保留）
    assert row["pdf_version_id"] == ARCHIVE_PDF_ID
    # 但预览不再认它：新材料没有目标 → 不给预览
    assert row["preview_kind"] == "none"
    assert row["can_preview"] is False


def test_pdf_version_id_contributor_isolation_intact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """协作人（即便看自己材料）依旧拿不到整档 PDF 回落（Phase 100 口径不变）。"""
    archive = _archive(current_version_id=ARCHIVE_PDF_ID)
    (row,) = _entry_rows(
        monkeypatch,
        archive=archive,
        items=[_item(user_id=OWNER_ID, form_id=81, form_instance_id=INSTANCE_ID)],
        member_scope=[("CONTRIBUTOR", "ready")],
        members=[_member(user_id=OWNER_ID)],
    )
    assert row["pdf_version_id"] is None
    assert row["archive_pdf_version_id"] is None
    # 自己的材料 + 有实例 → 预览自己的实例内容（不受影响）
    assert row["preview_kind"] == "form_instance"
    assert row["can_preview"] is True
