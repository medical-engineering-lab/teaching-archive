"""Phase 99 §1/§6：`scripts/repair_missing_form_instances.py` 的回归测试。

覆盖（对齐写入口径）：

- 纯函数：`classify` 四档矩阵 / `is_target` 等价 / `owner_principal` 借归属人身份；
- dry-run **不写库**（只 rollback，不 commit）+ 清单导出内容正确；
- 单条 apply：走**线上同一条**补建链（注入桩）+ 写审计；
- 幂等：重复 apply / 已有实例 → 跳过（不 commit）；
- 非目标（已作废 / 仅附件）→ 拒绝写入；
- 归属人不存在 → 拒绝写入；
- `--apply-item` 的目标不在盘点结果里 → 退出码 1；
- 纪律：**无全表 UPDATE / 无 --apply-all**，只有 `--apply-item`。

`scripts/` 不进 pytest 收集，故按**文件路径**用 importlib 加载。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


def _load(module_name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, SCRIPTS_DIR / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


repair = _load("p99_repair_missing_form_instances", "repair_missing_form_instances.py")

from app.models.maintenance import MaintenanceItem  # noqa: E402
from app.models.user import User  # noqa: E402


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
    """脚本用最小 session 桩（scalars / scalar / get / commit / rollback）。"""

    def __init__(
        self,
        *,
        scalars_queue: list[list[Any]] | None = None,
        scalar_queue: list[Any] | None = None,
        get_map: dict[Any, Any] | None = None,
    ) -> None:
        self._scalars_queue = list(scalars_queue or [])
        self._scalar_queue = list(scalar_queue or [])
        self._get_map = dict(get_map or {})
        self.committed = 0
        self.rolled = 0

    async def scalars(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._scalars_queue.pop(0) if self._scalars_queue else [])

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar_queue.pop(0) if self._scalar_queue else None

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


def _record_audits(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake_log(_session: Any, **kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(repair.audit_repository, "create_operation_log", fake_log)
    return calls


def _mk_item(
    item_id: int = 273,
    *,
    user_id: int = 3,
    form_id: int | None = 7,
    form_instance_id: int | None = None,
    archive_id: int | None = 271,
    year: int = 2026,
    term: int = 0,
    status: str = "draft",
    college_id: int = 1,
    department_id: int = 3,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=item_id,
        user_id=user_id,
        form_id=form_id,
        form_instance_id=form_instance_id,
        archive_id=archive_id,
        year=year,
        term=term,
        status=status,
        college_id=college_id,
        department_id=department_id,
    )


def _mk_user(user_id: int = 3) -> SimpleNamespace:
    return SimpleNamespace(id=user_id, username=f"u{user_id}", real_name=f"用户{user_id}")


# =========================================================================== #
# 纯函数
# =========================================================================== #
@pytest.mark.parametrize(
    ("item", "action"),
    [
        (_mk_item(273), repair.ACTION_REPAIR),
        (_mk_item(273, form_instance_id=999), repair.ACTION_OK),
        (_mk_item(273, form_id=None), repair.ACTION_NO_FORM),
        (_mk_item(273, status="cancelled"), repair.ACTION_SKIP_CANCELLED),
    ],
)
def test_classify_matrix(item: SimpleNamespace, action: str) -> None:
    got, reason = repair.classify(item)
    assert got == action
    assert reason


def test_classify_finalized_still_repairable() -> None:
    """已提交（finalized）材料**也要**补实例 —— 用户仍能继续填报（Phase 68 口径）。"""
    assert repair.classify(_mk_item(273, status="finalized"))[0] == repair.ACTION_REPAIR
    assert repair.classify(_mk_item(273, status="archived"))[0] == repair.ACTION_REPAIR


def test_is_target_equivalent_to_repair() -> None:
    rows = [
        _mk_item(273),
        _mk_item(274, form_instance_id=1),
        _mk_item(275, form_id=None),
        _mk_item(276, status="cancelled"),
    ]
    assert [r.id for r in rows if repair.is_target(r)] == [273]


def test_owner_principal_borrows_item_owner() -> None:
    """执行主体 = 材料归属人（`created_by` / `_load_mine` 都靠它），并置超管绕过数据范围。"""
    principal = repair.owner_principal(_mk_user(3), _mk_item(273))
    assert isinstance(principal, Principal)
    assert principal.user_id == 3
    assert principal.is_super is True
    assert principal.college_id == 1
    assert principal.department_id == 3
    assert principal.permissions == frozenset()


# =========================================================================== #
# 盘点
# =========================================================================== #
@pytest.mark.asyncio
async def test_build_plans_classifies_rows() -> None:
    session = _ScriptSession(scalars_queue=[[_mk_item(273), _mk_item(276, status="cancelled")]])
    plans = await repair.build_plans(session)
    assert [(p.item_id, p.action) for p in plans] == [
        (273, repair.ACTION_REPAIR),
        (276, repair.ACTION_SKIP_CANCELLED),
    ]


def test_manifest_counts_and_rows(tmp_path: Path) -> None:
    plans = [
        repair.Plan(273, 3, 7, None, 271, 2026, 0, "draft", repair.ACTION_REPAIR, "x"),
        repair.Plan(276, 3, 7, None, 271, 2026, 0, "cancelled", repair.ACTION_SKIP_CANCELLED, "y"),
    ]
    target = tmp_path / "m.json"
    path = repair.write_manifest(plans, target)
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    assert payload["count"] == 2
    assert payload["repair"] == 1
    assert payload["skip_cancelled"] == 1
    assert [r["item_id"] for r in payload["rows"]] == [273, 276]


# =========================================================================== #
# dry-run
# =========================================================================== #
@pytest.mark.asyncio
async def test_dry_run_never_writes(tmp_path: Path) -> None:
    session = _ScriptSession(scalars_queue=[[_mk_item(273)]], scalar_queue=[10, 1])
    item = _mk_item(273)
    session._get_map[(MaintenanceItem, 273)] = item
    manifest = tmp_path / "dry.json"

    code = await repair.run(factory=_Factory(session), manifest=str(manifest))

    assert code == 0
    assert session.committed == 0
    assert session.rolled == 1
    assert item.form_instance_id is None  # 目标集零改动
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["repair"] == 1


@pytest.mark.asyncio
async def test_dry_run_empty_target(tmp_path: Path) -> None:
    session = _ScriptSession(scalars_queue=[[]], scalar_queue=[0, 0])
    code = await repair.run(factory=_Factory(session), manifest=str(tmp_path / "e.json"))
    assert code == 0
    assert session.committed == 0


# =========================================================================== #
# 单条 apply
# =========================================================================== #
@pytest.mark.asyncio
async def test_apply_single_repairs_and_audits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audits = _record_audits(monkeypatch)
    item = _mk_item(273)
    session = _ScriptSession(get_map={(MaintenanceItem, 273): item, (User, 3): _mk_user(3)})
    seen: dict[str, Any] = {}

    async def fake_ensure(_session: Any, *, principal: Any, item_id: int, meta: Any) -> dict[str, Any]:
        seen["principal"] = principal
        seen["item_id"] = item_id
        seen["meta"] = meta
        _session._get_map[(MaintenanceItem, 273)].form_instance_id = 555
        return {"archive_id": 271, "form_instance_id": 555, "created": True}

    ok, note = await repair.apply_single(_Factory(session), 273, ensure=fake_ensure)

    assert ok is True
    assert "555" in note
    assert session.committed == 1
    assert seen["item_id"] == 273
    assert seen["principal"].user_id == 3
    assert seen["principal"].is_super is True
    assert audits and audits[0]["operation_type"] == repair.REPAIR_OPERATION
    assert audits[0]["detail"]["form_instance_id_after"] == 555
    assert audits[0]["detail"]["form_instance_id_before"] is None


@pytest.mark.asyncio
async def test_apply_single_idempotent_when_instance_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audits = _record_audits(monkeypatch)
    item = _mk_item(273, form_instance_id=555)
    session = _ScriptSession(get_map={(MaintenanceItem, 273): item, (User, 3): _mk_user(3)})
    called = False

    async def fake_ensure(*_a: Any, **_k: Any) -> dict[str, Any]:
        nonlocal called
        called = True
        return {}

    ok, note = await repair.apply_single(_Factory(session), 273, ensure=fake_ensure)

    assert ok is False and "幂等" in note
    assert called is False
    assert session.committed == 0
    assert audits == []


@pytest.mark.asyncio
async def test_apply_single_refuses_cancelled(monkeypatch: pytest.MonkeyPatch) -> None:
    audits = _record_audits(monkeypatch)
    session = _ScriptSession(
        get_map={
            (MaintenanceItem, 276): _mk_item(276, status="cancelled"),
            (User, 3): _mk_user(3),
        }
    )
    ok, note = await repair.apply_single(_Factory(session), 276)
    assert ok is False and "skip_cancelled" in note
    assert session.committed == 0
    assert audits == []


@pytest.mark.asyncio
async def test_apply_single_refuses_no_form(monkeypatch: pytest.MonkeyPatch) -> None:
    _record_audits(monkeypatch)
    session = _ScriptSession(
        get_map={(MaintenanceItem, 277): _mk_item(277, form_id=None), (User, 3): _mk_user(3)}
    )
    ok, note = await repair.apply_single(_Factory(session), 277)
    assert ok is False and "no_form" in note


@pytest.mark.asyncio
async def test_apply_single_refuses_missing_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    audits = _record_audits(monkeypatch)
    session = _ScriptSession(get_map={(MaintenanceItem, 273): _mk_item(273)})
    ok, note = await repair.apply_single(_Factory(session), 273)
    assert ok is False and "不存在" in note
    assert session.committed == 0
    assert audits == []


@pytest.mark.asyncio
async def test_apply_single_missing_item(monkeypatch: pytest.MonkeyPatch) -> None:
    _record_audits(monkeypatch)
    ok, note = await repair.apply_single(_Factory(_ScriptSession()), 273)
    assert ok is False and "已不存在" in note


@pytest.mark.asyncio
async def test_ensure_wrapper_delegates_to_online_chain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """补建**复用**线上同一条链，不另写开实例逻辑（防与线上漂移）。"""
    from app.services import maintenance_chain_service

    seen: dict[str, Any] = {}

    async def fake(_session: Any, *, principal: Any, item_id: int, meta: Any) -> dict[str, Any]:
        seen["item_id"] = item_id
        return {"archive_id": 1, "form_instance_id": 2, "created": False}

    monkeypatch.setattr(maintenance_chain_service, "ensure_archive_for_item", fake)
    out = await repair._ensure_archive_for_item(
        object(), principal=repair.owner_principal(_mk_user(3), _mk_item(273)), item_id=273, meta={}
    )
    assert seen["item_id"] == 273
    assert out["form_instance_id"] == 2


# =========================================================================== #
# run(--apply-item)
# =========================================================================== #
@pytest.mark.asyncio
async def test_run_apply_item_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audits = _record_audits(monkeypatch)
    item = _mk_item(273)
    session = _ScriptSession(
        scalars_queue=[[item]],
        scalar_queue=[10, 1],
        get_map={(MaintenanceItem, 273): item, (User, 3): _mk_user(3)},
    )

    async def fake_ensure(_s: Any, **_k: Any) -> dict[str, Any]:
        return {"archive_id": 271, "form_instance_id": 555, "created": True}

    code = await repair.run(
        apply_item=273,
        factory=_Factory(session),
        manifest=str(tmp_path / "a.json"),
        ensure=fake_ensure,
    )

    assert code == 0
    assert session.rolled == 1  # 盘点阶段只回滚
    assert session.committed == 1  # apply 阶段才落库
    assert audits and audits[0]["target_id"] == 273


@pytest.mark.asyncio
async def test_run_apply_item_not_in_plans(tmp_path: Path) -> None:
    session = _ScriptSession(scalars_queue=[[]], scalar_queue=[0, 0])
    code = await repair.run(
        apply_item=273, factory=_Factory(session), manifest=str(tmp_path / "b.json")
    )
    assert code == 1
    assert session.committed == 0


# =========================================================================== #
# 纪律
# =========================================================================== #
def test_script_has_no_bulk_write() -> None:
    """写入口径纪律：只有 `--apply-item`，**没有**全表 UPDATE / `--apply-all`。"""
    src = (SCRIPTS_DIR / "repair_missing_form_instances.py").read_text(encoding="utf-8")
    assert "--apply-item" in src
    assert "--apply-all" not in src
    assert "--cleanup" not in src
    assert "update(MaintenanceItem)" not in src
    assert "delete(" not in src
    assert "maintenance_chain_service.ensure_archive_for_item" in src
