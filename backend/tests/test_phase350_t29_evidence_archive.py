"""Phase 350：表29「教案书写制度及教案」佐证材料（压缩包）契约（2026-12-23）。

用户口径：「表29 教案书写制度及教案，需要上传一个佐证，格式为压缩包」。

落地：
- 表29 档案除正文材料（word）外，多一行「佐证材料」文件材料行：
  `form_id IS NULL` / `form_instance_id IS NULL`、标题 `佐证材料`；
- 该行上传只收压缩包（zip / rar / 7z），正文行仍只收 word（行为不变）；
- `GET /uploads/policy?entry=material&purpose=evidence` 返回压缩包白名单 + 50MB；
- `_entry_reads` 对佐证行下发 `entry_purpose='evidence'`（前端按它换上传策略 / 显示更换入口）；
- 建档 / 上传建材料 / 年度任务 三条链幂等补行；存量由 `scripts/backfill_t29_evidence_rows.py` 回填。

本文件是源码契约（不连真库），与其它 phase 测试同风格。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "app" / "services" / "archive_entry_service.py"
ARCHIVE_SERVICE = ROOT / "app" / "services" / "archive_service.py"
ANNUAL = ROOT / "app" / "services" / "annual_task_service.py"
ATTACH = ROOT / "app" / "services" / "form_attachment_service.py"
UPLOAD_POLICY = ROOT / "app" / "services" / "upload_policy_service.py"
UPLOADS_API = ROOT / "app" / "api" / "v1" / "endpoints" / "uploads.py"
BACKFILL = ROOT / "scripts" / "backfill_t29_evidence_rows.py"


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n")


def test_evidence_constants_and_validator() -> None:
    raw = _text(SERVICE)
    assert 'EVIDENCE_TITLE = "佐证材料"' in raw
    assert 'EVIDENCE_CATEGORY_CODE = "T29"' in raw
    assert 'EVIDENCE_EXTENSIONS: frozenset[str] = frozenset({".zip", ".rar", ".7z"})' in raw
    assert 'ENTRY_PURPOSE_EVIDENCE = "evidence"' in raw
    assert "def validate_evidence_filename(" in raw
    # 校验文案：只接受压缩包
    assert "佐证材料只接受压缩包" in raw


def test_replace_material_file_rejects_non_archive_on_evidence_row() -> None:
    raw = _text(SERVICE)
    # 佐证行校验必须在权限 / 状态闸之前（先给明确 400，而不是先 403）
    idx = raw.index("async def replace_material_file(")
    chunk = raw[idx : idx + 4000]
    guard = chunk.index('if (item.title or "").strip() == EVIDENCE_TITLE:')
    perm = chunk.index("if not can_write_entry(principal, item, archive):")
    assert guard < perm
    assert "validate_evidence_filename(file_name)" in chunk


def test_evidence_row_dto_marked_entry_purpose() -> None:
    raw = _text(SERVICE)
    assert '"entry_purpose": (' in raw
    assert "ENTRY_PURPOSE_EVIDENCE" in raw
    # 仅 file material + 标题命中佐证标题才标记
    assert 'if item.form_id is None and (item.title or "").strip() == EVIDENCE_TITLE' in raw


def test_ensure_evidence_material_is_idempotent_and_t29_only() -> None:
    raw = _text(SERVICE)
    idx = raw.index("async def ensure_evidence_material(")
    chunk = raw[idx : idx + 3500]
    assert "_category_requires_evidence(session, archive)" in chunk
    assert "MaintenanceItem.title == EVIDENCE_TITLE" in chunk
    assert "form_id=None" in chunk
    assert "title=EVIDENCE_TITLE" in chunk
    # 已有 → 直接返回；不重复建
    assert "if existing is not None:" in chunk


def test_three_chains_call_ensure_evidence_material() -> None:
    archive_raw = _text(ARCHIVE_SERVICE)
    assert "ensure_evidence_material(" in archive_raw
    annual_raw = _text(ANNUAL)
    assert "ensure_evidence_material(" in annual_raw
    raw = _text(SERVICE)
    # 上传建材料（upload_archive_entry_with_file）里也要补
    idx = raw.index("async def upload_archive_entry_with_file(")
    chunk = raw[idx : idx + 8000]
    assert "ensure_evidence_material(" in chunk


def test_upload_policy_has_evidence_purpose() -> None:
    raw = _text(ATTACH)
    assert 'EVIDENCE_EXTENSIONS: tuple[str, ...] = (".zip", ".rar", ".7z")' in raw
    assert 'EVIDENCE_MAX_BYTES = 100 * 1024 * 1024' in raw  # 2026-12-23 用户口径：佐证单文件上限 100MB
    assert "def validate_evidence_upload(" in raw
    policy = _text(UPLOAD_POLICY)
    assert "async def policy_for_purpose(" in policy
    assert "evidence" in policy
    api = _text(UPLOADS_API)
    assert "purpose: str | None = Query(" in api
    assert "policy_for_purpose(session, purpose)" in api


def test_backfill_script_exists_and_is_dry_run_by_default() -> None:
    raw = _text(BACKFILL)
    assert 'CATEGORY_CODE = "T29"' in raw
    assert "--apply" in raw
    assert "ensure_evidence_material(" in raw
    assert "幂等" in raw


def test_evidence_extension_matches_zip_magic_contract() -> None:
    """压缩包白名单与 file_service 魔数：rar / 7z 不在主文件蒙版里，
    但材料链 `validate_upload` 不做魔数（只校验扩展名 + 大小），与现状一致。"""
    attach = _text(ATTACH)
    assert "不做内容魔数校验" in attach or "魔数" in attach


def test_register_entry_attachment_uses_evidence_validator() -> None:
    """2026-12-23：佐证行落库校验走 `validate_evidence_upload`（100MB），
    不走 `validate_upload`（50MB）—— 否则 60MB 的压缩包会被 50MB 拒掉。"""
    raw = _text(SERVICE)
    idx = raw.index("async def register_entry_attachment(")
    chunk = raw[idx : idx + 2500]
    assert "validate_evidence_upload(file_name, len(data))" in chunk
    assert 'str(getattr(item, "title", "") or "")).strip() == EVIDENCE_TITLE' in chunk
