"""Phase 240：「+ 新增材料」入口下线后，**文件上传类档案必须建档即铺材料**。

用户原话（截图指向档案详情抽屉「材料清单」右上角）：

> 去掉新增材料按钮，这个功能重复了

前端的删除本身很直接（`ArchiveEntryContent.vue` 拿掉 `+ 新增材料 ▾` 下拉、
隐藏的 `el-upload`、新增材料弹窗与 `uploadArchiveEntry` / `addArchiveEntry` 调用），
但它**暴露出一个后端缺口**：

- 行内唯一的文件上传按钮「上传文件」是**按行渲染**的
  （`isFileMaterial(row) && row.can_edit && row.attachment_count === 0`）；
- 材料清单空态（零材料）时，既没有行、也没有头部入口 → **用户无处可传**；
- 而 `create_archive` 一直是「`form_id` 非空才建 `maintenance_item`」。Phase 238 只修了
  「学年任务发布」链（`annual_task_service`）和存量脚本，**建档链本身没修** ——
  于是手工建一个 `entry_mode='UPLOAD'` 栏目档案（`ATTACHMENT_ONLY` + `form_id=None`）
  会得到零材料档案，以前靠「+ 新增材料」兜着，现在必须由建档侧补上。

本文件钉住两件事：

- **机制**：`create_archive` 在「无表 + 无文件 + 栏目为文件上传类」时补一条
  `form_id=None` 的材料（判据与存量回填脚本同源：`ATTACHMENT_ONLY` / `entry_mode='UPLOAD'`）；
- **边界**：已带文件的建档（`file_record` 非空）不铺，无栏目（`allow_plain` 学院下发项目）
  不铺 —— 否则会出现「重复上传」或与 `configure_project` 抢着建材料。

真实库上的端到端见 `scripts/_e2e_attachment_only_create_material.py`。
"""

from __future__ import annotations

import inspect
from pathlib import Path

from app.services import archive_service

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


CREATE_SRC = inspect.getsource(archive_service.create_archive)


def _file_branch() -> str:
    """截取 `if form_id is not None:` 之后到 `await session.flush()` 之前的那一段。"""
    start = CREATE_SRC.index("if form_id is not None:")
    end = CREATE_SRC.index("await session.flush()", start)
    return CREATE_SRC[start:end]


# ---------------------------------------------------------------- 机制


def test_attachment_only_branch_exists() -> None:
    """`form_id is None` 时必须还有一个 `else:` 分支负责铺材料。"""
    body = _file_branch()
    assert "else:" in body, (
        "建档链缺少「无表 → 铺一条文件材料」的分支 —— 删掉「+ 新增材料」后，"
        "文件上传类档案会变成零材料且无处上传"
    )
    assert "archive_entry_service.create_material(" in body


def test_material_is_created_without_form() -> None:
    """补的必须是**无表**材料（`form_id=None`），否则前端会把它当在线表格材料。"""
    body = _file_branch()
    assert "form_id=None," in body


def test_only_for_attachment_only_mode() -> None:
    """判据与 `default_archive_mode_for_category` / 存量回填脚本同源。"""
    body = _file_branch()
    assert "requested_mode or default_archive_mode_for_category(category)" in body
    assert '"ATTACHMENT_ONLY"' in body


def test_skips_when_a_file_already_landed() -> None:
    """已带文件的建档不铺空材料 —— 文件已经是版本了，再铺一条只会让用户重复上传。"""
    body = _file_branch()
    assert "if file_record is None and category is not None:" in body


def test_skips_plain_channel_without_category() -> None:
    """`allow_plain` 内部通道（学院下发项目）建档时没有栏目 —— 不在这里抢着建材料。"""
    body = _file_branch()
    assert "category is not None" in body


def test_material_owner_and_title_follow_the_archive() -> None:
    """归属与标题与「有表分支」同口径（负责人 + 档案名），前端卡片才不会退化成「上传文件」。"""
    body = _file_branch()
    assert "owner_id = member_user_id or payload.responsible_user_id" in body
    assert "user_id=int(owner_id)," in body
    assert "title=payload.name," in body


def test_skips_when_there_is_no_owner() -> None:
    """没有负责人就没法归属材料 → 防御性跳过（schema 已保证必填，这条只是不让它 500）。"""
    body = _file_branch()
    assert 'and owner_id:' in body


def test_material_keeps_audit_source_tag() -> None:
    body = _file_branch()
    assert '"source": "create_archive"' in body


# ---------------------------------------------------------------- 跨端一致性


def test_frontend_has_no_add_entry_anymore() -> None:
    """前端确实不再建材料 —— 这条是上面前提的「另一半」，两边一起改才不会互相踩。"""
    src = _read("frontend/src/components/ArchiveEntryContent.vue")
    for gone in ("addArchiveEntry", "uploadArchiveEntry", "onAddMaterialCommand", "+ 新增材料"):
        # 注释里会提到历史，故只看 import / 调用形态
        assert f"  {gone}," not in src, f"ArchiveEntryContent 仍在 import {gone}"
    assert "async function onUploadMaterial(" not in src
    assert "async function onReplaceFile(" in src


def test_inline_upload_is_the_only_remaining_entrance() -> None:
    """行内「上传文件」的判据必须仍在（这是删除入口后唯一的文件上传路径）。"""
    src = _read("frontend/src/components/ArchiveEntryContent.vue")
    assert (
        'v-if="isFileMaterial(row) && row.can_edit && row.attachment_count === 0 && !isReadonly"'
        in src
    )
