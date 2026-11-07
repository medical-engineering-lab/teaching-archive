"""Phase 92 §F.F 收口：存量回填脚本 `backfill_material_instances.py` 的纯函数矩阵 + 边界钉子（离线，无需 PG）。

`scripts/` 不进 pytest 收集路径，故按文件路径加载脚本，并对：
  1. **目标筛选**（有表 + 无实例 + 档案未删）—— 含「档案已软删 → 跳过」；
  2. **幂等**（`form_instance_id` 已非空 → 非目标 → 复跑第二次目标数 = 0）；
  3. **dry-run 不写库 / --apply 只写一次**（注入假 factory + 打桩 `build_plans` / `apply_plan`）；
  4. **边界**（只调 `open_manual_instance`、绝不硬删；dry-run 显式 `rollback()`；`--apply` 非默认）
做单测矩阵。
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
    Path(__file__).resolve().parents[1] / "scripts" / "backfill_material_instances.py"
)


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """按文件路径加载回填脚本（`scripts/` 不在包内，需手动加载）。"""
    spec = importlib.util.spec_from_file_location("backfill_material_instances", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # 先登记进 sys.modules：脚本带 `from __future__ import annotations` + `@dataclass`，
    # `dataclasses` 处理字符串注解时要按 `cls.__module__` 回查模块（否则 NoneType 报错）。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _item(**over: Any) -> SimpleNamespace:  # noqa: ANN401
    base: dict[str, Any] = {
        "id": 249,
        "archive_id": 247,
        "form_id": 12,
        "form_instance_id": None,
        "user_id": 5,
        "year": 2026,
        "term": 0,
        "college_id": 1,
        "department_id": 2,
    }
    base.update(over)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------------- 目标筛选


def test_decide_backfills_material_with_form_without_instance(script: ModuleType) -> None:
    """有表（form_id 非空）+ 无实例 + 档案未删 → 回填。"""
    action, reason = script.decide(_item(), archive_deleted=False)
    assert action == script.ACTION_BACKFILL
    assert "开实例并回填" in reason


def test_decide_skips_attachment_only_material(script: ModuleType) -> None:
    """仅附件材料（form_id 为空，设计上不建实例）→ 跳过。"""
    action, reason = script.decide(_item(form_id=None), archive_deleted=False)
    assert action == script.ACTION_SKIP
    assert "仅附件" in reason


def test_decide_skips_existing_instance(script: ModuleType) -> None:
    """**幂等**：已有实例 → 非目标 → 跳过（不会重复开实例）。"""
    action, reason = script.decide(_item(form_instance_id=900), archive_deleted=False)
    assert action == script.ACTION_SKIP
    assert "已有实例" in reason


def test_decide_skips_deleted_archive(script: ModuleType) -> None:
    """**档案已软删 → 跳过**（不复活已删档案下的材料）。"""
    action, reason = script.decide(_item(), archive_deleted=True)
    assert action == script.ACTION_SKIP
    assert "已删除" in reason


def test_decide_skips_unlinked_material(script: ModuleType) -> None:
    """材料未关联档案（archive_id 为空）→ 跳过（防御性兜底）。"""
    action, reason = script.decide(_item(archive_id=None), archive_deleted=False)
    assert action == script.ACTION_SKIP
    assert "未关联档案" in reason


def test_decide_deleted_archive_beats_form_gate(script: ModuleType) -> None:
    """判定次序：档案已删优先于其它条件（即便有表无实例也一律跳过）。"""
    action, _reason = script.decide(_item(form_instance_id=None), archive_deleted=True)
    assert action == script.ACTION_SKIP


# --------------------------------------------------------------------------- is_target 矩阵


def test_is_target_picks_only_missing_instance(script: ModuleType) -> None:
    """四态矩阵：只有「有表 + 无实例 + 已关联档案」进目标集。"""
    items = [
        _item(id=1, form_id=5, form_instance_id=None),  # 目标
        _item(id=2, form_id=6, form_instance_id=901),  # 已有实例
        _item(id=3, form_id=None, form_instance_id=None),  # 仅附件
        _item(id=4, form_id=7, form_instance_id=None, archive_id=None),  # 未关联档案
    ]
    targets = [i.id for i in items if script.is_target(i, archive_deleted=False)]
    assert targets == [1]


def test_is_target_skips_deleted_archive(script: ModuleType) -> None:
    assert script.is_target(_item(), archive_deleted=True) is False


def test_second_run_yields_no_targets(script: ModuleType) -> None:
    """**幂等实证**：回填后（都带上实例）复跑 → 目标数 = 0。"""
    after_backfill = [
        _item(id=1, form_id=5, form_instance_id=910),
        _item(id=2, form_id=6, form_instance_id=911),
    ]
    targets = [i.id for i in after_backfill if script.is_target(i, archive_deleted=False)]
    assert targets == []


def test_is_target_agrees_with_decide(script: ModuleType) -> None:
    """`is_target` 与 `decide` 同源：目标 ⇔ 判定为 backfill。"""
    for item, deleted in (
        (_item(), False),
        (_item(form_id=None), False),
        (_item(form_instance_id=1), False),
        (_item(), True),
    ):
        is_backfill = script.decide(item, archive_deleted=deleted)[0] == script.ACTION_BACKFILL
        assert script.is_target(item, archive_deleted=deleted) is is_backfill


# --------------------------------------------------------------------------- run()：dry-run / apply


class _FakeSession:
    async def rollback(self) -> None:  # dry-run 显式回滚用
        return None


class _FakeCtx:
    async def __aenter__(self) -> _FakeSession:
        return _FakeSession()

    async def __aexit__(self, *exc: object) -> bool:
        return False


def _fake_factory() -> _FakeCtx:
    """假 session 工厂：`run()` 会以 `factory()` 取上下文管理器 → 这里返回的是**可调用对象本身**。"""
    return _FakeCtx()


def _plan(script: ModuleType) -> Any:  # noqa: ANN401
    return script.Plan(
        item_id=249,
        archive_id=247,
        form_id=12,
        member_user_id=5,
        action=script.ACTION_BACKFILL,
        reason="有表无实例 → 开实例并回填",
    )


def _patch(monkeypatch: pytest.MonkeyPatch, script: ModuleType, calls: list[Any]) -> None:
    async def fake_build(_session: Any) -> list[Any]:  # noqa: ANN401
        return [_plan(script)]

    async def fake_apply(_factory: Any, plan: Any, *, created_by: int | None) -> tuple[bool, str]:  # noqa: ANN401
        calls.append(plan)
        return True, script.ACTION_BACKFILL

    monkeypatch.setattr(script, "build_plans", fake_build)
    monkeypatch.setattr(script, "apply_plan", fake_apply)


def test_dry_run_default_does_not_write(
    monkeypatch: pytest.MonkeyPatch, script: ModuleType
) -> None:
    """dry-run（默认）**绝不**调 `apply_plan` → 未写库。"""
    calls: list[Any] = []
    _patch(monkeypatch, script, calls)
    rc = asyncio.run(script.run(apply=False, factory=_fake_factory))
    assert calls == []
    assert rc == 0


def test_apply_writes_exactly_once(monkeypatch: pytest.MonkeyPatch, script: ModuleType) -> None:
    """`--apply` → 每条目标**只**调一次 `apply_plan`。"""
    calls: list[Any] = []
    _patch(monkeypatch, script, calls)
    rc = asyncio.run(script.run(apply=True, factory=_fake_factory))
    assert len(calls) == 1
    assert rc == 0


def test_apply_failure_returns_nonzero(monkeypatch: pytest.MonkeyPatch, script: ModuleType) -> None:
    """`--apply` 单行失败 → 退出码 1（提示仍有未回填行）。"""
    async def fake_build(_session: Any) -> list[Any]:  # noqa: ANN401
        return [_plan(script)]

    async def fake_apply(_factory: Any, _plan: Any, *, created_by: int | None) -> tuple[bool, str]:  # noqa: ANN401
        raise RuntimeError("该表单已停用")

    monkeypatch.setattr(script, "build_plans", fake_build)
    monkeypatch.setattr(script, "apply_plan", fake_apply)
    rc = asyncio.run(script.run(apply=True, factory=_fake_factory))
    assert rc == 1


# --------------------------------------------------------------------------- 常量 / 源码边界


def test_backfill_operation_logged(script: ModuleType) -> None:
    """回填写审计日志，动作码 = `backfill_material_instance`。"""
    assert script.BACKFILL_OPERATION == "backfill_material_instance"


def test_script_opens_instance_via_service_only(script: ModuleType) -> None:
    """边界：**只**调 `form_service.open_manual_instance` 建实例，**绝不硬删**。"""
    src = Path(str(_SCRIPT_PATH)).read_text(encoding="utf-8")
    assert "open_manual_instance(" in src
    assert "session.delete(" not in src
    assert ".delete(" not in src


def test_script_target_filter_queries_deleted_null(script: ModuleType) -> None:
    """源码钉住目标筛选的 SQL 条件（有表 + 无实例 + 档案未删），防后人放宽。"""
    src = Path(str(_SCRIPT_PATH)).read_text(encoding="utf-8")
    assert "MaintenanceItem.form_id.is_not(None)" in src
    assert "MaintenanceItem.form_instance_id.is_(None)" in src
    assert "Archive.deleted_at.is_(None)" in src


def test_dry_run_default_and_explicit_rollback(script: ModuleType) -> None:
    """`--apply` 非默认；dry-run 路径含**显式** `rollback()`（不写库）。"""
    src = Path(str(_SCRIPT_PATH)).read_text(encoding="utf-8")
    assert "parser.set_defaults(apply=False)" in src
    assert "await session.rollback()" in src
