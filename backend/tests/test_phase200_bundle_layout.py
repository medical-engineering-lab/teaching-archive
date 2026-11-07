"""Phase 200 §2C：整档 ZIP 去掉 `档案文件/` 层，只有全档汇总件进 `整档归档件/`。

口径：

```text
{archive_no}_{name}/
  manifest.json                                  ← schema v4
  {用户名}_负责人/…                               ← 根级人员目录（Phase 167，**不动**）
  {用户名}_协作人/…
  整档归档件/{汇总.pdf}                           ← 仅当「有材料组 + 产物是 PDF」
  {档案自己的文件}                                ← 其余档案级文件直接放根目录
```

`档案文件/` 那一层（v3 遗留）**整体取消**。manifest 的 `groups` 结构一字未改，
只加了 `archive_file` / `archive_file_is_aggregate` / `layout` 三个兼容字段并升到 v4。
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

ARCHIVE_ID = 912
ARCHIVE_NO = "M-C-JX-202600-9"
ARCHIVE_NAME = "整档包结构"


# --------------------------------------------------------------------------- #
# 纯函数：汇总件判定 + 落点
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "has_groups,file_name,expected",
    [
        (True, "整档.pdf", True),
        (True, "整档.PDF", True),
        (True, "2026年度整档（终版）.pdf", True),
        # 非 PDF 原件不是「汇总件」：docx / zip / 无扩展名一律放根
        (True, "整档.docx", False),
        (True, "整档.zip", False),
        (True, "整档", False),
        (True, None, False),
        # 没有材料组就没有「汇总」可言：档案级文件就是档案自己的正文
        (False, "整档.pdf", False),
        (False, None, False),
    ],
    ids=[
        "pdf",
        "pdf_upper",
        "pdf_cn_parens",
        "docx",
        "zip",
        "no_ext",
        "none",
        "no_groups_pdf",
        "no_groups_none",
    ],
)
def test_archive_file_is_aggregate(has_groups: bool, file_name: str | None, expected: bool) -> None:
    assert (
        preview_service.bundle_archive_file_is_aggregate(
            has_groups=has_groups, file_name=file_name
        )
        is expected
    )


def test_archive_file_path_uses_aggregate_dir_only_when_aggregate() -> None:
    assert (
        preview_service.bundle_archive_file_path(
            root="R", name="整档.pdf", is_aggregate=True
        )
        == "R/整档归档件/整档.pdf"
    )
    assert (
        preview_service.bundle_archive_file_path(root="R", name="说明.docx", is_aggregate=False)
        == "R/说明.docx"
    )
    for is_aggregate in (True, False):
        path = preview_service.bundle_archive_file_path(
            root="R", name="x.pdf", is_aggregate=is_aggregate
        )
        assert "档案文件/" not in path


def test_bundle_constants() -> None:
    assert preview_service.BUNDLE_SCHEMA_VERSION == 4
    assert preview_service.BUNDLE_AGGREGATE_DIR == "整档归档件"
    # legacy 目录名只留作 manifest 里的说明，不再参与拼路径
    assert preview_service.BUNDLE_LEGACY_ARCHIVE_DIR == "档案文件"


def test_service_never_builds_legacy_archive_dir() -> None:
    """源码层面：不再有把文件塞进 `档案文件/` 的路径拼接。"""
    import inspect

    src = inspect.getsource(preview_service)
    assert "/档案文件/" not in src
    assert "BUNDLE_LEGACY_ARCHIVE_DIR" in src  # 只在 layout.removed_dirs 说明里出现


# --------------------------------------------------------------------------- #
# 端到端：无材料档 → 档案级文件放根目录（不再套 `档案文件/`）
# --------------------------------------------------------------------------- #
class _Res:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = list(rows or [])

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    """无材料档：`scalar`（owner）→ None；`scalars` 依次弹「材料」「附件」「revision」。"""

    def __init__(self) -> None:
        self._bulk: list[list[Any]] = [[], [], []]

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        return _Res(self._bulk.pop(0))


def _principal() -> Principal:
    return Principal(
        user_id=1,
        username="u1",
        real_name="用户1",
        college_id=1,
        department_id=3,
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=True,
    )


def test_empty_material_archive_file_lands_at_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """没有任何材料的档案：`档案文件/` 取消，文件直接放档案根目录。"""
    root = preview_service.sanitize_zip_name(f"{ARCHIVE_NO}_{ARCHIVE_NAME}")
    archive = SimpleNamespace(
        id=ARCHIVE_ID,
        archive_no=ARCHIVE_NO,
        name=ARCHIVE_NAME,
        archive_type=str(ArchiveType.PROJECT),
        status=str(ArchiveStatus.ARCHIVED),
        current_version_id=61,
        uploader_id=1,
        responsible_user_id=1,
        college_id=1,
        department_id=3,
    )
    stored = tmp_path / "archive61.bin"
    stored.write_bytes(b"%PDF-fake")

    async def fake_get_archive(session: Any, archive_id: int) -> Any:
        return archive

    async def fake_gate(session: Any, *, principal: Any, archive: Any) -> tuple[bool, None]:
        return True, None

    async def fake_version(session: Any, version_id: int) -> Any:
        return SimpleNamespace(id=61, file_id=88)

    async def fake_files(session: Any, file_ids: list[int]) -> dict[int, Any]:
        return {88: SimpleNamespace(storage_path="obj/a61", original_name="年度总结.pdf")}

    async def fake_labels(session: Any, ids: Any) -> dict[int, tuple[str, str]]:
        return {}

    async def fake_audit(session: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(archive_service, "_get_archive", fake_get_archive)
    monkeypatch.setattr(archive_service, "can_download_archive", fake_gate)
    monkeypatch.setattr(preview_service.archive_file_repository, "get_version", fake_version)
    monkeypatch.setattr(preview_service.archive_file_repository, "files_by_ids", fake_files)
    monkeypatch.setattr(preview_service.file_service, "object_exists", lambda key: True)
    monkeypatch.setattr(preview_service.file_service, "open_object_path", lambda key: stored)
    monkeypatch.setattr(preview_service.audit_repository, "create_operation_log", fake_audit)

    import app.repositories.user_repository as user_repo_module

    monkeypatch.setattr(user_repo_module, "user_labels", fake_labels)

    payload, filename = asyncio.run(
        preview_service.build_archive_bundle_zip(
            _Session(),  # type: ignore[arg-type]
            principal=_principal(),
            archive_id=ARCHIVE_ID,
        )
    )
    assert filename == f"{root}.zip"

    with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
        names = bundle.namelist()
        manifest = json.loads(bundle.read(f"{root}/manifest.json").decode("utf-8"))

    assert names == [f"{root}/年度总结.pdf", f"{root}/manifest.json"]
    assert not any("档案文件/" in n for n in names)
    assert not any(n.startswith(f"{root}/整档归档件/") for n in names)

    assert manifest["schema_version"] == 4
    assert manifest["groups"] == []
    assert manifest["current_archive_file"] == f"{root}/年度总结.pdf"
    assert manifest["archive_file"] == f"{root}/年度总结.pdf"
    assert manifest["archive_file_is_aggregate"] is False
    assert manifest["layout"] == {
        "version": 4,
        "people_dirs": "root_level",
        "aggregate_dir": None,
        "removed_dirs": ["档案文件"],
    }


def test_manifest_keeps_groups_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    """`groups` 数组的键集合必须保持 v3 原样（老客户端只认它）。"""
    import inspect

    src = inspect.getsource(preview_service.build_archive_bundle_zip)
    assert '"user_id": int(uid)' in src
    assert '"user_name": _display_of(uid)' in src
    assert '"role": role' in src
    assert '"folder": folder' in src
    assert '"materials": materials' in src
