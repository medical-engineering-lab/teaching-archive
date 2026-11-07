"""Phase 153 两个数据脚本的回归测试。

- `scripts/repair_amend_discard_status.py`（B1：已归档维护档案下材料状态漂移）
- `scripts/cleanup_orphan_maintenance_assignments.py`（B2：有配置无材料的孤儿配置）

覆盖（对齐交办单的写入口径）：

- dry-run **不写库**（不改状态、不 commit）；
- 有 `submit` 版本 → `finalized` 并写审计；无 `submit` → 只报告、不改；
- 幂等：已是 `finalized` / 行已不存在 → 跳过；
- 孤儿配置：`--apply` 必须显式 `--ids` 或 `--all-orphans` + `--backup`；
- 删除前复查：仍有材料就跳过；
- 清单导出内容正确。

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

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"


def _load(module_name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(module_name, SCRIPTS_DIR / filename)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


repair = _load("p153_repair_amend_discard", "repair_amend_discard_status.py")
cleanup = _load("p153_cleanup_orphan", "cleanup_orphan_maintenance_assignments.py")


# --------------------------------------------------------------------------- 桩
class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)

    def scalars(self) -> _Rows:
        return _Rows(self._rows)


class _Session:
    """脚本用最小 session 桩：一条查询 `execute`/`scalars` 一次、`scalar` 走队列。"""

    def __init__(
        self,
        *,
        execute_queue: list[list[Any]] | None = None,
        scalars_queue: list[list[Any]] | None = None,
        scalar_queue: list[Any] | None = None,
        get_map: dict[Any, Any] | None = None,
    ) -> None:
        self._execute_queue = list(execute_queue or [])
        self._scalars_queue = list(scalars_queue or [])
        self._scalar_queue = list(scalar_queue or [])
        self._get_map = dict(get_map or {})
        self.committed = 0
        self.rolled = 0
        self.deleted: list[Any] = []
        self.added: list[Any] = []
        self.flushed = 0

    async def execute(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._execute_queue.pop(0) if self._execute_queue else [])

    async def scalars(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._scalars_queue.pop(0) if self._scalars_queue else [])

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar_queue.pop(0) if self._scalar_queue else None

    async def get(self, entity: Any, pk: Any) -> Any:
        return self._get_map.get((entity, int(pk))) or self._get_map.get(entity)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def delete(self, obj: Any) -> None:
        self.deleted.append(obj)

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


# --------------------------------------------------------------------------- B1


def test_repair_classify_needs_submit_revision() -> None:
    action, reason = repair.decide(2)
    assert action == repair.ACTION_FINALIZE
    assert "2 条 submit" in reason

    action, reason = repair.decide(0)
    assert action == repair.ACTION_REPORT
    assert "从未提交" in reason


@pytest.mark.asyncio
async def test_repair_build_plans_counts_submit_revisions() -> None:
    item_ok = SimpleNamespace(id=843, archive_id=581, user_id=7, form_id=9,
                              status="draft")
    item_no_submit = SimpleNamespace(id=844, archive_id=581, user_id=7, form_id=9,
                                     status="pending")
    archive = SimpleNamespace(id=581, archive_no="WH-2024-001")
    session = _Session(
        execute_queue=[[(item_ok, archive), (item_no_submit, archive)], [(843, 3)]],
    )

    plans = await repair.build_plans(session)

    assert [p.action for p in plans] == [
        repair.ACTION_FINALIZE,
        repair.ACTION_REPORT,
    ]
    assert plans[0].submit_revision_count == 3
    assert plans[1].submit_revision_count == 0
    assert plans[0].archive_no == "WH-2024-001"


@pytest.mark.asyncio
async def test_repair_apply_plan_sets_finalized_and_audits() -> None:
    item = SimpleNamespace(id=843, status="draft", prev_status="archived")
    session = _Session(scalar_queue=[2], get_map={("x", 843): item})
    # 脚本按实体类查 get，这里用实体类本身做键
    from app.models.maintenance import MaintenanceItem

    session._get_map = {(MaintenanceItem, 843): item}
    plan = repair.Plan(
        item_id=843,
        archive_id=581,
        archive_no="WH-2024-001",
        user_id=7,
        form_id=9,
        status="draft",
        submit_revision_count=2,
        action=repair.ACTION_FINALIZE,
        reason="有 2 条 submit 版本",
    )

    ok, note = await repair.apply_plan(_Factory(session), plan, backup="/root/bk.dump")

    assert ok is True
    assert item.status == "finalized"
    assert item.prev_status is None
    assert session.committed == 1
    assert len(session.added) == 1
    log = session.added[0]
    assert log.operation_type == repair.REPAIR_OPERATION
    assert log.detail["previous_status"] == "draft"
    assert log.detail["new_status"] == "finalized"
    assert log.detail["backup"] == "/root/bk.dump"
    assert "finalized" in note


@pytest.mark.asyncio
async def test_repair_apply_plan_skips_without_submit_revision() -> None:
    from app.models.maintenance import MaintenanceItem

    item = SimpleNamespace(id=844, status="draft", prev_status=None)
    session = _Session(scalar_queue=[0], get_map={(MaintenanceItem, 844): item})
    plan = repair.Plan(
        item_id=844, archive_id=581, archive_no="X", user_id=7, form_id=None,
        status="draft", submit_revision_count=0, action=repair.ACTION_REPORT,
        reason="从未提交",
    )
    ok, note = await repair.apply_plan(_Factory(session), plan, backup="/root/bk.dump")
    assert ok is False
    assert "不允许自动写入" in note
    assert session.committed == 0
    assert item.status == "draft"


@pytest.mark.asyncio
async def test_repair_apply_plan_is_idempotent() -> None:
    from app.models.maintenance import MaintenanceItem

    item = SimpleNamespace(id=843, status="finalized", prev_status=None)
    session = _Session(get_map={(MaintenanceItem, 843): item})
    plan = repair.Plan(
        item_id=843, archive_id=581, archive_no="X", user_id=7, form_id=None,
        status="draft", submit_revision_count=1, action=repair.ACTION_FINALIZE,
        reason="有 1 条 submit 版本",
    )
    ok, note = await repair.apply_plan(_Factory(session), plan, backup="/root/bk.dump")
    assert ok is False
    assert "幂等跳过" in note
    assert session.committed == 0


def test_repair_manifest_rows(tmp_path: Path) -> None:
    plans = [
        repair.Plan(843, 581, "WH-1", 7, 9, "draft", 2, repair.ACTION_FINALIZE, "ok"),
        repair.Plan(844, 581, "WH-1", 7, 9, "pending", 0, repair.ACTION_REPORT, "no"),
    ]
    path = tmp_path / "m.json"
    repair.write_manifest(plans, path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["count"] == 2
    assert payload["finalize"] == 1
    assert payload["report"] == 1
    assert payload["rows"][0]["item_id"] == 843


@pytest.mark.asyncio
async def test_repair_run_dry_run_does_not_write(tmp_path: Path) -> None:
    item = SimpleNamespace(id=843, archive_id=581, user_id=7, form_id=9, status="draft")
    archive = SimpleNamespace(id=581, archive_no="WH-1")
    session = _Session(
        execute_queue=[[(item, archive)], [(843, 1)]],
        scalar_queue=[4],
    )
    # 清单写 tmp_path（不要往仓库里写再删 —— 会撞沙箱批量删除守卫）
    code = await repair.run(
        apply=False, factory=_Factory(session), manifest=str(tmp_path / "m.json")
    )
    assert code == 0
    assert item.status == "draft"
    assert session.committed == 0
    assert session.rolled >= 1
    assert (tmp_path / "m.json").exists()


def test_repair_main_requires_backup_for_apply(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["repair_amend_discard_status.py", "--apply"])
    assert repair.main() == 2


# --------------------------------------------------------------------------- B2


def test_cleanup_parse_ids() -> None:
    assert cleanup.parse_ids(" 3, 1 ,3, 2 ") == [3, 1, 2]
    assert cleanup.parse_ids("5，6") == [5, 6]


@pytest.mark.asyncio
async def test_cleanup_build_orphans_maps_fields() -> None:
    row = SimpleNamespace(
        id=811, user_id=21, form_id=5, year=2025, term=1,
        status="active", created_at="2025-09-01 10:00:00", source_type="DEPARTMENT_CONFIG",
    )
    session = _Session(execute_queue=[[row]])
    orphans = await cleanup.build_orphans(session)
    assert len(orphans) == 1
    assert orphans[0].assignment_id == 811
    assert orphans[0].form_id == 5
    assert orphans[0].created_at == "2025-09-01 10:00:00"
    assert orphans[0].status == "active"


@pytest.mark.asyncio
async def test_cleanup_apply_one_deletes_and_audits() -> None:
    from app.models.maintenance import MaintenanceAssignment

    assignment = SimpleNamespace(id=811, user_id=21)
    session = _Session(scalar_queue=[0], get_map={(MaintenanceAssignment, 811): assignment})
    orphan = cleanup.Orphan(
        assignment_id=811, user_id=21, form_id=5, year=2025, term=1,
        status="active", created_at=None, source_type="DEPARTMENT_CONFIG",
    )
    ok, note = await cleanup.apply_one(_Factory(session), orphan, backup="/root/bk.dump")
    assert ok is True
    assert session.deleted == [assignment]
    assert session.committed == 1
    log = session.added[0]
    assert log.operation_type == cleanup.CLEANUP_OPERATION
    assert log.target_id == 811
    assert log.detail["backup"] == "/root/bk.dump"
    assert "未动" in note


@pytest.mark.asyncio
async def test_cleanup_apply_one_skips_when_item_reappears() -> None:
    from app.models.maintenance import MaintenanceAssignment

    assignment = SimpleNamespace(id=811, user_id=21)
    session = _Session(scalar_queue=[2], get_map={(MaintenanceAssignment, 811): assignment})
    orphan = cleanup.Orphan(
        assignment_id=811, user_id=21, form_id=5, year=2025, term=1,
        status="active", created_at=None, source_type=None,
    )
    ok, note = await cleanup.apply_one(_Factory(session), orphan, backup="/root/bk.dump")
    assert ok is False
    assert "不再是孤儿" in note
    assert session.deleted == []
    assert session.committed == 0


@pytest.mark.asyncio
async def test_cleanup_run_dry_run_does_not_delete(tmp_path: Path) -> None:
    row = SimpleNamespace(
        id=811, user_id=21, form_id=5, year=2025, term=1,
        status="active", created_at=None, source_type=None,
    )
    session = _Session(execute_queue=[[row]])
    code = await cleanup.run(
        apply=False, all_orphans=True, backup=None,
        factory=_Factory(session), manifest=str(tmp_path / "m.json"),
    )
    assert code == 0
    assert session.deleted == []
    assert session.committed == 0
    assert (tmp_path / "m.json").exists()


def test_cleanup_main_requires_explicit_scope_and_backup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = ["cleanup_orphan_maintenance_assignments.py", "--apply"]
    monkeypatch.setattr(sys, "argv", base + ["--all-orphans"])
    assert cleanup.main() == 2  # 缺 --backup

    monkeypatch.setattr(sys, "argv", base + ["--backup", "/root/bk.dump"])
    assert cleanup.main() == 2  # 缺 --ids / --all-orphans

    monkeypatch.setattr(
        sys, "argv", base + ["--all-orphans", "--ids", "1", "--backup", "/root/bk.dump"]
    )
    assert cleanup.main() == 2  # 两者同时给
