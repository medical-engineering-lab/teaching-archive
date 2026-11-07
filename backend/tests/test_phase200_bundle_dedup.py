"""Phase 200 §2C.1：`current_version` 其实是材料 PDF 时整条跳过（档案 285 那种重复）。

背景（方案 §2.1）：档案 285 的 `current_version_id = 18` 指向的
`2025-2026_全学年_81_发表科技论文、译文_王海峰.pdf` **不是**整档汇总件，
而是材料 432（`form_instance_id = 415`）渲染出来的 PDF。2C 只是把
`档案文件/` 那一层删了，副本仍然存在 —— 材料目录一份、档案根级一份。

本步口径：

- `archive_version.source_ref.form_instance_id` 命中**本次已打包**的材料
  → 档案级文件**整条跳过**，manifest 写 `current_version_omitted`;
- 命不中（没有 `form_instance_id`、指向别的材料、或那份材料这次没打进去）
  → 档案级文件照旧处理，**一份都不能少**（宁可重复，不能丢内容）。
"""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import archive_service, preview_service

import app.services.form_pdf_service as form_pdf_module

ARCHIVE_ID = 285
ARCHIVE_NO = "M-C-KY-202500-81"
ARCHIVE_NAME = "王海峰教学档案"


# --------------------------------------------------------------------------- #
# 纯函数：命中判定
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "source_ref,bundled,expected",
    [
        ({"form_instance_id": 415}, {415: 432}, 432),
        ({"form_pdf_id": 18, "form_instance_id": 415}, {415: 432}, 432),
        # 字符串数字也认（JSON 里的值不保证是 int）
        ({"form_instance_id": "415"}, {415: 432}, 432),
        # 指向别的材料 → 不是副本
        ({"form_instance_id": 999}, {415: 432}, None),
        # 该材料这次没打进包（渲染失败等）→ 不当副本，档案级文件必须保留
        ({"form_instance_id": 415}, {416: 433}, None),
        # 缺键 / 空值 / 非法值 / 非 dict
        ({"form_pdf_id": 18}, {415: 432}, None),
        ({"form_instance_id": None}, {415: 432}, None),
        ({"form_instance_id": "abc"}, {415: 432}, None),
        ({"form_instance_id": 0}, {415: 432}, None),
        ({"form_instance_id": -1}, {415: 432}, None),
        (None, {415: 432}, None),
        ("not-a-dict", {415: 432}, None),
        ({"form_instance_id": 415}, {}, None),
    ],
    ids=[
        "hit",
        "hit_with_form_pdf",
        "hit_str_value",
        "miss_other_instance",
        "hit_but_not_bundled",
        "no_key",
        "none_value",
        "garbage_value",
        "zero",
        "negative",
        "source_ref_none",
        "source_ref_not_dict",
        "empty_bundled",
    ],
)
def test_duplicate_material_matrix(
    source_ref: Any, bundled: dict[int, int], expected: int | None
) -> None:
    assert (
        preview_service.bundle_archive_file_duplicate_material(
            source_ref=source_ref, bundled_instances=bundled
        )
        == expected
    )


def test_omit_reason_constant() -> None:
    assert preview_service.BUNDLE_OMIT_DUPLICATE_MATERIAL == "duplicate_material_file"


def test_service_consults_source_ref_before_touching_the_file() -> None:
    """跳过判定必须在 `files_by_ids()` **之前** —— 否则白查一次文件表。"""
    import inspect

    src = inspect.getsource(preview_service.build_archive_bundle_zip)
    dup_at = src.index("bundle_archive_file_duplicate_material(")
    files_at = src.index("archive_file_repository.files_by_ids(session, [version.file_id])")
    assert dup_at < files_at
    assert "current_version_omitted" in src


# --------------------------------------------------------------------------- #
# 端到端：档案 285 的精确结构
# --------------------------------------------------------------------------- #
class _Res:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = list(rows or [])

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    """`scalar` → 负责人；`scalars` 依次弹「材料」「附件」「revision」。"""

    def __init__(self, items: list[Any], revisions: list[Any]) -> None:
        self._bulk: list[list[Any]] = [items, [], revisions]

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return 1

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        return _Res(self._bulk.pop(0) if self._bulk else [])


def _principal() -> Principal:
    return Principal(
        user_id=1,
        username="wanghaifeng",
        real_name="王海峰",
        college_id=1,
        department_id=3,
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=True,
    )


