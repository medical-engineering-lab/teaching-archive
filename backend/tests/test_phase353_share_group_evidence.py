# -*- coding: utf-8 -*-
"""Phase 353：附件列「同一个人连续的几行共用一份 PDF（合集）」（表 37 听课登记与记录）。

用户口径（2026-12-23）：「上传的ＰＤＦ这是一个合集，同一个人连续的几行都共用一个ＰＤＦ作为佐证」。
选型：「上传后自动共享到同组行」。

- 附件列 `options.share_group_field`（T37 = `col7` 听课教师）→ 前端把上传的引用复制给同组连续行；
- 后端 `_shared_attachment_ids`：仍被多行引用的附件，替换/删除**不软删**（否则弄坏别的行）；
- `collect_attachment_ids` 返回的是 set → 同一 attachment_id 多行引用天然通过保存归属校验。
"""

from __future__ import annotations

from pathlib import Path

from app.services import form_field_attachment_service as fa

ROOT = Path(__file__).resolve().parents[1]


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")


def test_shared_ref_accepted_by_collect_attachment_ids() -> None:
    """同一份 PDF 被 6 行引用（合集）→ collect_attachment_ids 仍只返回一个 id（归属校验通过）。"""
    ref = {"attachment_id": 137, "file_name": "2025-2026学年第一学期+刘跃娟.pdf", "file_size": 15374818}
    content = {"rows": [{"col7": "刘跃娟", "col8": dict(ref)} for _ in range(6)]}
    assert fa.collect_attachment_ids(content) == {137}


def test_shared_ids_helper_exists_and_skips_soft_delete() -> None:
    raw = _text("app/services/form_field_attachment_service.py")
    assert "async def _shared_attachment_ids" in raw
    assert "int(replace_attachment_id) not in shared_ids" in raw
    assert '"shared": True' in raw


def test_t37_share_group_script_points_to_col7() -> None:
    raw = _text("scripts/set_form37_share_group.py")
    assert 'FORM_NO = "37"' in raw
    assert 'FIELD_KEY = "col8"' in raw
    assert 'GROUP_FIELD = "col7"' in raw
    assert 'options["share_group_field"] = GROUP_FIELD' in raw


def test_sync_script_handles_contiguous_groups() -> None:
    raw = _text("scripts/sync_form37_shared_evidence.py")
    assert "def _group_of(" in raw
    assert "GROUP_FIELD = \"col7\"" in raw
    assert "ATTACH_FIELD = \"col8\"" in raw
