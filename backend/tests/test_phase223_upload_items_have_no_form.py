"""Phase 223：「文件上传」类条目不许挂在线表格（用户裁定，推翻 Phase 221 的「仅作备用」）。

起因：用户看表格配置页时指出 ——「系部发展史是文件类型的你弄错了类型」。
`T01 发展史` 的 `entry_mode` 确实是 `UPLOAD`（标签也对），但条目下面还列着
`发展史（演示表）`（表号还显示成 `S1-1`），一眼看去就像「类型设错了」。

根因是库里 6 张 2026-10 的历史「演示表」（字段只有 `材料名称/发生日期/数量/备注`
这种通用假列），其中 3 张挂在 `UPLOAD` 类上、3 张占着本该有真表的 `FORM` 类。

本文件审查三件事：
1) 数据层：`UPLOAD` 类不得有用表；`FORM/AUTO` 类必须有用表；表号 = 栏目编码；
2) 脚本层：停用脚本的两条规则与幂等；补表脚本只跳过「在用」表（停用后能补出来）；
3) 界面层：`UPLOAD` 类分组直接不列表，只留 word 模板入口。
"""

from __future__ import annotations

import re
from pathlib import Path

from app.core.category_entry_modes import CATEGORY_ENTRY_MODES

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


def _strip_crlf(text: str) -> str:
    return text.replace("\r\n", "\n")


# --------------------------------------------------------------------------- #
# 1) 停用脚本
# --------------------------------------------------------------------------- #
def test_retire_script_exists_and_is_dry_run_by_default() -> None:
    source = _read("backend/scripts/retire_legacy_demo_forms.py")
    assert "--apply" in source
    assert "dry-run" in source
    # 默认不落库：commit 只在 --apply 分支里
    assert source.count("await session.commit()") == 1
    assert source.index("if not args.apply") < source.index("await session.commit()")


def test_retire_script_rules() -> None:
    source = _read("backend/scripts/retire_legacy_demo_forms.py")
    # 规则 1：文件上传类不该有在线表格
    assert 'if mode == "UPLOAD":' in source
    # 规则 2：历史演示表（字段与 85 表无关）
    assert '"演示表" in (form.name or "")' in source
    # 只停用，不删：不许出现 delete
    assert "session.delete(" not in source


def test_retire_script_keeps_traceable_remark() -> None:
    source = _read("backend/scripts/retire_legacy_demo_forms.py")
    assert "form.status = 0" in source
    assert "form.remark" in source
    assert "2026-11-19 停用" in source


# --------------------------------------------------------------------------- #
# 2) 补表脚本：停用后必须能补出来
# --------------------------------------------------------------------------- #
def test_seed_skips_only_active_forms() -> None:
    """跳过条件必须看 `status == 1` —— 否则停用旧表后补不出真表（Phase 223 就是这么补的）。"""
    source = _read("backend/scripts/seed_category_forms.py")
    assert "status" in source
    assert re.search(r"status\s*==\s*1", source), "补表脚本应按「在用」判断是否跳过"


def test_seed_uses_source_headers_not_generic_columns() -> None:
    source = _read("backend/scripts/seed_category_forms.py")
    assert "header_of(" in source
    # 历史演示表那 4 个假列名绝不能出现在脚本里
    for fake in ("材料名称", "发生日期", "数量", "备注"):
        assert fake not in source, f"脚本里不该出现假列名 {fake}"


# --------------------------------------------------------------------------- #
# 3) 界面层
# --------------------------------------------------------------------------- #
def test_upload_groups_do_not_list_forms() -> None:
    view = _strip_crlf(_read("frontend/src/views/ConfigCenterView.vue"))
    assert "if (group.entryMode === 'UPLOAD') continue" in view
    # 「仅作备用」这个自相矛盾的说法已下线
    assert "仅作备用" not in view


def test_upload_groups_hide_table_count() -> None:
    """文件上传类不显示「（0 张）」这种莫名其妙的计数。"""
    view = _strip_crlf(_read("frontend/src/views/ConfigCenterView.vue"))
    assert "v-if=\"group.entryMode !== 'UPLOAD'\"" in view


def test_upload_empty_state_still_offers_template() -> None:
    view = _strip_crlf(_read("frontend/src/views/ConfigCenterView.vue"))
    assert "该条目按「文件上传」维护：下载 word 模板 → 老师填写 → 上传归档" in view


# --------------------------------------------------------------------------- #
# 4) 口径自洽（纯逻辑，不连库）
# --------------------------------------------------------------------------- #
def test_upload_categories_are_the_three_known_offsets() -> None:
    """曾经挂过演示表的三个 UPLOAD 条目，类型不能被顺手改回 FORM。"""
    for code in ("T01", "T26", "T29"):
        assert CATEGORY_ENTRY_MODES[code][0] == "UPLOAD"


def test_demo_prone_form_categories_are_form_type() -> None:
    """T11 / T18-1 / T56 曾被演示表占位，它们本身确实是「表格」类 —— 要真表，不是删表。"""
    for code in ("T11", "T18-1", "T56"):
        assert CATEGORY_ENTRY_MODES[code][0] == "FORM"


# --------------------------------------------------------------------------- #
# 5) 物理删除脚本（用户 2026-11-19 追加裁定：停用不够，要删）
# --------------------------------------------------------------------------- #
def test_purge_script_exists_and_dry_run_by_default() -> None:
    source = _read("backend/scripts/purge_demo_forms.py")
    assert "--apply" in source
    assert source.index("if not args.apply") < source.index("await session.commit()")


def test_purge_script_backs_up_before_deleting() -> None:
    """删之前必须先把要删/要改的行落盘，且备份动作要发生在第一条 delete 之前。"""
    source = _read("backend/scripts/purge_demo_forms.py")
    backup_at = source.index("backup_file.write_text(")
    delete_at = source.index("await session.delete(row)")
    assert backup_at < delete_at
    assert "BACKUP_DIR" in source
    assert "json.dumps(" in source


def test_purge_script_repoints_restrict_references_first() -> None:
    """`maintenance_assignment` / `maintenance_item` 是 RESTRICT，必须改指后才能删。"""
    source = _read("backend/scripts/purge_demo_forms.py")
    for table in ("MaintenanceAssignment", "MaintenanceItem"):
        assert table in source
    assert "row.form_id = target.id if target else None" in source
    # 改指要在删表之前
    assert source.index("row.form_id = target.id if target else None") < source.index(
        "await session.delete(form)"
    )


def test_purge_script_handles_series_key() -> None:
    """`archive.series_key` 里的 `:form=N` 不改会让档案指向不存在的表。"""
    source = _read("backend/scripts/purge_demo_forms.py")
    assert "def _replace_form_in_series_key" in source
    assert "a.series_key = new_key" in source


def test_purge_script_deletes_instances_before_forms() -> None:
    """`archive_form_instance.version_id` 是 NO ACTION —— 先删实例，否则删表会撞外键。"""
    source = _read("backend/scripts/purge_demo_forms.py")
    assert source.index("await session.delete(row)") < source.index("await session.delete(form)")


def test_purge_script_never_deletes_archives() -> None:
    """只删表，不删档案 —— 档案靠改 series_key 活下来。"""
    source = _read("backend/scripts/purge_demo_forms.py")
    assert "session.delete(archive" not in source
    assert "session.delete(a)" not in source
