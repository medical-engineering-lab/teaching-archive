"""Phase 204 §B 存量脚本的回归测试。

`scripts/repair_stuck_cancelled_materials.py`：清理「作废了但一直没真删」的材料
（263/308、284/372、285/374）。

覆盖（对齐方案 §3.5 写入口径）：

- 判据只看 `cancelled + prev_status 非空`，且**清完必须还剩 ≥ 1 份有效材料**；
- dry-run 不写库（不 commit、不调删除）；
- `--write` 缺 `--backup` → 退出码 2；
- 落库复用服务层级联删除 `_hard_delete_material`，并补 `material_delete_repaired` 审计；
- 幂等：材料已不在 / 已不是待删态 → 跳过；有效材料为 0 → 挡住。

`scripts/` 不进 pytest 收集，故按文件路径用 importlib 加载。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


def _load(module_name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, SCRIPTS_DIR / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


repair = _load("p204_repair_stuck_cancelled", "repair_stuck_cancelled_materials.py")

ARCHIVE_ID = 285
ENTRY_ID = 374


# --------------------------------------------------------------------------- 桩


def _item(
    entry_id: int = ENTRY_ID,
    *,
    archive_id: int = ARCHIVE_ID,
    status: str = "cancelled",
    prev_status: str | None = "finalized",
    assignment_id: int | None = 177,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=entry_id,
        archive_id=archive_id,
        status=status,
        prev_status=prev_status,
        assignment_id=assignment_id,
        title=f"材料-{entry_id}",
    )


def _archive(archive_id: int = ARCHIVE_ID) -> SimpleNamespace:
    return SimpleNamespace(id=archive_id, archive_no=f"M-{archive_id}", name="维护档案")


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    def __init__(
        self,
        *,
        rows: list[Any] | None = None,
        live: int = 2,
        get_map: dict[Any, Any] | None = None,
    ) -> None:
        self._rows = list(rows or [])
        self._live = live
        self._get_map = dict(get_map or {})
        self.committed = 0
        self.rolled = 0

    async def scalars(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._rows)

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._live

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._get_map.get((model, int(pk))) or self._get_map.get(model)

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(first=lambda: (1, "admin", "管理员"))

    async def commit(self) -> None:
        self.committed += 1

    async def rollback(self) -> None:
        self.rolled += 1


class _Ctx:
    def __init__(self, session: _Session) -> None:
        self._session = session

    async def __aenter__(self) -> _Session:
        return self._session

    async def __aexit__(self, *exc: Any) -> bool:
        return False


class _Factory:
    def __init__(self, session: _Session) -> None:
        self._session = session

    def __call__(self) -> _Ctx:
        return _Ctx(self._session)


@pytest.fixture()
def audits(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    async def fake_create_operation_log(session: Any, **kwargs: Any) -> None:  # noqa: ARG001
        seen.append(kwargs)

    async def fake_principal(session: Any) -> Any:  # noqa: ARG001
        return SimpleNamespace(user_id=1)

    monkeypatch.setattr(repair.audit_repository, "create_operation_log", fake_create_operation_log)
    monkeypatch.setattr(repair, "_repair_principal", fake_principal)
    return seen


# --------------------------------------------------------------------------- 判据


def test_decide_repairs_when_archive_keeps_material() -> None:
    action, reason = repair.decide(1)
    assert action == "repair"
    assert "1 份" in reason


def test_decide_blocks_when_archive_would_be_empty() -> None:
    action, reason = repair.decide(0)
    assert action == "block"
    assert "空壳" in reason


# --------------------------------------------------------------------------- 盘点


def test_build_plans_maps_rows() -> None:
    session = _Session(rows=[_item()], live=2, get_map={(repair.Archive, ARCHIVE_ID): _archive()})
    import asyncio

    plans = asyncio.run(repair.build_plans(session))
    assert len(plans) == 1
    plan = plans[0]
    assert plan.entry_id == ENTRY_ID
    assert plan.archive_no == f"M-{ARCHIVE_ID}"
    assert plan.assignment_id == 177
    assert plan.live_materials == 2
    assert plan.action == "repair"


def test_build_plans_reuses_archive_count() -> None:
    """同档案的多条材料只算一次有效材料数（避免 N 次 count 查询）。"""
    session = _Session(
        rows=[_item(1), _item(2)],
        live=3,
        get_map={(repair.Archive, ARCHIVE_ID): _archive()},
    )
    import asyncio

    calls = 0
    original = session.get

    async def counting_get(model: Any, pk: Any) -> Any:
        nonlocal calls
        if model is repair.Archive:
            calls += 1
        return await original(model, pk)

    session.get = counting_get  # type: ignore[method-assign]
    plans = asyncio.run(repair.build_plans(session))
    assert len(plans) == 2
    assert calls == 1, "同一档案只查一次"


# --------------------------------------------------------------------------- 写入


def test_dry_run_does_not_write(audits: list[dict[str, Any]], tmp_path: Path) -> None:
    session = _Session(rows=[_item()], live=2)
    manifest = tmp_path / "m.json"
    import asyncio

    code = asyncio.run(repair.run(apply=False, factory=_Factory(session), manifest=str(manifest)))

    assert code == 0
    assert session.committed == 0
    assert audits == []
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["count"] == 1 and payload["repair"] == 1


def test_apply_plan_cascades_and_audits(
    monkeypatch: pytest.MonkeyPatch, audits: list[dict[str, Any]]
) -> None:
    item = _item()
    archive = _archive()
    session = _Session(
        live=2,
        get_map={(repair.MaintenanceItem, ENTRY_ID): item, (repair.Archive, ARCHIVE_ID): archive},
    )
    captured: list[dict[str, Any]] = []

    async def fake_hard(_s: Any, **kwargs: Any) -> dict[str, Any]:
        captured.append(kwargs)
        return {"transferred_to": None}

    monkeypatch.setattr(repair.archive_entry_service, "_hard_delete_material", fake_hard)
    plan = repair.Plan(
        entry_id=ENTRY_ID,
        archive_id=ARCHIVE_ID,
        archive_no=f"M-{ARCHIVE_ID}",
        title="材料-374",
        assignment_id=177,
        prev_status="finalized",
        live_materials=2,
        action="repair",
        reason="还有 2 份",
    )
    import asyncio

    ok, _note = asyncio.run(
        repair.apply_plan(_Factory(session), plan, backup="/root/x.dump")
    )

    assert ok is True
    assert captured and captured[0]["audit_action"] == "material_delete_repaired"
    assert captured[0]["item"] is item
    assert session.committed == 1
    detail = audits[-1]["detail"]
    assert detail["entry_id"] == ENTRY_ID
    assert detail["assignment_id"] == 177
    assert detail["backup"] == "/root/x.dump"


@pytest.mark.parametrize(
    "kwargs,needle",
    [
        ({"status": "finalized"}, "幂等跳过"),
        ({"prev_status": None}, "幂等跳过"),
    ],
    ids=["not-cancelled", "no-prev-status"],
)
def test_apply_plan_is_idempotent(
    kwargs: dict[str, Any], needle: str, monkeypatch: pytest.MonkeyPatch, audits: list[dict[str, Any]]
) -> None:
    item = _item()
    for key, value in kwargs.items():
        setattr(item, key, value)
    session = _Session(
        live=2, get_map={(repair.MaintenanceItem, ENTRY_ID): item, (repair.Archive, ARCHIVE_ID): _archive()}
    )
    called: list[Any] = []

    async def fake_hard(_s: Any, **kw: Any) -> Any:
        called.append(kw)
        return {}

    monkeypatch.setattr(repair.archive_entry_service, "_hard_delete_material", fake_hard)
    plan = repair.Plan(
        entry_id=ENTRY_ID,
        archive_id=ARCHIVE_ID,
        archive_no="M",
        title=None,
        assignment_id=None,
        prev_status="finalized",
        live_materials=2,
        action="repair",
        reason="x",
    )
    import asyncio

    ok, note = asyncio.run(repair.apply_plan(_Factory(session), plan, backup="/root/x.dump"))
    assert ok is False
    assert needle in note
    assert called == []
    assert session.committed == 0


def test_apply_plan_blocks_when_no_live_material(
    monkeypatch: pytest.MonkeyPatch, audits: list[dict[str, Any]]
) -> None:
    item = _item()
    session = _Session(
        live=0, get_map={(repair.MaintenanceItem, ENTRY_ID): item, (repair.Archive, ARCHIVE_ID): _archive()}
    )

    async def boom(_s: Any, **kw: Any) -> Any:  # noqa: ARG001
        raise AssertionError("有效材料为 0 时绝不能真删")

    monkeypatch.setattr(repair.archive_entry_service, "_hard_delete_material", boom)
    plan = repair.Plan(
        entry_id=ENTRY_ID,
        archive_id=ARCHIVE_ID,
        archive_no="M",
        title=None,
        assignment_id=None,
        prev_status="finalized",
        live_materials=0,
        action="repair",
        reason="x",
    )
    import asyncio

    ok, note = asyncio.run(repair.apply_plan(_Factory(session), plan, backup="/root/x.dump"))
    assert ok is False
    assert "空壳" in note
    assert session.committed == 0
    assert audits == []


# --------------------------------------------------------------------------- CLI


def test_write_requires_backup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["repair", "--write"])
    assert repair.main() == 2


def test_run_exit_code_is_one_when_blocked(
    monkeypatch: pytest.MonkeyPatch, audits: list[dict[str, Any]], tmp_path: Path
) -> None:
    session = _Session(rows=[_item(1), _item(2)], live=2)

    async def fake_apply(factory: Any, plan: Any, *, backup: str) -> tuple[bool, str]:  # noqa: ARG001
        return (True, "ok") if plan.entry_id == 1 else (False, "挡住")

    monkeypatch.setattr(repair, "apply_plan", fake_apply)
    import asyncio

    code = asyncio.run(
        repair.run(
            apply=True,
            backup="/root/x.dump",
            factory=_Factory(session),
            manifest=str(tmp_path / "m.json"),
        )
    )
    assert code == 1


def test_parse_ids_supports_repeat_and_comma() -> None:
    assert repair._parse_ids(None) is None
    assert repair._parse_ids(["263,284"]) == [263, 284]
    assert repair._parse_ids(["263", "284,285"]) == [263, 284, 285]
