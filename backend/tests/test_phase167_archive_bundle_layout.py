"""Phase 167：整档 ZIP 改为「归档材料平铺 + manifest v3」。

口径见 `docs/phase167-bundle-download-layout.md`。本文件钉住六件事：

1. **平铺目录**：`{用户名}_负责人/` / `{用户名}_协作人/` 下直接是文件，
   不再有 `{材料id}_{材料名}/` 目录、不再有 `attachments/`；
2. **表格材料取 PDF**：最新 `submit` revision 的存量 PDF → 没有则
   `render_revision_pdf()` 现渲染（新数据 `pdf_version_id` 恒 NULL）；
   没有 `submit` 回退最新 `save`（manifest 标 `fallback_save`）；
3. **文件材料给原件**：保留原名与原格式，不转 PDF；
4. **同名冲突**：`发展史_材料1105.pdf`；
5. **缺失不阻断**：单条进 `manifest.missing`，其它照常；**全部缺失**才抛业务错误；
6. **manifest 与 ZIP 逐条一致**：`groups[].materials[].file` 相对路径能在 ZIP 里逐条找到。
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
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import archive_service, form_pdf_service, preview_service

ARCHIVE_ID = 704
ARCHIVE_NO = "M-C-JX-202500-1"
ARCHIVE_NAME = "学院、教研室历届负责人"


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
class _Res:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self._rows = list(rows or [])

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    """`scalar` 恒返回 owner_id；`scalars` 按调用顺序弹：材料 / 附件 / 版本 / 存量版本。"""

    def __init__(self, *, owner_id: int | None = None, bulk: list[Any] | None = None) -> None:
        self.owner_id = owner_id
        self._bulk = list(bulk or [])

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self.owner_id

    async def scalars(self, stmt: Any) -> Any:  # noqa: ARG002
        if not self._bulk:
            raise AssertionError("scalars 队列已空：查询次数与预期不符")
        return _Res(self._bulk.pop(0))


def _principal(*, user_id: int = 1, is_super: bool = True) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(),
        data_scope=DataScope.ALL,
        is_super=is_super,
    )


def _archive(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "archive_no": ARCHIVE_NO,
        "name": ARCHIVE_NAME,
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": str(ArchiveStatus.ARCHIVED),
        "current_version_id": None,
        "uploader_id": 1,
        "responsible_user_id": 1,
        "college_id": 1,
        "department_id": 3,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _item(*, item_id: int, user_id: int, title: str | None, form_id: int | None = 88):
    return SimpleNamespace(
        id=item_id,
        archive_id=ARCHIVE_ID,
        user_id=user_id,
        form_id=form_id,
        form_instance_id=195 if form_id else None,
        title=title,
        entry_no=None,
        status="finalized",
    )


def _rev(*, rev_id: int, revision_no: int, change_type: str, pdf_version_id: int | None = None):
    return SimpleNamespace(
        id=rev_id,
        maintenance_item_id=None,  # 由调用方回填
        revision_no=revision_no,
        change_type=change_type,
        pdf_version_id=pdf_version_id,
        title=None,
    )


def _att(att_id: int, *, item_id: int, file_name: str, storage_path: str):
    return SimpleNamespace(
        id=att_id,
        maintenance_item_id=item_id,
        file_name=file_name,
        storage_path=storage_path,
        deleted_at=None,
    )


class _Wire:
    """把服务层的几个外部依赖一次挂好，并记录渲染调用。"""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, archive: Any) -> None:
        self.archive = archive
        self.objects: dict[str, Path] = {}
        self.files: dict[int, Any] = {}
        self.versions: dict[int, Any] = {}
        self.labels: dict[int, tuple[str | None, str | None]] = {}
        self.render_calls: list[int] = []
        self.render_error: Exception | None = None
        self.render_bytes = b"%PDF-rendered"

        async def fake_get_archive(session: Any, archive_id: int) -> Any:
            return self.archive

        async def fake_gate(session: Any, *, principal: Any, archive: Any) -> tuple[bool, None]:
            return True, None

        async def fake_labels(session: Any, ids: Any) -> dict[int, tuple[str, str]]:
            return {int(k): v for k, v in self.labels.items()}

        async def fake_files(session: Any, file_ids: list[int]) -> dict[int, Any]:
            return {int(i): self.files[int(i)] for i in file_ids if int(i) in self.files}

        async def fake_version(session: Any, version_id: int) -> Any:
            return self.versions.get(int(version_id))

        async def fake_render(
            session: Any, *, principal: Any, revision_id: int
        ) -> tuple[bytes, str, bool]:
            self.render_calls.append(int(revision_id))
            if self.render_error is not None:
                raise self.render_error
            return self.render_bytes, "rendered.pdf", False

        async def fake_audit(session: Any, **kwargs: Any) -> None:
            return None

        monkeypatch.setattr(archive_service, "_get_archive", fake_get_archive)
        monkeypatch.setattr(archive_service, "can_download_archive", fake_gate)
        monkeypatch.setattr(preview_service.archive_file_repository, "files_by_ids", fake_files)
        monkeypatch.setattr(preview_service.archive_file_repository, "get_version", fake_version)
        monkeypatch.setattr(preview_service.audit_repository, "create_operation_log", fake_audit)
        monkeypatch.setattr(preview_service.file_service, "object_exists", self.object_exists)
        monkeypatch.setattr(preview_service.file_service, "open_object_path", self.object_path)
        monkeypatch.setattr(form_pdf_service, "render_revision_pdf", fake_render)

        import app.repositories.user_repository as user_repo_module

        monkeypatch.setattr(user_repo_module, "user_labels", fake_labels)

    def add_object(self, key: str, tmp_path: Path, body: bytes = b"body") -> Path:
        path = tmp_path / key.replace("/", "_")
        path.write_bytes(body)
        self.objects[key] = path
        return path

    def object_exists(self, key: str) -> bool:
        return key in self.objects

    def object_path(self, key: str) -> Path:
        return self.objects[key]

    def add_file(self, file_id: int, *, storage_path: str, original_name: str) -> None:
        self.files[int(file_id)] = SimpleNamespace(
            id=int(file_id), storage_path=storage_path, original_name=original_name
        )


def _run(session: _Session, *, principal: Any | None = None) -> tuple[bytes, str]:
    return asyncio.run(
        preview_service.build_archive_bundle_zip(
            session,  # type: ignore[arg-type]
            principal=principal or _principal(),
            archive_id=ARCHIVE_ID,
        )
    )


def _root() -> str:
    return preview_service.sanitize_zip_name(f"{ARCHIVE_NO}_{ARCHIVE_NAME}")


def _open(payload: bytes) -> tuple[list[str], dict[str, Any]]:
    root = _root()
    with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
        names = bundle.namelist()
        manifest = json.loads(bundle.read(f"{root}/manifest.json").decode("utf-8"))
    return names, manifest


# --------------------------------------------------------------------------- #
# 0) 纯函数：命名规则
# --------------------------------------------------------------------------- #
def test_member_name_prefers_real_name_then_username_then_id() -> None:
    assert preview_service.bundle_member_name(
        username="zhangsan", real_name="张三", user_id=9
    ) == "张三"
    assert preview_service.bundle_member_name(
        username="zhangsan", real_name=None, user_id=9
    ) == "zhangsan"
    assert preview_service.bundle_member_name(username="", real_name="  ", user_id=9) == "#9"


def test_group_folder_same_name_gets_user_id_suffix() -> None:
    names: set[str] = set()
    folders: set[str] = set()
    first = preview_service.bundle_group_folder(
        display_name="张三", role="OWNER", user_id=9, taken_names=names, taken_folders=folders
    )
    second = preview_service.bundle_group_folder(
        display_name="张三",
        role="COLLABORATOR",
        user_id=10086,
        taken_names=names,
        taken_folders=folders,
    )
    assert first == "张三_负责人"
    # 同名（哪怕角色不同）→ 第二个人补用户 ID，目录不重名
    assert second == "张三_10086_协作人"


def test_file_name_collision_uses_material_id() -> None:
    taken: set[str] = set()
    assert (
        preview_service.bundle_file_name(
            stem="发展史", extension="pdf", material_id=1103, taken=taken
        )
        == "发展史.pdf"
    )
    # 同名第二份 → `_材料{id}`
    assert (
        preview_service.bundle_file_name(
            stem="发展史", extension="pdf", material_id=1105, taken=taken
        )
        == "发展史_材料1105.pdf"
    )
    # 同一份材料的第二个文件 → 再补序号
    assert (
        preview_service.bundle_file_name(
            stem="发展史", extension="pdf", material_id=1105, taken=taken
        )
        == "发展史_材料1105_2.pdf"
    )


def test_file_name_does_not_double_extension() -> None:
    taken: set[str] = set()
    assert (
        preview_service.bundle_file_name(
            stem="截图.PNG", extension="png", material_id=1, taken=taken
        )
        == "截图.png"
    )


def test_pick_form_revision_prefers_latest_submit_then_save() -> None:
    save_old = _rev(rev_id=1, revision_no=1, change_type="save")
    sub3 = _rev(rev_id=2, revision_no=3, change_type="submit")
    sub4 = _rev(rev_id=3, revision_no=4, change_type="submit")
    rev, kind = preview_service.pick_form_revision([save_old, sub3, sub4])
    assert (rev.id, kind) == (3, "submit")

    # 没有 submit → 回退最新 save
    rev, kind = preview_service.pick_form_revision([save_old])
    assert (rev.id, kind) == (1, "save")

    # 什么都没有
    assert preview_service.pick_form_revision([]) == (None, None)


# --------------------------------------------------------------------------- #
# 1) archive 704 现场：只有表格、无存量 PDF
# --------------------------------------------------------------------------- #
def test_table_only_material_is_rendered_flat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """archive 704：revision 1396 = submit v4，`pdf_version_id` 为 NULL → 现渲染。"""
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {1: ("1", None)}
    item = _item(item_id=1103, user_id=1, title="学院、教研室历届负责人")
    rev = _rev(rev_id=1396, revision_no=4, change_type="submit")
    rev.maintenance_item_id = 1103

    session = _Session(owner_id=None, bulk=[[item], [], [rev], []])
    payload, filename = _run(session)

    names, manifest = _open(payload)
    root = _root()
    expected = f"{root}/1_协作人/学院、教研室历届负责人.pdf"
    assert filename == f"{root}.zip"
    assert names == [expected, f"{root}/manifest.json"]
    # 关键：渲染用的是 revision 1396（不是靠 pdf_version_id）
    assert wire.render_calls == [1396]
    assert manifest["schema_version"] == 4
    group = manifest["groups"][0]
    assert group["folder"] == "1_协作人"
    assert group["role"] == "COLLABORATOR"
    material = group["materials"][0]
    assert material["kind"] == "FORM"
    assert material["source"] == "RENDERED_PDF"
    assert material["revision_id"] == 1396
    assert material["revision_no"] == 4
    assert material["file"] == "1_协作人/学院、教研室历届负责人.pdf"
    assert manifest["missing"] == []


def test_table_only_bundle_has_no_material_dir_nor_attachments(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """验收：ZIP 里不再出现 `1103_材料名/` 与 `attachments/`。"""
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {1: ("1", None)}
    item = _item(item_id=1103, user_id=1, title="学院、教研室历届负责人")
    rev = _rev(rev_id=1396, revision_no=4, change_type="submit")
    rev.maintenance_item_id = 1103

    payload, _filename = _run(_Session(bulk=[[item], [], [rev], []]))
    names, _manifest = _open(payload)
    joined = "\n".join(names)
    assert "attachments/" not in joined
    assert "1103_" not in joined
    assert not any("/1103" in n for n in names)


# --------------------------------------------------------------------------- #
# 2) 文件材料：原始文件、原名原格式
# --------------------------------------------------------------------------- #
def test_file_material_keeps_original_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {1: ("1", None)}
    item = _item(
        item_id=1106, user_id=1, title="屏幕截图 2026-10-04 222021", form_id=None
    )
    wire.add_object("obj/shot", tmp_path, b"png-body")
    att = _att(123, item_id=1106, file_name="屏幕截图 2026-10-04 222021.png", storage_path="obj/shot")

    payload, _filename = _run(_Session(bulk=[[item], [att], [], []]))
    names, manifest = _open(payload)

    root = _root()
    expected = f"{root}/1_协作人/屏幕截图 2026-10-04 222021.png"
    assert expected in names
    assert wire.render_calls == []  # 文件材料不渲染
    material = manifest["groups"][0]["materials"][0]
    assert material["kind"] == "FILE"
    assert material["source"] == "ORIGINAL_FILE"
    assert material["attachment_id"] == 123
    assert material["file"] == "1_协作人/屏幕截图 2026-10-04 222021.png"


# --------------------------------------------------------------------------- #
# 3) 负责人第一组 + 协作人；表格 + 文件混合
# --------------------------------------------------------------------------- #
def test_mixed_bundle_owner_first_and_flat(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三"), 1: ("1", None)}
    owner_item = _item(item_id=1103, user_id=9, title="发展史")
    collab_item = _item(item_id=1106, user_id=1, title="截图", form_id=None)
    rev = _rev(rev_id=2001, revision_no=2, change_type="submit")
    rev.maintenance_item_id = 1103
    wire.add_object("obj/c1", tmp_path)
    att = _att(900, item_id=1106, file_name="截图.png", storage_path="obj/c1")

    payload, _filename = _run(
        _Session(owner_id=9, bulk=[[owner_item, collab_item], [att], [rev], []])
    )
    names, manifest = _open(payload)
    root = _root()

    assert [g["folder"] for g in manifest["groups"]] == ["张三_负责人", "1_协作人"]
    assert [g["role"] for g in manifest["groups"]] == ["OWNER", "COLLABORATOR"]
    owner_pdf = f"{root}/张三_负责人/发展史.pdf"
    collab_png = f"{root}/1_协作人/截图.png"
    assert names.index(owner_pdf) < names.index(collab_png)


# --------------------------------------------------------------------------- #
# 4) 同名材料 → `_材料ID`
# --------------------------------------------------------------------------- #
def test_duplicate_titles_get_material_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三")}
    first = _item(item_id=1103, user_id=9, title="发展史")
    second = _item(item_id=1105, user_id=9, title="发展史")
    rev_a = _rev(rev_id=1, revision_no=1, change_type="submit")
    rev_a.maintenance_item_id = 1103
    rev_b = _rev(rev_id=2, revision_no=1, change_type="submit")
    rev_b.maintenance_item_id = 1105

    payload, _filename = _run(
        _Session(owner_id=9, bulk=[[first, second], [], [rev_a, rev_b], []])
    )
    names, manifest = _open(payload)
    root = _root()

    files = [m["file"] for g in manifest["groups"] for m in g["materials"]]
    assert files == ["张三_负责人/发展史.pdf", "张三_负责人/发展史_材料1105.pdf"]
    assert f"{root}/张三_负责人/发展史_材料1105.pdf" in names


# --------------------------------------------------------------------------- #
# 5) 无 submit → 回退 save（manifest 标 fallback_save）
# --------------------------------------------------------------------------- #
def test_fallback_to_save_revision(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三")}
    item = _item(item_id=1103, user_id=9, title="发展史")
    save = _rev(rev_id=77, revision_no=1, change_type="save")
    save.maintenance_item_id = 1103

    payload, _filename = _run(_Session(owner_id=9, bulk=[[item], [], [save], []]))
    _names, manifest = _open(payload)

    material = manifest["groups"][0]["materials"][0]
    assert material["revision_id"] == 77
    assert material["source"] == "RENDERED_PDF"
    assert material.get("fallback_save") is True


# --------------------------------------------------------------------------- #
# 6) 存量 PDF 优先（不打渲染）
# --------------------------------------------------------------------------- #
def test_legacy_pdf_is_used_without_rendering(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三")}
    item = _item(item_id=1103, user_id=9, title="发展史")
    rev = _rev(rev_id=11, revision_no=3, change_type="submit", pdf_version_id=55)
    rev.maintenance_item_id = 1103
    wire.add_object("obj/legacy", tmp_path, b"%PDF-legacy")
    wire.add_file(77, storage_path="obj/legacy", original_name="x.pdf")
    version = SimpleNamespace(id=55, file_id=77)

    payload, _filename = _run(_Session(owner_id=9, bulk=[[item], [], [rev], [version]]))
    _names, manifest = _open(payload)

    assert wire.render_calls == []
    material = manifest["groups"][0]["materials"][0]
    assert material["source"] == "LEGACY_PDF"
    assert material["revision_id"] == 11


# --------------------------------------------------------------------------- #
# 7) 单条缺失不阻断；manifest 有 missing
# --------------------------------------------------------------------------- #
def test_missing_single_material_does_not_break_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三")}
    ok = _item(item_id=1103, user_id=9, title="发展史")
    broken = _item(item_id=1105, user_id=9, title="没有版本的材料")
    rev = _rev(rev_id=1, revision_no=1, change_type="submit")
    rev.maintenance_item_id = 1103

    payload, _filename = _run(
        _Session(owner_id=9, bulk=[[ok, broken], [], [rev], []])
    )
    names, manifest = _open(payload)
    root = _root()

    assert f"{root}/张三_负责人/发展史.pdf" in names
    assert manifest["missing"] == [
        {"material_id": 1105, "kind": "FORM", "reason": "无 submit/save revision，无法渲染 PDF"}
    ]


def test_missing_attachment_object_does_not_break_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三")}
    valid = _item(item_id=1106, user_id=9, title="截图A", form_id=None)
    lost = _item(item_id=1107, user_id=9, title="截图B", form_id=None)
    wire.add_object("obj/a", tmp_path)
    good = _att(1, item_id=1106, file_name="a.png", storage_path="obj/a")
    gone = _att(2, item_id=1107, file_name="b.png", storage_path="obj/gone")

    payload, _filename = _run(_Session(owner_id=9, bulk=[[valid, lost], [good, gone], [], []]))
    names, manifest = _open(payload)
    root = _root()

    assert f"{root}/张三_负责人/a.png" in names
    assert f"{root}/张三_负责人/b.png" not in names
    assert manifest["missing"] == [
        {"material_id": 1107, "kind": "FILE", "attachment_id": 2, "reason": "文件对象缺失"}
    ]


def test_render_failure_is_recorded_as_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三")}
    wire.render_error = RuntimeError("soffice 超时")
    item = _item(item_id=1103, user_id=9, title="发展史")
    rev = _rev(rev_id=1, revision_no=1, change_type="submit")
    rev.maintenance_item_id = 1103

    session = _Session(owner_id=9, bulk=[[item], [], [rev], []])
    with pytest.raises(BusinessError) as exc:
        _run(session)
    # 唯一一条材料渲染失败 → 等于全部缺失 → 明确业务错误（不是「请求失败」）
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "PDF 渲染失败" in exc.value.message


# --------------------------------------------------------------------------- #
# 8) 全部缺失 → 明确业务错误
# --------------------------------------------------------------------------- #
def test_all_missing_raises_explicit_business_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三")}
    item = _item(item_id=1105, user_id=9, title="没有版本的材料", form_id=None)

    with pytest.raises(BusinessError) as exc:
        _run(_Session(owner_id=9, bulk=[[item], [], [], []]))
    assert exc.value.code == int(ErrorCode.NOT_FOUND)
    assert "该档案没有可下载的归档材料" in exc.value.message
    assert "材料 1105" in exc.value.message


# --------------------------------------------------------------------------- #
# 9) manifest 与 ZIP 条目逐条一致
# --------------------------------------------------------------------------- #
def test_manifest_matches_zip_entries(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    wire = _Wire(monkeypatch, archive=_archive())
    wire.labels = {9: ("zhangsan", "张三"), 21: ("li", "李四")}
    owner_form = _item(item_id=1103, user_id=9, title="发展史")
    collab_file = _item(item_id=1106, user_id=21, title="截图", form_id=None)
    rev = _rev(rev_id=1, revision_no=1, change_type="submit")
    rev.maintenance_item_id = 1103
    wire.add_object("obj/c", tmp_path)
    att = _att(5, item_id=1106, file_name="截图.png", storage_path="obj/c")

    payload, _filename = _run(
        _Session(owner_id=9, bulk=[[owner_form, collab_file], [att], [rev], []])
    )
    names, manifest = _open(payload)
    root = _root()

    declared = [
        f"{root}/{m['file']}"
        for g in manifest["groups"]
        for m in g["materials"]
    ]
    assert sorted(names) == sorted([*declared, f"{root}/manifest.json"])
    for rel in declared:
        assert rel in names