def _item(material_id: int, user_id: int, instance_id: int, title: str) -> Any:
    return SimpleNamespace(
        id=material_id,
        user_id=user_id,
        form_id=100 + material_id,
        form_instance_id=instance_id,
        title=title,
        status="submitted",
    )


def _rev(rev_id: int, material_id: int) -> Any:
    return SimpleNamespace(
        id=rev_id,
        maintenance_item_id=material_id,
        revision_no=1,
        change_type="submit",
        pdf_version_id=None,
        title=None,
    )


ARCHIVE_285_ITEMS = [
    _item(432, 1, 415, "发表科技论文、译文"),
    _item(433, 2, 416, "科研项目"),
    _item(434, 3, 417, "学术交流"),
]
ARCHIVE_285_REVS = [_rev(901, 432), _rev(902, 433), _rev(903, 434)]
ARCHIVE_285_LABELS = {
    1: ("wanghaifeng", "王海峰"),
    2: ("liufang", "刘芳"),
    3: ("zhouhaiyan", "周海燕"),
}


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    *,
    tmp_path: Path,
    source_ref: dict[str, Any] | None,
    archive_file_name: str = "2025-2026_全学年_81_发表科技论文、译文_王海峰.pdf",
    fail_revision_ids: tuple[int, ...] = (),
    expect_files_by_ids_call: bool = True,
) -> list[str]:
    """挂桩；返回 `files_by_ids` 的调用记录（用于断言「跳过发生在查文件之前」）。"""
    archive = SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no=ARCHIVE_NO,
        name=ARCHIVE_NAME,
        archive_type=str(ArchiveType.PROJECT),
        status=str(ArchiveStatus.ARCHIVED),
        current_version_id=18,
        uploader_id=1,
        responsible_user_id=1,
        college_id=1,
        department_id=3,
    )
    stored = tmp_path / "archive18.pdf"
    stored.write_bytes(b"%PDF-archive-18")
    calls: list[str] = []

    async def fake_get_archive(session: Any, archive_id: int) -> Any:
        return archive

    async def fake_gate(session: Any, *, principal: Any, archive: Any) -> tuple[bool, None]:
        return True, None

    async def fake_version(session: Any, version_id: int) -> Any:
        return SimpleNamespace(id=18, file_id=88, source_ref=source_ref)

    async def fake_files(session: Any, file_ids: list[int]) -> dict[int, Any]:
        calls.append("files_by_ids")
        return {88: SimpleNamespace(storage_path="obj/a18", original_name=archive_file_name)}

    async def fake_render(session: Any, **kwargs: Any) -> tuple[bytes, str, str]:
        if int(kwargs["revision_id"]) in fail_revision_ids:
            raise RuntimeError("渲染失败：模板缺字段")
        return b"%PDF-material", "material.pdf", "rendered"

    async def fake_labels(session: Any, ids: Any) -> dict[int, tuple[str, str]]:
        return dict(ARCHIVE_285_LABELS)

    async def fake_audit(session: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(archive_service, "_get_archive", fake_get_archive)
    monkeypatch.setattr(archive_service, "can_download_archive", fake_gate)
    monkeypatch.setattr(preview_service.archive_file_repository, "get_version", fake_version)
    monkeypatch.setattr(preview_service.archive_file_repository, "files_by_ids", fake_files)
    monkeypatch.setattr(form_pdf_module, "render_revision_pdf", fake_render)
    monkeypatch.setattr(preview_service.file_service, "object_exists", lambda key: True)
    monkeypatch.setattr(preview_service.file_service, "open_object_path", lambda key: stored)
    monkeypatch.setattr(preview_service.audit_repository, "create_operation_log", fake_audit)

    import app.repositories.user_repository as user_repo_module

    monkeypatch.setattr(user_repo_module, "user_labels", fake_labels)
    if not expect_files_by_ids_call:
        calls.clear()
    return calls


def _run_bundle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    source_ref: dict[str, Any] | None,
    fail_revision_ids: tuple[int, ...] = (),
    items: list[Any] | None = None,
    revisions: list[Any] | None = None,
) -> tuple[list[str], dict[str, Any], list[str], str]:
    calls = _patch(
        monkeypatch,
        tmp_path=tmp_path,
        source_ref=source_ref,
        fail_revision_ids=fail_revision_ids,
        expect_files_by_ids_call=False,
    )
    payload, filename = asyncio.run(
        preview_service.build_archive_bundle_zip(
            _Session(items or ARCHIVE_285_ITEMS, revisions or ARCHIVE_285_REVS),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
        )
    )
    root = preview_service.sanitize_zip_name(f"{ARCHIVE_NO}_{ARCHIVE_NAME}")
    with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
        names = bundle.namelist()
        manifest = json.loads(bundle.read(f"{root}/manifest.json").decode("utf-8"))
    return names, manifest, calls, root


