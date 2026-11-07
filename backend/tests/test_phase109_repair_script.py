"""Phase 109 §2.3：`scripts/repair_project_archive_item_status.py` 回归测试。

覆盖（对齐 §2.3 写入口径）：

- 纯函数 `is_drift` / `plan_reason` 矩阵；
- `build_plans` 只收漂移行、防御性跳过非漂移值；
- dry-run **不写库**（不 commit、不改状态、无审计），清单导出正确；
- `--apply` 单行成功 → 材料置 `archived` + 审计（`operation_type=repair_project_item_status`）；
- 幂等（状态已非漂移 → 跳过）；
- 复查发现档案已非「项目 + 已归档」→ 跳过；
- 单行失败**不回滚整批**；
- **绝不硬删**：AST 审查脚本源码无任何 delete 调用 / `del` 语句。

`scripts/` 不进 pytest 收集，故按**文件路径**用 importlib 加载。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
SCRIPT_FILENAME = "repair_project_archive_item_status.py"


def _load(module_name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, SCRIPTS_DIR / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


p108 = _load("p108_repair_project_item_status", SCRIPT_FILENAME)


# --------------------------------------------------------------------------- 桩
class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> _Rows:
        return _Rows(self._rows)

    def first(self) -> Any:
        return self._rows[0] if self._rows else None


class _ScriptSession:
    """脚本用最小 session 桩。`execute` 走队列，`get` 走 map，`commit`/`rollback` 计数。"""

    def __init__(
        self,
        *,
        execute_queue: list[list[Any]] | None = None,
        get_map: dict[Any, Any] | None = None,
    ) -> None:
        self._execute_queue = list(execute_queue or [])
        self._get_map = dict(get_map or {})
        self.committed = 0
        self.rolled = 0

    async def execute(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._execute_queue.pop(0) if self._execute_queue else [])

    async def scalars(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._execute_queue.pop(0) if self._execute_queue else [])

    async def get(self, entity: Any, pk: Any) -> Any:
        return self._get_map.get((entity, int(pk))) or self._get_map.get(entity)

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled += 1


class _Ctx:
    def __init__(self, session: Any) -> None:
        self._session = session

    async def __aenter__(self) -> Any:
        return self._session

    async def __aexit__(self, *exc: Any) -> bool:
        return False


class _Factory:
    def __init__(self, session: Any) -> None:
        self._session = session

    def __call__(self) -> _Ctx:
        return _Ctx(self._session)


def _record_audits(monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake_log(_session: Any, **kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(module.audit_repository, "create_operation_log", fake_log)
    return calls


def _mk_item(item_id: int, *, archive_id: int = 519, user_id: int = 3, status: str = "draft") -> SimpleNamespace:
    return SimpleNamespace(
        id=item_id, archive_id=archive_id, user_id=user_id, status=status
    )


def _mk_archive(
    *, archive_id: int = 519, archive_type: str = "PROJECT", status: str = "archived"
) -> SimpleNamespace:
    return SimpleNamespace(id=archive_id, archive_type=archive_type, status=status)


# =========================================================================== #
# 纯函数
# =========================================================================== #
@pytest.mark.parametrize(
    ("status", "expected"),
    [
        ("draft", True),
        ("pending", True),
        ("rejected", True),
        ("submitted", True),
        ("reviewing", True),
        ("archived", False),
        ("cancelled", False),
    ],
)
def test_is_drift_matrix(status: str, expected: bool) -> None:
    assert p108.is_drift(status) is expected


def test_plan_reason_mentions_old_and_new() -> None:
    reason = p108.plan_reason("draft")
    assert "draft" in reason
    assert p108.NEW_ITEM_STATUS in reason


# =========================================================================== #
# build_plans
# =========================================================================== #
@pytest.mark.asyncio
async def test_build_plans_keeps_only_drift_rows() -> None:
    """只收「已归档项目档案 + 漂移状态」的行；防御性跳过非漂移值。"""
    rows = [
        (_mk_item(755, status="draft"), "P-C-JX-…-519"),
        (_mk_item(756, status="rejected"), "P-C-JX-…-519"),
        (_mk_item(757, status="archived"), "P-C-JX-…-519"),  # 已同步 → 跳过
        (_mk_item(758, status="cancelled"), "P-C-JX-…-519"),  # 作废 → 跳过
    ]
    session = _ScriptSession(execute_queue=[rows])

    plans = await p108.build_plans(session)

    assert [p.item_id for p in plans] == [755, 756]
    assert all(p.new_status == "archived" for p in plans)
    assert plans[0].archive_no == "P-C-JX-…-519"
    assert plans[0].old_status == "draft"


# =========================================================================== #
# dry-run / apply
# =========================================================================== #
@pytest.mark.asyncio
async def test_dry_run_writes_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """dry-run：不 commit、不改状态、无审计，只导出清单。"""
    audits = _record_audits(monkeypatch, p108)
    item = _mk_item(755, status="draft")
    session = _ScriptSession(execute_queue=[[(item, "P-C-JX-…-519")]])
    manifest = tmp_path / "p108.json"

    code = await p108.run(apply=False, factory=_Factory(session), manifest=str(manifest))

    assert code == 0
    assert session.committed == 0
    assert session.rolled == 1
    assert audits == []
    assert item.status == "draft"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["count"] == 1
    assert payload["new_status"] == "archived"
    assert payload["archives"] == [519]
    assert payload["rows"][0]["item_id"] == 755
    assert payload["rows"][0]["old_status"] == "draft"


@pytest.mark.asyncio
async def test_apply_syncs_and_audits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`--apply`：漂移行置 archived + 审计留痕（只改状态列）。"""
    audits = _record_audits(monkeypatch, p108)
    item = _mk_item(755, status="draft")
    archive = _mk_archive(archive_id=519)
    session = _ScriptSession(
        execute_queue=[[(item, "P-C-JX-…-519")]],
        get_map={p108.MaintenanceItem: item, p108.Archive: archive},
    )

    code = await p108.run(
        apply=True, factory=_Factory(session), manifest=str(tmp_path / "p108.json")
    )

    assert code == 0
    assert item.status == "archived"
    assert session.committed == 1
    assert len(audits) == 1
    assert audits[0]["operation_type"] == p108.SYNC_OPERATION
    assert audits[0]["detail"]["previous_status"] == "draft"
    assert audits[0]["detail"]["new_status"] == "archived"


