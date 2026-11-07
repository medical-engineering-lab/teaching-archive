"""文件材料正文的下载 / 预览（Phase 154 第 2 批重写）。

原文件测的是「材料附件打包下载」（单附件直下、多附件 ZIP）。附件挂载下线后
（一份材料 = 一个文件），只剩 **一个正文文件**，因此这里改钉：

1. `GET /archive-entries/{id}/material-file` 下发原文件名（中文不丢）；
2. `inline=true` → `Content-Disposition: inline`（预览）；默认 → `attachment`（下载）；
3. 附件时代的打包端点 `attachments/download` 已不存在。
"""

from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from app.api.v1.endpoints import archive_entries
from app.services import archive_entry_service as aes


@pytest.mark.asyncio
@pytest.mark.parametrize("inline", [False, True])
async def test_material_file_chinese_filename(monkeypatch, inline):
    row = SimpleNamespace(file_name="中文材料.docx", storage_path="materials/1.docx")

    async def material_file(*args, **kwargs):
        return row

    driver = SimpleNamespace(exists=lambda path: True, open_stream=lambda path: iter([b"content"]))
    monkeypatch.setattr(aes, "get_material_file", material_file)
    monkeypatch.setattr(archive_entries, "get_storage_driver", lambda: driver)

    response = await archive_entries.get_material_file(
        762, inline=inline, session=None, principal=None
    )
    assert response.status_code == 200
    assert response.body == b"content"
    disposition = unquote(response.headers["content-disposition"])
    assert ("inline" if inline else "attachment") in disposition
    assert "中文材料.docx" in disposition
    assert unquote(response.headers["x-original-filename"]) == "中文材料.docx"


def test_legacy_attachment_download_entry_is_gone() -> None:
    assert not hasattr(archive_entries, "download_entry_attachments")
    assert not hasattr(archive_entries, "list_entry_attachments")
    assert not hasattr(archive_entries, "upload_entry_attachment")
    assert not hasattr(archive_entries, "delete_archive_attachment")
