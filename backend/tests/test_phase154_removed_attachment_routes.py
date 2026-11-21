"""Phase 154 第 2 批：**附件挂载的旧接口与旧服务已整体下线**（是删除，不是禁用）。

产品模型收敛为两类材料：

```
材料
├── 在线表格材料：只有表格字段（不再有任何附件入口）
└── 文件材料：一份材料 = 一个文件（form_id IS NULL + 一条 active archive_form_attachment）
```

本文件钉四层，防止有人把「附件」悄悄加回来：

1. **路由层**：四组路由（archives / archive-entries / maintenance / forms）里不再有任何
   `attachments` 路径；文件材料正文改走 `/archive-entries/{entry_id}/material-file`；
2. **服务层**：`form_attachment_service` 的用户侧能力（上传 / 列表 / 下载 / 预览 / 删除）已删除，
   只保留**校验**（扩展名白名单 + 20MB）；
3. **材料服务**：`upload_entry_attachment` / `list_entry_attachments` /
   `delete_archive_attachment` / `list_archive_entry_attachments` 全部不存在，
   新增 `replace_material_file`（替换正文）与 `get_material_file`（读正文）；
4. **成员附件通道**：`maintenance_chain_service` 的三条旧函数与 `_member_attachment_counts`
   已删除；成员「交没交东西」统一看**文件材料**（`_member_file_material_counts`）。
"""

from __future__ import annotations

import inspect

from app.api.v1.endpoints import archive_entries, archives, forms, maintenance
from app.services import archive_entry_service as aes
from app.services import form_attachment_service, maintenance_chain_service as mcs


def _paths(module: object) -> list[str]:
    router = getattr(module, "router")
    return [str(route.path) for route in router.routes]


def _strip_docstring(src: str) -> str:
    """剥掉函数 / 模块源码里的 docstring，只留可执行代码。

    守卫要钉的是「代码里不再引旧通道」，而 docstring 恰恰会写明
    「为什么不再用旧通道」—— 拿整段源码做 `not in` 必然误报。
    用 `ast` 精确取函数体（`ast.get_docstring(func)` 为 None 时原样返回）。
    """
    import ast
    import textwrap

    try:
        tree = ast.parse(textwrap.dedent(src))
    except SyntaxError:  # pragma: no cover - 理论上不会发生
        return src
    func = next(
        (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)),
        None,
    )
    if func is not None:
        body = func.body
        if body and isinstance(body[0], ast.Expr) and isinstance(
            ast.get_docstring(func, clean=False), str
        ):
            body = body[1:]
        return "\n".join(ast.unparse(node) for node in body)
    return src


# --------------------------------------------------------------------------- #
# 1) 路由层
# --------------------------------------------------------------------------- #
def test_no_attachment_routes_anywhere() -> None:
    """旧「附件挂载」路由全部下线。

    Phase 241 是**唯一例外**，且形态不同：`/archive-forms/instances/{id}/field-attachments`
    是「重复表某一行的某一格挂一份佐证 PDF」（`content` 里存 `attachment_id` 引用），
    不是旧「整个实例 / 任务项挂一批附件」的通道 —— 没有列表接口、没有 `preview-pdf`、
    不挂材料（`maintenance_item_id` 恒空）。这里只禁**旧形态**，新通道由
    `test_phase241_field_attachment.py` 与 `test_form_engine.py` 的路由表单独钉。
    """
    for module in (archives, archive_entries, maintenance, forms):
        paths = _paths(module)
        legacy = [
            p
            for p in paths
            if "field-attachments" not in p and ("attachments" in p or "attachment_id" in p)
        ]
        assert legacy == [], f"{module.__name__} 仍有旧附件路由：{legacy}"


def test_archives_router_has_no_attachment_aggregate() -> None:
    paths = _paths(archives)
    assert "/archives/{archive_id}/attachments" not in paths
    assert "/archives/{archive_id}/entry-attachments" not in paths


def test_phase241_field_attachment_channel_is_not_the_legacy_batch() -> None:
    """Phase 241 的佐证通道 ≠ Phase 154 下线的「整实例挂一批附件」。"""
    paths = _paths(forms)
    assert "/archive-forms/instances/{instance_id}/field-attachments" in paths
    assert "/archive-forms/field-attachments/{attachment_id}" in paths
    assert "/archive-forms/field-attachments/{attachment_id}/file" in paths
    # 旧形态不许回来：批量列表 / 预览 PDF
    assert "/archive-forms/instances/{instance_id}/attachments" not in paths
    assert "/archive-forms/task-items/{task_item_id}/attachments" not in paths
    assert not any(p.endswith("/preview-pdf") for p in paths)


