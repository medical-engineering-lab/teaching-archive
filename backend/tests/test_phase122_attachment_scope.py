"""Phase 122：材料附件范围（**Phase 154 已整体下线**）。

Phase 122 建立的是「附件按材料行级过滤」的读模型（`/archives/{id}/entry-attachments`、
`/archives/{id}/attachments`）。Phase 154 第 2 批把附件挂载从产品模型移除后：

- 这两条端点已删除（不是禁用），`archive_entry_service` 对应函数也不存在；
- 材料只剩「在线表格 / 单文件」两类，文件材料的正文走
  `GET /archive-entries/{id}/material-file`（单文件、只读）。

本文件因此从「范围矩阵」收敛为「下线契约」，防止有人把旧端点悄悄加回来。
"""

from __future__ import annotations

import inspect

from app.services import archive_entry_service as aes
from app.services import archive_service

GONE_SERVICE_FUNCS = (
    "list_archive_entry_attachments",
    "list_entry_attachments",
    "get_entry_download_attachments",
    "upload_entry_attachment",
    "delete_archive_attachment",
)


def test_attachment_service_functions_are_gone() -> None:
    for name in GONE_SERVICE_FUNCS:
        assert not hasattr(aes, name), f"{name} 应已随附件挂载一起下线"
    assert not hasattr(archive_service, "list_archive_attachments")


def test_attachment_endpoints_are_gone() -> None:
    from app.api.v1.endpoints import archive_entries, archives, forms

    for module in (archives, archive_entries, forms):
        src = inspect.getsource(module)
        for path in (
            "/archives/{archive_id}/attachments",
            "/archives/{archive_id}/entry-attachments",
            "/archive-entries/{entry_id}/attachments",
            "/archive-attachments/{attachment_id}",
            "/archive-forms/instances/{instance_id}/attachments",
            "/archive-forms/attachments/{attachment_id}",
        ):
            assert path not in src, f"{module.__name__} 仍挂着已下线端点 {path}"


def test_material_file_endpoint_exists() -> None:
    """文件材料仍有**一个**正文文件可预览 / 下载（一份材料 = 一个文件）。"""
    from app.api.v1.endpoints import archive_entries

    src = inspect.getsource(archive_entries)
    assert "/archive-entries/{entry_id}/material-file" in src
    assert hasattr(aes, "get_material_file")
