"""Phase 97 §5.1：项目档案「形态 A」附件清理脚本 `plan_phase92_project_attachment_cleanup.py`。

`scripts/` 不进 pytest 收集路径，故按文件路径加载。覆盖 §7.3 的脚本判据：
  1. **dry-run 不写库**（不调 `apply_plan`，且显式 `rollback()`）；
  2. **幂等**（已软删 / 已是目标形态 → 跳过；`decide` 矩阵）；
  3. **迁移与软删分支**（`pick_target_item` 唯一命中 → migrate，否则 soft_delete）；
  4. **不回滚整批**（单行失败只影响该行，退出码 1，其余行仍处理）；
  5. **审计可查**（两个 operation_type 常量 + 源码含 `create_operation_log`）；
  6. **绝不硬删**（无 `session.delete(` / 不调 `storage_driver.delete`）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "plan_phase92_project_attachment_cleanup.py"
)


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "plan_phase92_project_attachment_cleanup", _SCRIPT_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _item(item_id: int, *, instance_id: int | None, archive_id: int | None) -> Any:  # noqa: ANN401
    return SimpleNamespace(id=item_id, form_instance_id=instance_id, archive_id=archive_id)


# --------------------------------------------------------------------------- decide 矩阵


def test_decide_keeps_shape_b(script: ModuleType) -> None:
    """有材料（形态 B）→ keep。"""
    assert script.decide(has_material=True, target_item_id=None) == script.ACTION_KEEP


def test_decide_migrates_when_target_found(script: ModuleType) -> None:
    """无材料 + 定位到唯一材料 → migrate。"""
    assert script.decide(has_material=False, target_item_id=77) == script.ACTION_MIGRATE


def test_decide_soft_deletes_when_no_target(script: ModuleType) -> None:
    """无材料 + 定位不到材料 → soft_delete。"""
    assert script.decide(has_material=False, target_item_id=None) == script.ACTION_SOFT_DELETE


# --------------------------------------------------------------------------- pick_target_item


def test_pick_target_item_unique_hit(script: ModuleType) -> None:
    """唯一「同档案 + 同实例」材料 → 返回其 id。"""
    items = [
        _item(1, instance_id=9, archive_id=100),
        _item(2, instance_id=9, archive_id=200),  # 异档案
    ]
    assert script.pick_target_item(items, instance_id=9, archive_id=100) == 1


def test_pick_target_item_zero_hit(script: ModuleType) -> None:
    """零命中 → None（→ 软删）。"""
    items = [_item(1, instance_id=8, archive_id=100)]
    assert script.pick_target_item(items, instance_id=9, archive_id=100) is None


def test_pick_target_item_ambiguous_returns_none(script: ModuleType) -> None:
    """**多个候选不猜** → None（避免错挂）。"""
    items = [
        _item(1, instance_id=9, archive_id=100),
        _item(2, instance_id=9, archive_id=100),
    ]
    assert script.pick_target_item(items, instance_id=9, archive_id=100) is None


def test_pick_target_item_without_instance(script: ModuleType) -> None:
    """无实例（`instance_id is None`）→ None。"""
    assert script.pick_target_item([], instance_id=None, archive_id=100) is None


# --------------------------------------------------------------------------- run()：dry-run / apply


class _FakeSession:
    def __init__(self) -> None:
        self.rolled_back = False

    async def rollback(self) -> None:
        self.rolled_back = True


class _FakeCtx:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session

    async def __aenter__(self) -> _FakeSession:
        return self._session

    async def __aexit__(self, *exc: object) -> bool:
        return False


def _factory_holder() -> tuple[Any, list[_FakeSession]]:
    sessions: list[_FakeSession] = []

    def factory() -> _FakeCtx:
        session = _FakeSession()
        sessions.append(session)
        return _FakeCtx(session)

    return factory, sessions


def _plan(script: ModuleType, att_id: int, action: str, target: int | None = None) -> Any:  # noqa: ANN401
    return script.Plan(
        att_id=att_id,
        shape=script.SHAPE_A,
        action=action,
        target_item_id=target,
        archive_no="P-1",
        file_name="f.pdf",
    )


def test_dry_run_does_not_write(monkeypatch: pytest.MonkeyPatch, script: ModuleType) -> None:
    """dry-run（默认）**不调** `apply_plan`，且**显式 rollback**。"""
    factory, sessions = _factory_holder()
    calls: list[Any] = []

    async def fake_build(_session: Any) -> tuple[list[Any], int]:  # noqa: ANN401
        return [_plan(script, 1, script.ACTION_SOFT_DELETE)], 3

    async def fake_apply(_factory: Any, plan: Any) -> tuple[bool, str]:  # noqa: ANN401
        calls.append(plan)
        return True, script.ACTION_SOFT_DELETE

    monkeypatch.setattr(script, "build_plans", fake_build)
    monkeypatch.setattr(script, "apply_plan", fake_apply)
    rc = asyncio.run(script.run(apply=False, factory=factory))
    assert calls == []
    assert rc == 0
    assert sessions and sessions[0].rolled_back is True


def test_apply_processes_only_todo(monkeypatch: pytest.MonkeyPatch, script: ModuleType) -> None:
    """`--apply` 只处理非 keep 行（keep 不进 `apply_plan`）。"""
    factory, _ = _factory_holder()
    calls: list[Any] = []

    async def fake_build(_session: Any) -> tuple[list[Any], int]:  # noqa: ANN401
        return [
            _plan(script, 1, script.ACTION_KEEP),
            _plan(script, 2, script.ACTION_MIGRATE, 77),
            _plan(script, 3, script.ACTION_SOFT_DELETE),
        ], 0

    async def fake_apply(_factory: Any, plan: Any) -> tuple[bool, str]:  # noqa: ANN401
        calls.append(plan)
        return True, plan.action

    monkeypatch.setattr(script, "build_plans", fake_build)
    monkeypatch.setattr(script, "apply_plan", fake_apply)
    rc = asyncio.run(script.run(apply=True, factory=factory))
    assert [c.att_id for c in calls] == [2, 3]
    assert rc == 0


def test_single_row_failure_does_not_rollback_batch(
    monkeypatch: pytest.MonkeyPatch, script: ModuleType
) -> None:
    """**不回滚整批**：中间一行抛错 → 其余行仍被处理，退出码 1。"""
    factory, _ = _factory_holder()
    seen: list[int] = []

    async def fake_build(_session: Any) -> tuple[list[Any], int]:  # noqa: ANN401
        return [
            _plan(script, 1, script.ACTION_SOFT_DELETE),
            _plan(script, 2, script.ACTION_SOFT_DELETE),
            _plan(script, 3, script.ACTION_SOFT_DELETE),
        ], 0

    async def fake_apply(_factory: Any, plan: Any) -> tuple[bool, str]:  # noqa: ANN401
        seen.append(plan.att_id)
        if plan.att_id == 2:
            raise RuntimeError("撞唯一键")
        return True, plan.action

    monkeypatch.setattr(script, "build_plans", fake_build)
    monkeypatch.setattr(script, "apply_plan", fake_apply)
    rc = asyncio.run(script.run(apply=True, factory=factory))
    assert seen == [1, 2, 3]  # 第 2 行失败后仍继续
    assert rc == 1


# --------------------------------------------------------------------------- 常量 / 源码边界


def test_audit_operations_pinned(script: ModuleType) -> None:
    """审计可查：两个 operation_type 写死。"""
    assert script.OP_MIGRATE == "migrate_project_attachment"
    assert script.OP_SOFT_DELETE == "soft_delete_project_attachment"


def test_script_writes_audit_log(script: ModuleType) -> None:
    """源码含 `create_operation_log`（审计可查）。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "create_operation_log" in src


