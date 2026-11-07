"""Phase 98 §12：两个数据修复脚本的回归测试。

- `scripts/repair_orphan_assignment_items.py`（§12.1：active 配置无 item 的盘点 / 单条接棒）
- `scripts/repair_post_archive_draft_items.py`（§12.2：已归档档案下 draft 材料的分类处置）

覆盖（对齐 §12 写入口径）：
- dry-run **不写库**（不 commit / 不改状态）；
- 单条 apply（transfer）成功 + 审计可查；
- 幂等（重复 apply 跳过）；
- 无候选 / 多候选**不出自动动作**（只出人工清单 / 建议）；
- 单行失败**不回滚整批**（其余行继续）；
- 清单导出内容正确。

`scripts/` 不进 pytest 收集，故按**文件路径**用 importlib 加载。
"""

from __future__ import annotations

import datetime as dt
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


orphan = _load("p98_repair_orphan", "repair_orphan_assignment_items.py")
post_archive = _load("p98_repair_post_archive", "repair_post_archive_draft_items.py")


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
    """脚本用最小 session 桩。

    - `scalars(stmt) -> _Rows`（`build_plans` 的配置查询）；
    - `execute(stmt) -> _Rows`（材料查询 / 计数查询，`.all()` 与 `.scalars().all()` 都支持）；
    - `scalar(stmt)` 走队列；
    - `get(entity, pk)` 走 map；
    - `commit` / `rollback` 计数。
    """

    def __init__(
        self,
        *,
        scalars_queue: list[list[Any]] | None = None,
        execute_queue: list[list[Any]] | None = None,
        scalar_queue: list[Any] | None = None,
        get_map: dict[Any, Any] | None = None,
    ) -> None:
        self._scalars_queue = list(scalars_queue or [])
        self._execute_queue = list(execute_queue or [])
        self._scalar_queue = list(scalar_queue or [])
        self._get_map = dict(get_map or {})
        self.committed = 0
        self.rolled = 0

    async def scalars(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._scalars_queue.pop(0) if self._scalars_queue else [])

    async def execute(self, stmt: Any) -> _Rows:  # noqa: ARG002
        return _Rows(self._execute_queue.pop(0) if self._execute_queue else [])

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