@pytest.mark.asyncio
async def test_apply_plan_idempotent_when_not_drift() -> None:
    """幂等：状态已非漂移值 → 跳过（不写库）。"""
    session = _ScriptSession(get_map={p108.MaintenanceItem: _mk_item(755, status="archived")})
    plan = p108.Plan(
        item_id=755,
        archive_id=519,
        archive_no="P-C-JX-…-519",
        user_id=3,
        old_status="draft",
        new_status="archived",
        reason="r",
    )
    ok, note = await p108.apply_plan(_Factory(session), plan)
    assert ok is False
    assert "幂等跳过" in note
    assert session.committed == 0


@pytest.mark.asyncio
async def test_apply_plan_skips_when_archive_no_longer_archived() -> None:
    """复查发现档案已非「项目 + 已归档」→ 跳过（不误写）。"""
    session = _ScriptSession(
        get_map={
            p108.MaintenanceItem: _mk_item(755, status="draft"),
            p108.Archive: _mk_archive(archive_id=519, status="draft"),
        }
    )
    plan = p108.Plan(
        item_id=755,
        archive_id=519,
        archive_no="P-C-JX-…-519",
        user_id=3,
        old_status="draft",
        new_status="archived",
        reason="r",
    )
    ok, note = await p108.apply_plan(_Factory(session), plan)
    assert ok is False
    assert "跳过" in note
    assert session.committed == 0


@pytest.mark.asyncio
async def test_single_row_failure_does_not_rollback_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """单行失败**不回滚整批**：其余行继续处理，退出码 1。"""
    _record_audits(monkeypatch, p108)
    good = _mk_item(755, status="draft")
    bad = _mk_item(756, status="draft")
    session = _ScriptSession(
        execute_queue=[[(good, "A"), (bad, "A")]],
        get_map={p108.MaintenanceItem: good, p108.Archive: _mk_archive()},
    )
    calls: list[int] = []

    async def fake_apply(_factory: Any, plan: Any) -> tuple[bool, str]:
        calls.append(plan.item_id)
        if plan.item_id == 756:
            raise RuntimeError("模拟单行失败")
        good.status = "archived"
        return True, "ok"

    monkeypatch.setattr(p108, "apply_plan", fake_apply)

    code = await p108.run(
        apply=True, factory=_Factory(session), manifest=str(tmp_path / "p108.json")
    )

    assert code == 1
    assert calls == [755, 756]
    assert good.status == "archived"


# =========================================================================== #
# 源码审查：绝不硬删
# =========================================================================== #
def test_source_never_hard_deletes() -> None:
    """AST 审查：脚本源码无任何 `del` 语句或 `.delete(...)` 调用（只改状态列）。"""
    src = (SCRIPTS_DIR / SCRIPT_FILENAME).read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        assert not isinstance(node, ast.Delete), "脚本出现 del 语句（违反「绝不硬删」）"
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            assert name != "delete", "脚本出现 delete() 调用（违反「绝不硬删」）"
