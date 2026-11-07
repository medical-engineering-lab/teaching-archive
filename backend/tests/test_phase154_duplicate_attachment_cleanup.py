"""Phase 154 A 配套：item 1116 多 active 附件清理脚本的纯逻辑守卫。"""

from __future__ import annotations

import asyncio

from scripts import cleanup_duplicate_material_attachments as cleanup


def _row(aid: int, name: str, uploaded: str = "2026-10-01T00:00:00+00:00") -> cleanup.AttachmentRow:
    return cleanup.AttachmentRow(
        attachment_id=aid,
        file_name=name,
        file_size=100,
        uploaded_at=uploaded,
        storage_path=f"form-attachments/{name}",
    )


def test_keeper_prefers_word_over_images() -> None:
    rows = [_row(54, "说明.docx"), _row(55, "截图1.png"), _row(56, "截图2.png")]
    assert cleanup.choose_keeper(rows).attachment_id == 54


def test_keeper_prefers_newest_word_when_multiple() -> None:
    rows = [
        _row(1, "旧.docx", "2026-10-01T00:00:00+00:00"),
        _row(2, "新.docx", "2026-10-02T00:00:00+00:00"),
        _row(3, "截图.png"),
    ]
    assert cleanup.choose_keeper(rows).attachment_id == 2


def test_keeper_none_for_empty() -> None:
    assert cleanup.choose_keeper([]) is None


def test_manifest_lists_soft_delete_ids() -> None:
    rows = [_row(54, "说明.docx"), _row(55, "截图1.png"), _row(56, "截图2.png")]
    keeper = cleanup.choose_keeper(rows)
    payload = cleanup.manifest_payload(item_id=1116, archive_id=699, keeper=keeper, rows=rows)
    assert payload["item_id"] == 1116
    assert payload["active_count_before"] == 3
    assert payload["keeper"]["attachment_id"] == 54
    assert payload["soft_delete_attachment_ids"] == [55, 56]


def test_apply_requires_backup() -> None:
    assert asyncio.run(
        cleanup.run(item_id=1116, apply=True, backup=None)
    ) == 2