def _code_only() -> str:
    """剥掉 docstring 与 `#` 行注释后的源码。

    脚本 docstring 会**文档化**「不调 `session.delete(...)` / `storage_driver.delete(...)`」
    → 裸串断言必误命中自己的注释。故先剥注释再断言（与前端「先剥注释」同族）。
    """
    import re

    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    src = re.sub(r'"""[\s\S]*?"""', "", src)  # 模块 / 函数 docstring
    src = re.sub(r"#[^\n]*", "", src)  # 行注释
    return src


def test_script_never_hard_deletes(script: ModuleType) -> None:
    """边界：**不硬删物理文件 / 不 `session.delete`**（剥注释后审查）。"""
    code = _code_only()
    assert "session.delete(" not in code
    assert ".delete(" not in code
    assert "storage_driver.delete" not in code


def test_script_soft_deletes_not_hard(script: ModuleType) -> None:
    """软删分支只写 `deleted_at`。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "att.deleted_at = dt.datetime.now" in src


def test_dry_run_default_and_rollback(script: ModuleType) -> None:
    """`--apply` 非默认；dry-run 路径含显式 `rollback()`。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "parser.set_defaults(apply=False)" in src
    assert "await session.rollback()" in src


def test_disposition_map_covers_all_actions(script: ModuleType) -> None:
    """处置文案表覆盖三种动作。"""
    assert set(script.DISPOSITION) == {
        script.ACTION_KEEP,
        script.ACTION_MIGRATE,
        script.ACTION_SOFT_DELETE,
    }
