# -*- coding: utf-8 -*-
"""Phase 163 · 存量 `void` 维护档案清理脚本（`scripts/cleanup_void_maintenance_archives.py`）。

单独成文件的原因：**脚本不随「撤销 = 全删」一起上线**。撤销语义（Phase 163 主体）
和「把历史遗留的 void 档案按新语义清掉」（本脚本）是两件事 —— 前者要立刻生效，
后者必须先在真库上 dry-run、人工核对清单，再 `--apply --backup`。
提交也分开，这样回滚脚本不会带走撤销逻辑。

四条守卫：
1. `--apply` 缺 `--backup` → 立刻 2，且在**开库之前**返回（不许先连库再校验）；
2. dry-run 不删任何东西、不连库，但要落清单（清单是人工核对的唯一凭据）；
3. `--apply` 逐档复用 `revoke_maintenance_archive_core`（与页面「撤销」同一个函数，
   不许在脚本里另写一套级联删除 —— 那就成了第二份会漂移的删除逻辑）；
4. 备份路径写进审计 `reason`（事后能追到"当时按哪份清单删的"）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.test_phase163_revoke_full_delete import ROOT, _archive, _principal


def _load_script() -> Any:
    """按文件路径加载脚本（`scripts/` 不是包，且脚本文件名带 `cleanup_` 前缀）。"""
    path = ROOT / "scripts" / "cleanup_void_maintenance_archives.py"
    spec = importlib.util.spec_from_file_location("cleanup_void_maintenance_archives", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # 必须先登记到 sys.modules：脚本里用了 `@dataclass`，dataclasses 会回查
    # `sys.modules[cls.__module__].__dict__`；不登记就报
    # `'NoneType' object has no attribute '__dict__'`（与脚本本身无关）。
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(spec.name, None)
        raise
    return module


class _StubSession:
    """dry-run 用：脚本会 `await session.rollback()`（「绝不落库」），必须真的能调。"""

    async def rollback(self) -> None:
        return None

    async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:  # noqa: ARG002
        return None


class _NullCtx:
    """最小 async 上下文：`async with factory() as session`。"""

    def __init__(self, session: Any = None) -> None:
        self._session = session if session is not None else _StubSession()

    async def __aenter__(self) -> Any:
        return self._session

    async def __aexit__(self, *_exc: Any) -> bool:
        return False


def test_cleanup_script_requires_backup_for_apply() -> None:
    """`--apply` 缺 `--backup` → 直接 2（且在开库之前就返回）。"""
    script = _load_script()

    class _Boom:
        def __call__(self) -> Any:  # pragma: no cover - 参数检查必须早于开库
            raise AssertionError("缺 --backup 时不该开会话")

    code = asyncio.run(script.run(apply=True, backup=None, factory=_Boom()))
    assert code == 2


def test_cleanup_script_dry_run_writes_manifest(tmp_path: Path) -> None:
    script = _load_script()
    targets = [
        script.VoidArchive(
            archive_id=700, archive_no="M-700", name="旧档案", materials=2, files=3, assignments=[11]
        )
    ]
    manifest = tmp_path / "manifest.json"

    class _Factory:
        def __call__(self) -> Any:  # pragma: no cover - dry-run 不该连库
            raise AssertionError("dry-run 不该开会话删库")

    async def fake_build(_session: Any) -> list[Any]:
        return targets

    script.build_targets = fake_build  # type: ignore[assignment]
    code = asyncio.run(script.run(apply=False, factory=lambda: _NullCtx(), manifest=str(manifest)))

    assert code == 0
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["count"] == 1
    assert payload["archives"][0]["archive_no"] == "M-700"
    assert payload["archives"][0]["assignments"] == [11]


def test_cleanup_script_apply_uses_revoke_core(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`--apply` 必须走统一撤销核心（不自己删）。"""
    script = _load_script()
    targets = [
        script.VoidArchive(
            archive_id=700, archive_no="M-700", name="旧档案", materials=1, files=0, assignments=[11]
        )
    ]
    calls: list[dict[str, Any]] = []

    async def fake_build(_session: Any) -> list[Any]:
        return targets

    async def fake_revoke(_session: Any, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"materials": 1, "assignments": 1, "files_removed": 0}

    async def fake_operator(_session: Any) -> Any:
        return _principal()

    script.build_targets = fake_build  # type: ignore[assignment]
    script.resolve_operator = fake_operator  # type: ignore[assignment]
    monkeypatch.setattr(script.mcs, "revoke_maintenance_archive_core", fake_revoke)

    class _Session:
        async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:  # noqa: ARG002
            return _archive(status="void")

        async def commit(self) -> None:
            return None

        async def rollback(self) -> None:
            return None

    code = asyncio.run(
        script.run(
            apply=True,
            backup=str(tmp_path / "backup.json"),
            factory=lambda: _NullCtx(_Session()),
            # 清单必须落到 tmp_path —— 不然会往仓库根目录扔 `void_cleanup_manifest.json`
            manifest=str(tmp_path / "manifest.json"),
        )
    )

    assert code == 0
    assert len(calls) == 1
    assert calls[0]["source"] == "cleanup_void_script"
    assert "backup=" in str(calls[0]["reason"])


def test_cleanup_script_only_touches_void_maintenance() -> None:
    """脚本的**筛选条件**必须是「维护档案 + void + 未软删」—— 三条都要在，缺一条就会误删。"""
    source = (ROOT / "scripts" / "cleanup_void_maintenance_archives.py").read_text(
        encoding="utf-8"
    )
    assert "ArchiveType.MAINTENANCE" in source
    assert "ArchiveStatus.VOID" in source
    assert "deleted_at.is_(None)" in source
    # 不许顺手把项目档案也扫进来
    assert "ArchiveType.PROJECT" not in source
