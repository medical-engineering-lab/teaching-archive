"""栏目「空白表」模板（Word）的定位与下载名（2026-11-19）。

为什么按**栏目**存而不是按表格存：文件上传类栏目（26 项）根本没有在线表格，
`archive_form_version.template_path` 这种「挂在表格版本上」的位置放不下它们；
而「条目 T02 的空白表长什么样」本身就是栏目属性 —— 与 `entry_mode` 同一层。

模板由 `scripts/build_category_templates.py` 从权威 85 表 docx 逐表抽取，
**保留源表版式**（表号行 + 标题段 + 原物理表格），与在线表格同源，不再手工维护第二份。
"""

from __future__ import annotations

import os
from pathlib import Path

# backend/templates/category/T02.docx
DEFAULT_DIR = Path(__file__).resolve().parents[2] / "templates" / "category"


def template_dir() -> Path:
    """模板目录；可用环境变量 `CATEGORY_TEMPLATE_DIR` 指向别处（部署时挂卷用）。"""
    override = os.environ.get("CATEGORY_TEMPLATE_DIR")
    return Path(override) if override else DEFAULT_DIR


def path_of(code: str) -> Path | None:
    """按栏目 code 取模板文件；没有就返回 `None`（T39 教学任务书就没有独立物理表）。"""
    if not code:
        return None
    candidate = template_dir() / f"{code.strip().upper()}.docx"
    return candidate if candidate.is_file() else None


def available_codes() -> set[str]:
    directory = template_dir()
    if not directory.is_dir():
        return set()
    return {p.stem.upper() for p in directory.glob("*.docx")}


def download_name(code: str, name: str | None) -> str:
    """下载文件名：`表02 学院、教研室历届负责人.docx`（直接用栏目名，不猜表号）。"""
    label = (name or "").strip() or code
    number = code[1:] if code.upper().startswith("T") else code
    safe = "".join(ch for ch in label if ch not in '\\/:*?"<>|')
    return f"表{number} {safe}.docx".strip()
