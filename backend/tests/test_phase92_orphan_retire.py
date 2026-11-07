"""孤儿材料退场脚本 `retire_orphan_materials.py` 的纯函数矩阵 + 边界钉子（离线，无需 PG）。

沿革：本文件原为 **Phase 92 §I.9** 契约（目标集只含 `draft`）。**Phase 97 §5.2 取代**
其中两条——目标集扩为 `draft` + `finalized`，并在退场前**导出清单**。本文件已按 Phase 97
口径改写（`finalized` 由「跳过」翻转为「退场」）。

`scripts/` 不进 pytest 收集路径，故按文件路径加载脚本，覆盖：
  1. **目标筛选**（无档案 + `draft`/`finalized`）—— 含「有档案 → 跳过」「已作废 → 跳过」；
  2. **幂等**（退场后 `status` 已非目标状态 → 复跑第二次目标数 = 0）；
  3. **dry-run 不写库 / --apply 只写一次**（注入假 factory + 打桩 `build_plans` / `apply_plan`）；
  4. **清单导出**（`write_manifest` / `manifest_rows`）；
  5. **边界**（**绝不硬删**、只改 `status`、`--apply` 非默认、dry-run 显式 `rollback()`）；
  6. **SQL 条件**（`archive_id IS NULL` + `status IN (...)`）钉死，防后人放宽。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "retire_orphan_materials.py"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """按文件路径加载退场脚本（`scripts/` 不在包内，需手动加载）。"""
    spec = importlib.util.spec_from_file_location("retire_orphan_materials", _SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # 先登记进 sys.modules：脚本带 `from __future__ import annotations` + `@dataclass`，
    # `dataclasses` 处理字符串注解时要按 `cls.__module__` 回查模块（否则 NoneType 报错）。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _item(**over: Any) -> SimpleNamespace:  # noqa: ANN401
    base: dict[str, Any] = {
        "id": 209,
        "archive_id": None,
        "form_id": 3,
        "form_instance_id": None,
        "user_id": 7,
        "status": "draft",
    }
    base.update(over)
    return SimpleNamespace(**base)


# --------------------------------------------------------------------------- 目标筛选矩阵


def test_is_target_picks_draft_orphan(script: ModuleType) -> None:
    """无档案 + draft → 目标（孤儿 + 编辑中）。"""
    assert script.is_target(_item()) is True


def test_is_target_picks_finalized_orphan(script: ModuleType) -> None:
    """无档案 + finalized → **目标**（Phase 97 §5.2：已提交孤儿同样退场，不硬删）。"""
    assert script.is_target(_item(status="finalized")) is True


def test_is_target_skips_cancelled_orphan(script: ModuleType) -> None:
    """无档案 + cancelled → 非目标（已作废，历史留档）。"""
    assert script.is_target(_item(status="cancelled")) is False


def test_is_target_skips_with_archive(script: ModuleType) -> None:
    """有档案（非孤儿）→ 非目标，即便它是 draft。"""
    assert script.is_target(_item(archive_id=263)) is False


def test_is_target_matrix(script: ModuleType) -> None:
    """四态矩阵：只有「无档案 + draft/finalized」进目标集（Phase 97 §5.2）。"""
    items = [
        _item(id=1, archive_id=None, status="draft"),  # 目标
        _item(id=2, archive_id=None, status="cancelled"),  # 已作废孤儿
        _item(id=3, archive_id=None, status="finalized"),  # 已提交孤儿（Phase 97 起是目标）
        _item(id=4, archive_id=263, status="draft"),  # 有档案
    ]
    targets = [i.id for i in items if script.is_target(i)]
    assert targets == [1, 3]


# --------------------------------------------------------------------------- decide


def test_decide_retires_orphan_draft(script: ModuleType) -> None:
    action, reason = script.decide(_item())
    assert action == script.ACTION_RETIRE
    assert "作废留档" in reason


def test_decide_retires_orphan_finalized(script: ModuleType) -> None:
    """Phase 97 §5.2：finalized 孤儿同样 retire。"""
    action, reason = script.decide(_item(status="finalized"))
    assert action == script.ACTION_RETIRE
    assert "finalized" in reason


def test_decide_skips_with_archive(script: ModuleType) -> None:
    action, reason = script.decide(_item(archive_id=263))
    assert action == script.ACTION_SKIP
    assert "非孤儿" in reason


def test_decide_skips_cancelled_orphan(script: ModuleType) -> None:
    action, reason = script.decide(_item(status="cancelled"))
    assert action == script.ACTION_SKIP
    assert "非目标状态" in reason


def test_is_target_agrees_with_decide(script: ModuleType) -> None:
    """`is_target` 与 `decide` 同源：目标 ⇔ 判定为 retire。"""
    for item in (
        _item(),
        _item(status="finalized"),
        _item(status="cancelled"),
        _item(archive_id=263),
    ):
        is_retire = script.decide(item)[0] == script.ACTION_RETIRE
        assert script.is_target(item) is is_retire


def test_second_run_yields_no_targets(script: ModuleType) -> None:
    """**幂等实证**：退场后（状态已改 cancelled）复跑 → 目标数 = 0。"""
    after_retire = [
        _item(id=1, status="cancelled"),
        _item(id=2, status="cancelled"),
    ]
    targets = [i.id for i in after_retire if script.is_target(i)]
    assert targets == []


# --------------------------------------------------------------------------- 清单导出


def test_manifest_rows_pure(script: ModuleType) -> None:
    """`manifest_rows` 把计划转成可序列化行（纯函数）。"""
    plan = script.Plan(
        item_id=209, user_id=7, status="finalized", action=script.ACTION_RETIRE, reason="r"
    )
    rows = script.manifest_rows([plan])
    assert rows == [
        {
            "item_id": 209,
            "user_id": 7,
            "status": "finalized",
            "action": script.ACTION_RETIRE,
            "reason": "r",
        }
    ]


def test_write_manifest_writes_json(tmp_path: Path, script: ModuleType) -> None:
    """`write_manifest` 落一个 JSON 文件，含 `target_statuses` / `count` / `rows`。"""
    plan = script.Plan(
        item_id=1, user_id=7, status="draft", action=script.ACTION_RETIRE, reason="r"
    )
    out = script.write_manifest([plan], tmp_path / "m.json")
    data = json.loads(Path(out).read_text(encoding="utf-8"))
    assert data["count"] == 1
    assert data["target_statuses"] == list(script.TARGET_STATUSES)
    assert data["rows"][0]["item_id"] == 1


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
    """假 session 工厂：`run()` 会以 `factory()` 取上下文管理器 → 返回**可调用对象**。"""
    return _FakeCtx()


def _plan(script: ModuleType) -> Any:  # noqa: ANN401
    return script.Plan(
        item_id=209,
        user_id=7,
        status="draft",
        action=script.ACTION_RETIRE,
        reason="无档案孤儿 + draft → 置 cancelled（作废留档）",
    )


def _patch(monkeypatch: pytest.MonkeyPatch, script: ModuleType, calls: list[Any]) -> None:
    async def fake_build(_session: Any) -> list[Any]:  # noqa: ANN401
        return [_plan(script)]

    async def fake_apply(_factory: Any, plan: Any) -> tuple[bool, str]:  # noqa: ANN401
        calls.append(plan)
        return True, script.ACTION_RETIRE

    monkeypatch.setattr(script, "build_plans", fake_build)
    monkeypatch.setattr(script, "apply_plan", fake_apply)


def test_dry_run_default_does_not_write(
    monkeypatch: pytest.MonkeyPatch, script: ModuleType, tmp_path: Path
) -> None:
    """dry-run（默认）**绝不**调 `apply_plan` → 未写库；但**仍导出清单**。"""
    calls: list[Any] = []
    _patch(monkeypatch, script, calls)
    manifest = tmp_path / "m.json"
    rc = asyncio.run(
        script.run(apply=False, factory=_fake_factory, manifest=str(manifest))
    )
    assert calls == []
    assert rc == 0
    assert manifest.exists()


def test_apply_writes_exactly_once(
    monkeypatch: pytest.MonkeyPatch, script: ModuleType, tmp_path: Path
) -> None:
    """`--apply` → 每条目标**只**调一次 `apply_plan`。"""
    calls: list[Any] = []
    _patch(monkeypatch, script, calls)
    rc = asyncio.run(
        script.run(apply=True, factory=_fake_factory, manifest=str(tmp_path / "m.json"))
    )
    assert len(calls) == 1
    assert rc == 0


def test_apply_failure_returns_nonzero(
    monkeypatch: pytest.MonkeyPatch, script: ModuleType, tmp_path: Path
) -> None:
    """`--apply` 单行失败 → 退出码 1（提示仍有未退场行）。"""

    async def fake_build(_session: Any) -> list[Any]:  # noqa: ANN401
        return [_plan(script)]

    async def fake_apply(_factory: Any, _plan: Any) -> tuple[bool, str]:  # noqa: ANN401
        raise RuntimeError("行已不存在")

    monkeypatch.setattr(script, "build_plans", fake_build)
    monkeypatch.setattr(script, "apply_plan", fake_apply)
    rc = asyncio.run(
        script.run(apply=True, factory=_fake_factory, manifest=str(tmp_path / "m.json"))
    )
    assert rc == 1


# --------------------------------------------------------------------------- 常量 / 源码边界


def test_retire_operation_logged(script: ModuleType) -> None:
    """退场写审计日志，动作码 = `retire_orphan_material`。"""
    assert script.RETIRE_OPERATION == "retire_orphan_material"


def test_target_and_retired_status_constants(script: ModuleType) -> None:
    """Phase 97 §5.2：目标 = `draft` + `finalized`；退场 = `cancelled`。"""
    assert script.TARGET_STATUS == "draft"
    assert script.TARGET_STATUSES == ("draft", "finalized")
    assert script.RETIRED_STATUS == "cancelled"


def test_script_never_hard_deletes(script: ModuleType) -> None:
    """边界：**绝不硬删**（不调 `session.delete(...)`）。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "session.delete(" not in src
    assert ".delete(" not in src


def test_script_does_not_touch_instance(script: ModuleType) -> None:
    """边界：退场只改 `status`，**不碰** `form_instance_id`。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "form_instance_id =" not in src


def test_script_target_filter_pins_sql(script: ModuleType) -> None:
    """源码钉住目标筛选的 SQL 条件（无档案 + 目标状态集），防后人放宽。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "MaintenanceItem.archive_id.is_(None)" in src
    assert "MaintenanceItem.status.in_(list(TARGET_STATUSES))" in src


def test_dry_run_default_and_explicit_rollback(script: ModuleType) -> None:
    """`--apply` 非默认；dry-run 路径含**显式** `rollback()`（不写库）。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert "parser.set_defaults(apply=False)" in src
    assert "await session.rollback()" in src


def test_manifest_exported_before_retire(script: ModuleType) -> None:
    """**清单先于退场**：`run()` 里 `write_manifest` 必须出现在 `apply_plan` 调用之前。"""
    src = _SCRIPT_PATH.read_text(encoding="utf-8")
    assert src.index("write_manifest(plans") < src.index("await apply_plan(factory, plan)")
