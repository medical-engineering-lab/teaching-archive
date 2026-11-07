"""存储根目录初始化与健康检查。

对象键必须由服务端生成并落在该根目录内；本模块只负责目录存在性与可写性。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

SUBDIRECTORIES = ("original", "pdf", "temp", "quarantine", "trash")


def storage_root() -> Path:
    return get_settings().storage_root_path


def ensure_storage_dirs() -> Path:
    """启动时创建受控目录结构，失败应视为不可就绪。"""
    root = storage_root()
    for name in SUBDIRECTORIES:
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def check_storage() -> tuple[bool, str | None]:
    """检查根目录存在且可写；不向外部返回真实绝对路径。"""
    try:
        root = storage_root()
        if not root.exists():
            return False, "storage_root_missing"
        with tempfile.NamedTemporaryFile(dir=root / "temp", delete=True) as handle:
            handle.write(b"tams")
            handle.flush()
        return True, None
    except Exception as exc:  # noqa: BLE001
        logger.warning("storage_unavailable", extra={"error": type(exc).__name__})
        return False, type(exc).__name__


def resolve_object_key(object_key: str) -> Path:
    """把相对对象键解析为绝对路径，并拒绝路径穿越。

    仅允许服务端生成的对象键调用；任何用户提供的路径都会在此被拒绝。
    """
    if not object_key or ".." in object_key or object_key.startswith(("/", "\\")):
        raise ValueError("非法对象键")

    root = storage_root()
    target = (root / object_key).resolve()
    if not str(target).startswith(str(root)):
        raise ValueError("对象键越出受控根目录")
    return target
