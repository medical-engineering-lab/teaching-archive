"""Phase 222：「文件上传」类栏目的 word 空白表模板 + 在线表格对齐 85 表（口径审查）。

背景：用户 2026-11-19 追加两条要求 ——

1. 「文件上传可以提供 word 的模版下载」：26 个 `UPLOAD` 栏目根本没有在线表格，老师要
   有东西可填，所以每个条目得有一份**空白表** word 模板可供下载；
2. 「表格的格式参考 教学档案纵表格式(85).docx」：在线表格的列不能自己编，必须与权威
   源表的表头一致。

两条要求的共同前提是「**单一数据源**」：模板与在线表格都从同一份 85 表 docx 抽取，
所以本文件重点审查「不许出现第二份手写口径」：

1) 模板文件覆盖度（81 - 1 = 80，T39 教学任务书没有独立物理表）；
2) `category_template_service` 的定位 / 大小写归一 / 下载名；
3) 路由契约：静态段先注册、权限点、404 语义；
4) 树接口透出 `has_template`（前端靠它决定给不给按钮）；
5) 建表脚本只碰 `FORM/AUTO`，且字段来自源表表头。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from app.core.category_entry_modes import CATEGORY_ENTRY_MODES
from app.services import category_template_service

BACKEND = Path(__file__).resolve().parents[1]
ROOT = BACKEND.parent
TEMPLATE_DIR = BACKEND / "templates" / "category"


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


# --------------------------------------------------------------------------- #
# 1) 模板文件本身
# --------------------------------------------------------------------------- #
def test_template_dir_has_one_file_per_item_minus_t39() -> None:
    """82 份模板 = 82 个条目 - T39（教学任务书，无独立物理表）+ 历史遗留 T02.docx。

    2026-12-23：T02 拆成 T02-1 学院负责人 + T02-2 教研室负责人（两张表同模板），
    新增 T02-1.docx / T02-2.docx，旧 T02.docx 保留（历史遗留）。
    """
    files = sorted(TEMPLATE_DIR.glob("*.docx"))
    assert len(files) == 82, f"模板数 {len(files)}，应为 82"


def test_every_catalog_code_except_t39_has_template() -> None:
    expected = {code for code in CATEGORY_ENTRY_MODES if code != "T39"}
    # 2026-12-23：T02 拆成 T02-1/T02-2 后，旧 T02.docx 仍留在磁盘（历史遗留，不删除，
    # 避免误删历史档案的模板引用）→ available_codes 比 expected 多一个 T02。
    assert category_template_service.available_codes() == expected | {"T02"}


def test_t39_is_the_only_missing_one() -> None:
    assert category_template_service.path_of("T39") is None
    assert category_template_service.path_of("T01") is not None


def test_templates_are_valid_docx_and_not_empty() -> None:
    """每份都是能打开的 docx（有 word/document.xml），且不是空壳。"""
    bad: list[str] = []
    for path in sorted(TEMPLATE_DIR.glob("*.docx")):
        if path.stat().st_size < 5_000:
            bad.append(f"{path.name} 太小({path.stat().st_size}B)")
            continue
        try:
            with zipfile.ZipFile(path) as zf:
                if "word/document.xml" not in zf.namelist():
                    bad.append(f"{path.name} 缺 document.xml")
        except zipfile.BadZipFile:
            bad.append(f"{path.name} 不是合法 zip")
    assert not bad, bad


# --------------------------------------------------------------------------- #
# 2) 服务层：定位与下载名
# --------------------------------------------------------------------------- #
def test_path_of_is_case_and_space_insensitive() -> None:
    assert category_template_service.path_of("t02") is not None
    assert category_template_service.path_of("  T02  ") is not None


def test_path_of_blank_returns_none() -> None:
    assert category_template_service.path_of("") is None
    assert category_template_service.path_of("   ") is None


def test_path_of_unknown_code_returns_none() -> None:
    """不存在的 code 不能抛异常，否则接口会 500 而不是 404。"""
    assert category_template_service.path_of("T99") is None


def test_download_name_uses_category_name() -> None:
    assert (
        category_template_service.download_name("T02", "学院、教研室历届负责人")
        == "表02 学院、教研室历届负责人.docx"
    )


def test_download_name_keeps_minor_number() -> None:
    """`T18-1` 这类带小号的条目，表号里的 `-1` 不能丢。"""
    assert category_template_service.download_name("T18-1", "教师任课情况").startswith("表18-1 ")


def test_download_name_strips_path_unsafe_chars() -> None:
    """栏目名里万一有 `/` `:` 之类，不能带进 Content-Disposition 造成路径穿越。"""
    name = category_template_service.download_name("T05", "计划/总结:草案*?")
    assert "/" not in name and ":" not in name and "*" not in name and "?" not in name
    assert name.endswith(".docx")


def test_download_name_falls_back_to_code_when_name_missing() -> None:
    assert category_template_service.download_name("T07", None) == "表07 T07.docx"


def test_template_dir_env_override(monkeypatch, tmp_path) -> None:
    """部署时可以用 `CATEGORY_TEMPLATE_DIR` 把模板挂到别处。"""
    monkeypatch.setenv("CATEGORY_TEMPLATE_DIR", str(tmp_path))
    assert category_template_service.template_dir() == tmp_path
    # 空目录 → 没有模板，但也不能炸
    assert category_template_service.available_codes() == set()
    assert category_template_service.path_of("T01") is None


# --------------------------------------------------------------------------- #
# 3) 路由契约
# --------------------------------------------------------------------------- #
def test_route_registered_in_static_section() -> None:
    """`.../template` 必须写在「动态路径」注释之前，否则会被路径参数分支抢走。"""
    source = _read("backend/app/api/v1/endpoints/categories.py")
    template_at = source.index('"/archive-categories/{code}/template"')
    dynamic_at = source.index("# --- 动态路径")
    assert template_at < dynamic_at


def test_route_returns_file_response_and_404s() -> None:
    source = _read("backend/app/api/v1/endpoints/categories.py")
    assert "response_class=FileResponse" in source
    assert "category_template_service.path_of(" in source
    assert "raise not_found(" in source
    assert "application/vnd.openxmlformats-officedocument.wordprocessingml.document" in source


def test_route_requires_view_permission() -> None:
    """下载模板是只读动作，用 view 权限；不能再要 update（老师也要能下载）。"""
    source = _read("backend/app/api/v1/endpoints/categories.py")
    block = source[
        source.index('"/archive-categories/{code}/template"') : source.index("# --- 动态路径")
    ]
    assert "_view_checker" in block
    assert "_update_checker" not in block


def test_get_by_code_normalizes_case() -> None:
    """服务里先归一化再查，避免 `t02` 查不到导致下载名退回 code。"""
    source = _read("backend/app/services/category_service.py")
    assert "async def get_by_code" in source
    assert 'code.strip().upper()' in source


# --------------------------------------------------------------------------- #
# 4) 树接口透出 has_template
# --------------------------------------------------------------------------- #
def test_tree_node_carries_has_template() -> None:
    schema = _read("backend/app/schemas/categories.py")
    assert "has_template: bool = False" in schema
    service = _read("backend/app/services/category_service.py")
    assert "has_template=c.code.upper() in template_codes" in service


def test_tree_computes_template_codes_once() -> None:
    """81 个节点不能各查一次磁盘：先取一次集合，再在循环里查内存。"""
    service = _read("backend/app/services/category_service.py")
    assert "template_codes = category_template_service.available_codes()" in service
    assert service.count("available_codes()") == 1


# --------------------------------------------------------------------------- #
# 5) 在线表格字段来自源表（不是手编）
# --------------------------------------------------------------------------- #
def test_seed_forms_only_touches_form_and_auto() -> None:
    source = _read("backend/scripts/seed_category_forms.py")
    assert 'ArchiveCategory.entry_mode.in_(("FORM", "AUTO"))' in source


def test_seed_forms_uses_source_docx_headers() -> None:
    """字段 label 必须来自 `header_of()`（源表表头），不能在脚本里写死列名。"""
    source = _read("backend/scripts/seed_category_forms.py")
    assert "from scripts.form_docx_source import header_of, physical_positions" in source
    assert "header_of(" in source


def test_seed_forms_is_idempotent_by_design() -> None:
    """已有在用表格的栏目必须跳过 —— 不许覆盖人工建的表。"""
    source = _read("backend/scripts/seed_category_forms.py")
    assert "skipped += 1" in source
    assert "default dry" in source.lower() or "只打印计划" in source


def test_template_builder_dedupes_column_labels() -> None:
    """合并表头会重复（如 T19 的 12 列），重复 label 加「（2）」区分，不能重名。"""
    source = _read("backend/scripts/seed_category_forms.py")
    assert "（2）" in source or "(2)" in source


# --------------------------------------------------------------------------- #
# 6) 前端接线
# --------------------------------------------------------------------------- #
def test_frontend_api_exposes_template_download() -> None:
    api = _read("frontend/src/api/business.ts")
    assert "has_template?: boolean" in api
    assert "export async function downloadCategoryTemplate(" in api
    # 直链带不上 Bearer，必须走 blob
    assert "responseType: 'blob'" in api
    assert "fileNameFromHeader" in api


def test_config_center_offers_download_button() -> None:
    view = _read("frontend/src/views/ConfigCenterView.vue")
    assert view.count("下载 word 模板") >= 2, "折叠标题与空态各需要一个入口"
    # 点按钮不能顺带折叠面板
    assert '@click.stop="onDownloadTemplate(group)"' in view
    assert 'v-if="group.hasTemplate"' in view


def test_upload_hint_mentions_template_flow() -> None:
    view = _read("frontend/src/views/ConfigCenterView.vue")
    assert "下载 word 模板 → 老师填写 → 上传归档" in view


def test_archive_row_carries_category_code_and_template_flag() -> None:
    """老师端材料清单要自己下载模板 —— 档案行（详情是它的子类）必须带编码与模板位。"""
    schema = _read("backend/app/schemas/archives.py")
    assert "category_code: str | None = None" in schema
    assert "has_template: bool = False" in schema
    api = _read("frontend/src/api/archives.ts")
    assert "category_code?: string | null" in api
    assert "has_template?: boolean" in api


def test_archive_service_fills_template_flag_from_disk() -> None:
    service = _read("backend/app/services/archive_service.py")
    # 一批只列一次模板目录，不能每行读一次磁盘
    assert "template_codes = category_template_service.available_codes()" in service
    assert "has_template=bool(" in service


def test_material_list_has_download_entry_for_teachers() -> None:
    """入口必须在**老师能看到**的材料清单里，否则模板只对管理员可见。"""
    entry = _read("frontend/src/components/ArchiveEntryContent.vue")
    assert "下载空白表模板" in entry
    assert "downloadCategoryTemplate(" in entry
    assert "v-if=\"hasTemplate && categoryCode\"" in entry
    # 两层透传不能断
    tab = _read("frontend/src/components/ArchiveContentTab.vue")
    assert ':category-code="categoryCode"' in tab
    assert ':has-template="hasTemplate"' in tab
    drawer = _read("frontend/src/components/ArchiveDetailDrawer.vue")
    assert ':category-code="detail.category_code ?? null"' in drawer