def test_maintenance_router_has_no_member_attachment_channel() -> None:
    paths = _paths(maintenance)
    assert not any(p.endswith("/attachments") for p in paths), paths


def test_material_file_route_is_registered() -> None:
    """文件材料的正文只有这一条读取通道（一份材料 = 一个文件）。"""
    paths = _paths(archive_entries)
    assert "/archive-entries/{entry_id}/material-file" in paths
    assert "/archive-entries/{entry_id}/file" in paths  # 替换正文（§3）


# --------------------------------------------------------------------------- #
# 2) 表单附件服务：只剩校验
# --------------------------------------------------------------------------- #
def test_form_attachment_user_side_capabilities_are_gone() -> None:
    for name in (
        "upload",
        "list_attachments",
        "list_attachments_for_task_item",
        "attachment_for_download",
        "preview_pdf",
        "delete_attachment",
    ):
        assert not hasattr(form_attachment_service, name), f"form_attachment_service.{name} 应已下线"


def test_form_attachment_validation_survives() -> None:
    """文件材料创建仍走这套校验（白名单 + 大小上限）。"""
    assert callable(form_attachment_service.validate_upload)
    assert callable(form_attachment_service.allowed_extensions_for_upload)


# --------------------------------------------------------------------------- #
# 3) 材料服务
# --------------------------------------------------------------------------- #
def test_material_attachment_functions_are_gone() -> None:
    for name in (
        "upload_entry_attachment",
        "list_entry_attachments",
        "delete_archive_attachment",
        "list_archive_entry_attachments",
        "get_entry_download_attachments",
    ):
        assert not hasattr(aes, name), f"archive_entry_service.{name} 应已下线"


def test_material_file_read_and_replace_exist() -> None:
    assert callable(aes.get_material_file)
    assert callable(aes.replace_material_file)
    # 「上传即建材料」仍是文件材料的唯一创建入口
    assert callable(aes.upload_archive_entry_with_file)


def test_archive_service_has_no_attachment_aggregate() -> None:
    from app.services import archive_service

    assert not hasattr(archive_service, "list_archive_attachments")


def test_endpoints_do_not_call_removed_services() -> None:
    """接口层不得残留对已删服务的调用（否则运行期 500）。"""
    for module in (archives, archive_entries, forms, maintenance):
        raw = inspect.getsource(module)
        for banned in (
            "form_attachment_service.",
            "list_archive_attachments",
            "list_archive_entry_attachments(",
            "upload_entry_attachment(",
            "delete_archive_attachment(",
            "list_member_attachments(",
        ):
            assert banned not in raw, f"{module.__name__} 仍调用 {banned}"


# --------------------------------------------------------------------------- #
# 4) 成员附件通道 → 文件材料计数
# --------------------------------------------------------------------------- #
def test_member_attachment_service_functions_are_gone() -> None:
    for name in (
        "_member_attachment_counts",
        "list_member_attachments",
        "upload_member_attachment",
        "delete_member_attachment",
    ):
        assert not hasattr(mcs, name), f"maintenance_chain_service.{name} 应已下线"


def test_member_file_material_counter_is_the_single_source() -> None:
    assert callable(mcs._member_file_material_counts)
    src = inspect.getsource(mcs._member_file_material_counts)
    # 统计的是**材料维度的文件**，不是旧成员附件表。
    # 只查**代码体**：docstring 里会写明「为什么不再用旧成员附件表」，
    # 整段源码里必然出现旧表名，拿整段做 `not in` 会恒失败（Phase 154 收口修正）。
    code = _strip_docstring(src)
    assert "ArchiveFormAttachment" in code
    assert "archive_member_attachment" not in code.lower()
    assert "_member_upload_admin_tier" not in code
    # 反向自检：剥 docstring 的逻辑本身有效（否则上面两条守卫会「假绿」）
    assert "为什么不再用" in src, "docstring 里应保留下线理由的说明"
    assert "为什么不再用" not in code, "_strip_docstring 没剥掉 docstring，守卫等于没钉"
    # 只算有效文件（软删的不算）
    assert "deleted_at.is_(None)" in src