def test_archive_285_exact_structure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """档案 285：**只剩三份材料 PDF**，`current_version` 副本整条跳过。"""
    names, manifest, calls, root = _run_bundle(
        monkeypatch,
        tmp_path,
        source_ref={"form_pdf_id": 18, "form_instance_id": 415, "revision_no": 3},
    )

    assert names == [
        f"{root}/王海峰_负责人/发表科技论文、译文.pdf",
        f"{root}/刘芳_协作人/科研项目.pdf",
        f"{root}/周海燕_协作人/学术交流.pdf",
        f"{root}/manifest.json",
    ]
    # 不再有第二份副本，也不再有空的 整档归档件/ 目录
    assert not any("整档归档件/" in n for n in names)
    assert not any("档案文件/" in n for n in names)
    assert not any("2025-2026_全学年_81_发表科技论文、译文_王海峰" in n for n in names)

    # 判定在查文件表之前完成（跳过的那个版本根本没去读 archive_file）
    assert calls == []

    assert manifest["current_version_omitted"] == {
        "version_id": 18,
        "reason": "duplicate_material_file",
        "material_id": 432,
        "form_instance_id": 415,
    }
    assert manifest["current_archive_file"] is None
    assert manifest["archive_file"] is None
    assert manifest["archive_file_is_aggregate"] is False
    assert manifest["layout"]["aggregate_dir"] is None
    assert manifest["schema_version"] == 4
    # `groups` 结构保持 v3 原样
    assert [g["folder"] for g in manifest["groups"]] == [
        "王海峰_负责人",
        "刘芳_协作人",
        "周海燕_协作人",
    ]
    assert [m["material_id"] for g in manifest["groups"] for m in g["materials"]] == [
        432,
        433,
        434,
    ]


def test_archive_285_keeps_current_version_when_duplicate_material_failed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """材料 432 的 PDF 渲染失败 → 档案级文件**必须保留**（宁可重复，不能丢内容）。"""
    names, manifest, _calls, root = _run_bundle(
        monkeypatch,
        tmp_path,
        source_ref={"form_pdf_id": 18, "form_instance_id": 415},
        fail_revision_ids=(901,),
    )

    assert manifest["current_version_omitted"] is None
    assert manifest["current_archive_file"] == (
        f"{root}/整档归档件/2025-2026_全学年_81_发表科技论文、译文_王海峰.pdf"
    )
    assert any("整档归档件/" in n and n.endswith("王海峰.pdf") for n in names)
    assert any(m["material_id"] == 432 for m in manifest["missing"])
    assert f"{root}/刘芳_协作人/科研项目.pdf" in names


def test_current_version_without_form_instance_id_is_kept(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """没有 `form_instance_id`（真正的 legacy 档案级文件）→ 照旧进 `整档归档件/`。"""
    names, manifest, _calls, root = _run_bundle(
        monkeypatch, tmp_path, source_ref={"form_pdf_id": 18}
    )

    assert manifest["current_version_omitted"] is None
    assert manifest["archive_file_is_aggregate"] is True
    assert manifest["archive_file"] == (
        f"{root}/整档归档件/2025-2026_全学年_81_发表科技论文、译文_王海峰.pdf"
    )


def test_duplicate_detection_needs_material_entry_not_just_membership(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`form_instance_id` 命中但那份材料不在本档案 → 不算副本，文件保留。"""
    other_items = [
        _item(433, 2, 416, "科研项目"),
        _item(434, 3, 417, "学术交流"),
    ]
    other_revs = [_rev(902, 433), _rev(903, 434)]
    names, manifest, _calls, root = _run_bundle(
        monkeypatch,
        tmp_path,
        source_ref={"form_instance_id": 415},
        items=other_items,
        revisions=other_revs,
    )

    assert manifest["current_version_omitted"] is None
    assert manifest["current_archive_file"] is not None
    assert any("王海峰.pdf" in n for n in names)
