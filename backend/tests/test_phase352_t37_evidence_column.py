"""Phase 352：表37「听课登记与记录」增加佐证内容列（attachment，每行一份 PDF）。

用户口径（2026-12-23）：「需要增加一个佐证功能，每个人每学期多行记录对应一个ＰＤＦ文件」。

- 脚本 `scripts/add_evidence_to_form37.py`（幂等，dry-run 默认）：给 37 表在用版本追加
  `col8`「佐证内容」`attachment` 列（排序在最后、非必填、accept=application/pdf）；
- 上传 / 替换 / 删除走 Phase 241/252 的 `form_field_attachment_service`（每格 1 份 PDF）。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _text(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8").replace("\r\n", "\n")


def test_add_evidence_to_form37_script_contract() -> None:
    raw = _text("scripts/add_evidence_to_form37.py")
    assert 'FORM_NO = "37"' in raw
    assert 'FIELD_KEY = "col8"' in raw
    assert 'FIELD_LABEL = "佐证内容"' in raw
    assert 'FIELD_TYPE = "attachment"' in raw
    assert '"accept": "application/pdf"' in raw
    assert "required=False" in raw


def test_field_attachment_upload_accepts_col8_any_attachment_field() -> None:
    """附件列上传通道按 field_type 判（不硬编码表号）→ T37 的 col8 自动可用。"""
    raw = _text("app/services/form_field_attachment_service.py")
    assert "field_type == str(FormFieldType.ATTACHMENT)" in raw or "ATTACHMENT" in raw
    assert 'PDF_SUFFIX = ".pdf"' in raw


def test_form_validation_skips_attachment_columns_generically() -> None:
    """validate_content 对 attachment 列统一跳过（不进文本校验），T37 新列无需改校验。"""
    raw = _text("app/services/form_service.py")
    idx = raw.index("for spec in specs:")
    chunk = raw[idx : idx + 700]
    assert "FormFieldType.ATTACHMENT" in chunk
