"""Phase 204 §A 存量修复脚本的回归测试。

`scripts/repair_inconsistent_soft_deleted_archives.py`：把「已软删除却仍停在
`submitted`、且留着 `prev_status`」的档案状态修回删除前状态。

覆盖（对齐方案 §2.4 写入口径）：

- 判据四条件缺一不可（未删除 / 状态不是 submitted / 仍在审核 / 无 prev_status → 全跳过）；
- dry-run **不写库**（不 commit、不改 status）；
- `--write` 缺 `--backup` → 拒绝执行（退出码 2）；
- 落库只改 `status`：`deleted_at` 保持非空、`prev_status` 不清空（恢复要用）；
- 幂等：状态已不是 submitted / 已不是删除态 → 跳过；
- 清单导出内容正确。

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


repair = _load("p204_repair_soft_deleted_status", "repair_inconsistent_soft_deleted_archives.py")


# --------------------------------------------------------------------------- 桩


class _Scalars:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def all(self) -> list[Any]:
        return list(self._rows)


class _Result:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = list(rows)

    def scalars(self) -> _Scalars:
        return _Scalars(self._rows)

    def all(self) -> list[Any]:
        return list(self._rows)


class _Session:
    def __init__(
        self,
        *,
        rows: list[Any] | None = None,
        scalar: int = 0,
        get_map: dict[Any, Any] | None = None,
    ) -> None:
        self._rows = list(rows or [])
        self._scalar = scalar
        self._get_map = dict(get_map or {})
        self.committed = 0
        self.rolled = 0

    async def execute(self, stmt: Any) -> _Result:  # noqa: ARG002
        return _Result(self._rows)

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return self._scalar

    async def get(self, model: Any, pk: Any) -> Any:  # noqa: ARG002
        return self._get_map.get(pk)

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


def _archive(
    *,
    archive_id: int = 284,
    status: str = "submitted",
    prev_status: str | None = "archived",
    review_kind: str | None = None,
    deleted_at: Any = "2026-10-23 11:46:57",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=archive_id,
        archive_no=f"M-C-JX-202500-{archive_id}",
        name="已删除档案",
        status=status,
        prev_status=prev_status,
        review_kind=review_kind,
        deleted_at=deleted_at,
    )


@pytest.fixture()
def audits(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    async def fake_create_operation_log(session: Any, **kwargs: Any) -> None:  # noqa: ARG001
        seen.append(kwargs)

    monkeypatch.setattr(repair.audit_repository, "create_operation_log", fake_create_operation_log)
    return seen


# --------------------------------------------------------------------------- 判据


def test_decide_repairs_only_when_all_four_conditions_hold() -> None:
    action, reason = repair.decide(
        status="submitted", prev_status="archived", review_kind=None, deleted_at="2026-10-23"
    )
    assert action == "repair"
    assert "archived" in reason


@pytest.mark.parametrize(
    "kwargs,needle",
    [
        ({"deleted_at": None}, "未删除"),
        ({"status": "archived"}, "不是 submitted"),
        ({"review_kind": "ARCHIVE_DELETE"}, "仍在审核"),
        ({"prev_status": None}, "prev_status 为空"),
    ],
    ids=["not-deleted", "not-submitted", "still-in-review", "no-prev-status"],
)
def test_decide_skips_when_any_condition_missing(kwargs: dict[str, Any], needle: str) -> None:
    base: dict[str, Any] = {
        "status": "submitted",
        "prev_status": "archived",
        "review_kind": None,
        "deleted_at": "2026-10-23",
    }
    base.update(kwargs)
    action, reason = repair.decide(**base)
    assert action == "skip"
    assert needle in reason


# --------------------------------------------------------------------------- 盘点


def test_build_plans_maps_rows_to_plans() -> None:
    session = _Session(rows=[_archive()])
    import asyncio

    plans = asyncio.run(repair.build_plans(session))
    assert len(plans) == 1
    plan = plans[0]
    assert plan.archive_id == 284
    assert plan.action == "repair"
    assert plan.new_status == "archived"


def test_build_plans_keeps_unrepairable_rows_as_skip() -> None:
    """盘点不能把不可修的行悄悄丢掉 —— 要能在清单里看见「为什么没修」。"""
    session = _Session(rows=[_archive(review_kind="ARCHIVE_DELETE")])
    import asyncio

    plans = asyncio.run(repair.build_plans(session))
    assert [p.action for p in plans] == ["skip"]


# --------------------------------------------------------------------------- 写入


def test_dry_run_does_not_write(audits: list[dict[str, Any]], tmp_path: Path) -> None:
    session = _Session(rows=[_archive()], scalar=1)
    manifest = tmp_path / "manifest.json"
    import asyncio

    code = asyncio.run(
        repair.run(apply=False, factory=_Factory(session), manifest=str(manifest))
    )
    assert code == 0
    assert session.committed == 0, "dry-run 绝不能 commit"
    assert audits == [], "dry-run 不写审计"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["count"] == 1
    assert payload["repair"] == 1


def test_apply_plan_only_changes_status(
    audits: list[dict[str, Any]],
) -> None:
    archive = _archive()
    session = _Session(get_map={284: archive})
    plan = repair.Plan(
        archive_id=284,
        archive_no="M-C-JX-202500-284",
        status="submitted",
        prev_status="archived",
        new_status="archived",
        action="repair",
        reason="submitted → archived",
    )
    import asyncio

    ok, note = asyncio.run(repair.apply_plan(_Factory(session), plan, backup="/root/x.dump"))

    assert ok is True
    assert "archived" in note
    assert archive.status == "archived"
    assert archive.deleted_at is not None, "deleted_at 必须保持非空（档案仍是删除态）"
    assert archive.prev_status == "archived", "prev_status 必须保留（恢复要用）"
    assert session.committed == 1
    detail = audits[-1]["detail"]
    assert detail["previous_status"] == "submitted"
    assert detail["new_status"] == "archived"
    assert detail["deleted_at_kept"] is True
    assert detail["prev_status_kept"] is True
    assert detail["backup"] == "/root/x.dump"


@pytest.mark.parametrize(
    "kwargs,needle",
    [
        ({"status": "archived"}, "幂等跳过"),
        ({"deleted_at": None}, "不是删除态"),
        ({"review_kind": "ARCHIVE_DELETE"}, "又在审核中"),
        ({"prev_status": None}, "prev_status 已被清空"),
    ],
    ids=["already-fixed", "restored", "back-in-review", "no-prev"],
)
def test_apply_plan_is_idempotent_and_rechecks(
    kwargs: dict[str, Any], needle: str, audits: list[dict[str, Any]]
) -> None:
    archive = _archive()
    for key, value in kwargs.items():
        setattr(archive, key, value)
    session = _Session(get_map={284: archive})
    plan = repair.Plan(
        archive_id=284,
        archive_no="M-C-JX-202500-284",
        status="submitted",
        prev_status="archived",
        new_status="archived",
        action="repair",
        reason="submitted → archived",
    )
    import asyncio

    ok, note = asyncio.run(repair.apply_plan(_Factory(session), plan, backup="/root/x.dump"))

    assert ok is False
    assert needle in note
    assert session.committed == 0
    assert audits == []


def test_apply_plan_refuses_skip_rows(audits: list[dict[str, Any]]) -> None:
    session = _Session()
    plan = repair.Plan(
        archive_id=1,
        archive_no="x",
        status="submitted",
        prev_status=None,
        new_status="submitted",
        action="skip",
        reason="prev_status 为空",
    )
    import asyncio

    ok, note = asyncio.run(repair.apply_plan(_Factory(session), plan, backup="/root/x.dump"))
    assert ok is False
    assert "不允许自动写入" in note


# --------------------------------------------------------------------------- CLI


def test_write_requires_backup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["repair", "--write"])
    assert repair.main() == 2


def test_run_returns_one_when_a_row_fails(
    monkeypatch: pytest.MonkeyPatch, audits: list[dict[str, Any]], tmp_path: Path
) -> None:
    """单行失败不影响其它行，但整体退出码必须是 1（便于流水线拦住）。"""
    session = _Session(rows=[_archive(archive_id=284), _archive(archive_id=285)], scalar=1)
    import asyncio

    async def boom(factory: Any, plan: Any, *, backup: str) -> tuple[bool, str]:  # noqa: ARG001
        if plan.archive_id == 285:
            raise RuntimeError("模拟写库失败")
        return True, "ok"

    monkeypatch.setattr(repair, "apply_plan", boom)
    code = asyncio.run(
        repair.run(
            apply=True,
            backup="/root/x.dump",
            factory=_Factory(session),
            manifest=str(tmp_path / "m.json"),
        )
    )
    assert code == 1


def test_parse_ids_accepts_repeated_and_comma_separated() -> None:
    assert repair._parse_ids(None) is None
    assert repair._parse_ids(["284,285"]) == [284, 285]
    assert repair._parse_ids(["284", "285"]) == [284, 285]