def _record_audits(monkeypatch: pytest.MonkeyPatch, module: ModuleType) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    async def fake_log(_session: Any, **kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(module.audit_repository, "create_operation_log", fake_log)
    return calls


# =========================================================================== #
# §12.1 纯函数
# =========================================================================== #
def _mk_item(
    item_id: int,
    *,
    user_id: int = 19,
    form_id: int | None = 7,
    year: int = 2026,
    term: int = 0,
    deadline: dt.date | None = None,
    archive_id: int = 220,
    assignment_id: int | None = None,
    status: str = "draft",
) -> SimpleNamespace:
    return SimpleNamespace(
        id=item_id,
        user_id=user_id,
        form_id=form_id,
        year=year,
        term=term,
        deadline=deadline,
        archive_id=archive_id,
        assignment_id=assignment_id,
        status=status,
    )


def _mk_assignment(
    assignment_id: int = 177,
    *,
    user_id: int = 19,
    form_id: int | None = 7,
    year: int = 2026,
    term: int = 2,
    deadline: dt.date | None = dt.date(2026, 12, 31),
    status: str = "active",
    effective_to: dt.date | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=assignment_id,
        user_id=user_id,
        form_id=form_id,
        year=year,
        term=term,
        deadline=deadline,
        status=status,
        effective_to=effective_to,
    )


def test_candidates_for_filters() -> None:
    """候选须同 user / 同 form / 同 year / 未挂接 / 未作废。"""
    assignment = _mk_assignment(177)
    items = [
        _mk_item(262),  # 命中
        _mk_item(263, assignment_id=177),  # 已挂接
        _mk_item(264, user_id=99),  # 别人
        _mk_item(265, form_id=8),  # 别的表
        _mk_item(266, year=2025),  # 别的学年
        _mk_item(267, status="cancelled"),  # 已作废
    ]
    assert orphan.candidates_for(assignment, items) == [262]


def test_candidates_for_null_form_equals_null() -> None:
    """两侧 `form_id` 同为 NULL 也算相等。"""
    assignment = _mk_assignment(177, form_id=None)
    items = [_mk_item(262, form_id=None), _mk_item(263, form_id=7)]
    assert orphan.candidates_for(assignment, items) == [262]


@pytest.mark.parametrize(
    ("candidates", "has_item", "action"),
    [
        ([], False, orphan.ACTION_CREATE_ITEM),
        ([262], False, orphan.ACTION_TRANSFER),
        ([262, 263], False, orphan.ACTION_MANUAL),
        ([262], True, orphan.ACTION_OK),
    ],
)
def test_decide_matrix(candidates: list[int], has_item: bool, action: str) -> None:
    got, _reason = orphan.decide(
        assignment=_mk_assignment(), candidates=candidates, has_item=has_item
    )
    assert got == action


def test_decide_no_candidate_never_auto_action() -> None:
    """无候选 → 只出建议（`create_item`），**不**生成自动写入动作。"""
    action, reason = orphan.decide(assignment=_mk_assignment(), candidates=[], has_item=False)
    assert action == orphan.ACTION_CREATE_ITEM
    assert "建议" in reason


def test_suggest_cancel_requires_expired_effective_to() -> None:
    """只有配置已过有效期才建议取消。"""
    today = dt.date.today()
    assert orphan.suggest_cancel(_mk_assignment(effective_to=today - dt.timedelta(days=1))) is True
    assert orphan.suggest_cancel(_mk_assignment(effective_to=today + dt.timedelta(days=1))) is False
    assert orphan.suggest_cancel(_mk_assignment(effective_to=None)) is False


# =========================================================================== #
# §12.1 dry-run / apply
# =========================================================================== #
def _orphan_plan_session() -> _ScriptSession:
    assignment = _mk_assignment(177)
    candidate = _mk_item(262)
    return _ScriptSession(
        scalars_queue=[[assignment]],  # build_plans 的配置查询
        execute_queue=[[candidate]],  # _load_unlinked_items
        scalar_queue=[14, 5],  # collect_stats 的对照计数
    )


@pytest.mark.asyncio
async def test_orphan_dry_run_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """dry-run：不 commit、不改状态，只导出清单。"""
    audits = _record_audits(monkeypatch, orphan)
    session = _orphan_plan_session()
    manifest = tmp_path / "orphan.json"

    code = await orphan.run(factory=_Factory(session), manifest=str(manifest))

    assert code == 0
    assert session.committed == 0
    assert session.rolled == 1
    assert audits == []
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["count"] == 1
    assert payload["transfer"] == 1
    assert payload["rows"][0]["assignment_id"] == 177
    assert payload["rows"][0]["candidates"] == [262]


@pytest.mark.asyncio
async def test_orphan_apply_item_transfers_and_audits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`--apply-item`：转移 assignment_id + 同步 year / term / deadline + 审计。"""
    audits = _record_audits(monkeypatch, orphan)
    assignment = _mk_assignment(177, year=2026, term=2, deadline=dt.date(2026, 12, 31))
    candidate = _mk_item(262, year=2026, term=0, deadline=None, assignment_id=None)
    session = _ScriptSession(
        scalars_queue=[[assignment]],
        execute_queue=[[candidate]],
        scalar_queue=[14, 5],  # collect_stats → 之后 apply_single 的 scalar 返回 None
        get_map={orphan.MaintenanceAssignment: assignment, orphan.MaintenanceItem: candidate},
    )
    manifest = tmp_path / "orphan.json"

    code = await orphan.run(
        apply_item=177, factory=_Factory(session), manifest=str(manifest)
    )

    assert code == 0
    assert candidate.assignment_id == 177
    assert candidate.year == 2026
    assert candidate.term == 2
    assert candidate.deadline == dt.date(2026, 12, 31)
    assert session.committed == 1
    assert len(audits) == 1
    assert audits[0]["operation_type"] == orphan.REPAIR_OPERATION
    assert audits[0]["detail"]["action"] == "assignment_successor_transfer"
    assert audits[0]["detail"]["to_item_id"] == 262


@pytest.mark.asyncio
async def test_orphan_apply_item_idempotent_when_item_exists(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重复 apply：配置名下已有 item → 幂等跳过（不写库）。"""
    audits = _record_audits(monkeypatch, orphan)
    assignment = _mk_assignment(177)
    candidate = _mk_item(262)
    existing = _mk_item(999, assignment_id=177)
    session = _ScriptSession(get_map={
        orphan.MaintenanceAssignment: assignment,
        orphan.MaintenanceItem: candidate,
    })
    session._scalar_queue = [existing]  # apply_single 的「已有 item」查询命中

    plan = orphan.Plan(
        assignment_id=177,
        user_id=19,
        form_id=7,
        year=2026,
        term=2,
        candidates=[262],
        action=orphan.ACTION_TRANSFER,
        reason="唯一接棒候选",
    )
    ok, note = await orphan.apply_single(_Factory(session), 177, plan)

    assert ok is False
    assert "幂等跳过" in note
    assert session.committed == 0
    assert audits == []


@pytest.mark.asyncio
async def test_orphan_apply_single_refuses_non_transfer_action() -> None:
    """多候选 / 无候选的动作**不允许**自动写入。"""
    session = _ScriptSession()
    for action in (orphan.ACTION_MANUAL, orphan.ACTION_CREATE_ITEM, orphan.ACTION_SUGGEST_CANCEL):
        plan = orphan.Plan(
            assignment_id=1,
            user_id=1,
            form_id=None,
            year=2026,
            term=0,
            candidates=[],
            action=action,
            reason="r",
        )
        ok, note = await orphan.apply_single(_Factory(session), 1, plan)
        assert ok is False
        assert action in note
    assert session.committed == 0


@pytest.mark.asyncio
async def test_orphan_apply_unknown_assignment_returns_1(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """盘点结果里没有该 assignment → 退出码 1，不写库。"""
    _record_audits(monkeypatch, orphan)
    session = _ScriptSession(
        scalars_queue=[[_mk_assignment(200)]],
        execute_queue=[[]],
        scalar_queue=[3, 1],
    )
    code = await orphan.run(
        apply_item=177, factory=_Factory(session), manifest=str(tmp_path / "o.json")
    )
    assert code == 1
    assert session.committed == 0


# =========================================================================== #
# §12.2 纯函数
# =========================================================================== #
@pytest.mark.parametrize(
    ("rev", "att", "action"),
    [
        (0, 0, post_archive.ACTION_RETIRE),
        (1, 0, post_archive.ACTION_MANUAL),
        (0, 1, post_archive.ACTION_MANUAL),
        (2, 3, post_archive.ACTION_MANUAL),
    ],
)
def test_classify_matrix(rev: int, att: int, action: str) -> None:
    got, _reason = post_archive.classify(rev, att)
    assert got == action


def _post_archive_session(
    *, items: list[Any], rev_rows: list[tuple[Any, Any]], att_rows: list[tuple[Any, Any]]
) -> _ScriptSession:
    return _ScriptSession(execute_queue=[items, rev_rows, att_rows])


@pytest.mark.asyncio
async def test_post_archive_build_plans_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    """revision / 附件计数按 item 聚合并落进分类。"""
    items = [_mk_item(259, status="draft"), _mk_item(260, status="draft")]
    session = _post_archive_session(
        items=items, rev_rows=[(259, 1)], att_rows=[(260, 1)]
    )
    plans = await post_archive.build_plans(session)
    by_id = {p.item_id: p for p in plans}
    assert by_id[259].revision_count == 1
    assert by_id[259].action == post_archive.ACTION_MANUAL
    assert by_id[260].attachment_count == 1
    assert by_id[260].action == post_archive.ACTION_MANUAL


@pytest.mark.asyncio
async def test_post_archive_dry_run_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """dry-run：不 commit、不改状态。"""
    audits = _record_audits(monkeypatch, post_archive)
    item = _mk_item(206, status="draft")
    session = _post_archive_session(items=[item], rev_rows=[], att_rows=[])
    manifest = tmp_path / "post.json"

    code = await post_archive.run(
        apply=False, factory=_Factory(session), manifest=str(manifest)
    )

    assert code == 0
    assert session.committed == 0
    assert session.rolled == 1
    assert audits == []
    assert item.status == "draft"
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["count"] == 1
    assert payload["retire"] == 1


@pytest.mark.asyncio
async def test_post_archive_apply_retires_and_audits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`--apply`：0/0 行置 cancelled（不写 prev_status）+ 审计。"""
    audits = _record_audits(monkeypatch, post_archive)
    item = _mk_item(206, status="draft")
    item.prev_status = "finalized"
    session = _post_archive_session(items=[item], rev_rows=[], att_rows=[])
    session._scalar_queue = [0, 0]  # apply_plan 的复查计数
    session._get_map = {post_archive.MaintenanceItem: item}

    code = await post_archive.run(
        apply=True, factory=_Factory(session), manifest=str(tmp_path / "post.json")
    )

    assert code == 0
    assert item.status == "cancelled"
    assert item.prev_status is None
    assert session.committed == 1
    assert len(audits) == 1
    assert audits[0]["operation_type"] == post_archive.RETIRE_OPERATION
    assert audits[0]["detail"]["new_status"] == "cancelled"


@pytest.mark.asyncio
async def test_post_archive_apply_skips_manual_rows(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """人工清单行（有 revision / 附件）**不写库**。"""
    audits = _record_audits(monkeypatch, post_archive)
    item = _mk_item(216, status="draft")
    session = _post_archive_session(items=[item], rev_rows=[], att_rows=[(216, 1)])

    code = await post_archive.run(
        apply=True, factory=_Factory(session), manifest=str(tmp_path / "post.json")
    )

    assert code == 0
    assert item.status == "draft"
    assert session.committed == 0
    assert audits == []


@pytest.mark.asyncio
async def test_post_archive_apply_plan_idempotent_when_not_draft() -> None:
    """幂等：状态已非 draft → 跳过。"""
    session = _ScriptSession()
    item = _mk_item(206, status="cancelled")
    session._get_map = {post_archive.MaintenanceItem: item}
    plan = post_archive.Plan(
        item_id=206,
        archive_id=220,
        user_id=19,
        form_id=7,
        status="draft",
        revision_count=0,
        attachment_count=0,
        action=post_archive.ACTION_RETIRE,
        reason="r",
    )
    ok, note = await post_archive.apply_plan(_Factory(session), plan)
    assert ok is False
    assert "幂等跳过" in note
    assert session.committed == 0


@pytest.mark.asyncio
async def test_post_archive_apply_plan_rechecks_counts() -> None:
    """复查发现 revision / 附件 → 跳过（不误删有内容的材料）。"""
    session = _ScriptSession()
    item = _mk_item(206, status="draft")
    session._get_map = {post_archive.MaintenanceItem: item}
    session._scalar_queue = [1, 0]  # 复查发现 1 条 revision
    plan = post_archive.Plan(
        item_id=206,
        archive_id=220,
        user_id=19,
        form_id=7,
        status="draft",
        revision_count=0,
        attachment_count=0,
        action=post_archive.ACTION_RETIRE,
        reason="r",
    )
    ok, note = await post_archive.apply_plan(_Factory(session), plan)
    assert ok is False
    assert "跳过" in note
    assert item.status == "draft"
    assert session.committed == 0


@pytest.mark.asyncio
async def test_post_archive_single_row_failure_does_not_rollback_batch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """单行失败**不回滚整批**：其余行继续处理，退出码 1。"""
    _record_audits(monkeypatch, post_archive)
    good = _mk_item(206, status="draft")
    bad = _mk_item(207, status="draft")
    session = _post_archive_session(items=[good, bad], rev_rows=[], att_rows=[])

    # 两次 apply_plan：good 成功、bad 抛异常
    calls: list[int] = []

    async def fake_apply(_factory: Any, plan: Any) -> tuple[bool, str]:
        calls.append(plan.item_id)
        if plan.item_id == 207:
            raise RuntimeError("模拟单行失败")
        good.status = "cancelled"
        return True, "ok"

    monkeypatch.setattr(post_archive, "apply_plan", fake_apply)

    code = await post_archive.run(
        apply=True, factory=_Factory(session), manifest=str(tmp_path / "post.json")
    )

    assert code == 1
    assert calls == [206, 207]
    assert good.status == "cancelled"
