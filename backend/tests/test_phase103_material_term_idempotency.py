"""Phase 103：维护档案材料去重（`term` 退出幂等键）+ 终态档案不自动补建 + 数据修复脚本。

口径见 `docs/phase103-maintenance-material-dedup.md`。生产背景：

```
archive 277  MAINT-277 · MAINTENANCE · status=archived · review_kind=ARCHIVE_AMEND
  ├── item 259  term=1  v11  5 次提交   ← 真实材料
  └── item 291  term=0  0 revision / 0 attachment / title=null / entry_no=null  ← 空壳
```

覆盖：

1. `_find_maintenance_entry`：**只按 `(archive_id, year)`** 查找（`term` 不参与、排除 `cancelled`）；
2. `ensure_archive_entry_for_archive` 维护档案走新查找、**不调** `_find_entry`；
3. **已归档 / 已作废**档案的 `ensure` **不新建** draft 材料（只读返回）；
4. 非终态档案仍照旧自动补建（回归保护）；
5. `create_self_assignments`：旧 item 已终态（finalized/archived/completed）→ 旧记录只读，
   **另开 draft 周期档案**（`series_key` 追加 `:cycle=<item_id>`，编号允许 `.I/.II`），
   见 `docs/phase162-maintenance-new-cycle-after-submit.md`；
6. `scripts/retire_empty_series_material.py` 纯函数矩阵（空壳才退场、幂等、dry-run 不写库、
   `--apply` 只认 291、不硬删）；
7. `archive 277` 修复脚本（Phase 101 §B）矩阵：`archived → submitted`，`review_kind` 保持
   `ARCHIVE_AMEND`、`review_submitter_id` 保持 `6`。

本机没有 PostgreSQL（`conftest.py` 把 DATABASE_URL 指向不可用端口），全部用打桩验证；
pytest-asyncio 严格模式（异步用例逐个标 `@pytest.mark.asyncio`）。
"""

from __future__ import annotations

import asyncio
import datetime as dt
import importlib.util
import inspect
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.repositories import maintenance_repository as repo_mod
from app.services import archive_entry_service as aes
from app.services import maintenance_chain_service as mcs

ARCHIVE_ID = 277
REAL_ITEM_ID = 259  # term=1 的真实材料
SHELL_ITEM_ID = 291  # term=0 的空壳材料
OWNER_ID = 6

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_RETIRE_SCRIPT_PATH = _SCRIPTS / "retire_empty_series_material.py"
_REPAIR_SCRIPT_PATH = _SCRIPTS / "repair_amend_bypass_to_submitted.py"


def _load_script(name: str, path: Path) -> ModuleType:
    """按文件路径加载脚本（`scripts/` 不在包内，需手动加载）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # 先登记进 `sys.modules`：脚本带 `from __future__ import annotations`，
    # dataclasses / 注解解析要按 `cls.__module__` 回查模块。
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def retire_script() -> ModuleType:
    return _load_script("retire_empty_series_material", _RETIRE_SCRIPT_PATH)


@pytest.fixture(scope="module")
def repair_script() -> ModuleType:
    return _load_script("repair_amend_bypass", _REPAIR_SCRIPT_PATH)


# --------------------------------------------------------------------------- 工具


def _principal(
    *, user_id: int = OWNER_ID, permissions: tuple[str, ...] = ("maintenance:configure",)
) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(permissions),
        data_scope=DataScope.SELF,
    )


def _archive(**over: Any) -> Any:
    values: dict[str, Any] = {
        "id": ARCHIVE_ID,
        "name": "维护档案（仅附件）",
        "archive_no": "M-1-3-S1-202500-6",
        "archive_type": str(ArchiveType.MAINTENANCE),
        "status": str(ArchiveStatus.ARCHIVED),
        "lifecycle_status": "active",
        "college_id": 1,
        "department_id": 3,
        "responsible_user_id": OWNER_ID,
        "uploader_id": OWNER_ID,
        "review_kind": "ARCHIVE_AMEND",
        "review_submitter_id": OWNER_ID,
        "current_version_id": None,
        "deleted_at": None,
        "year": 2025,
    }
    values.update(over)
    return SimpleNamespace(**values)


def _item(**over: Any) -> Any:
    values: dict[str, Any] = {
        "id": REAL_ITEM_ID,
        "archive_id": ARCHIVE_ID,
        "user_id": OWNER_ID,
        "form_id": None,
        "form_version_id": None,
        "form_instance_id": None,
        "year": 2025,
        "term": 1,  # ← 真实材料的历史 term，正是原 bug 的触发条件
        "status": "finalized",
        "title": None,
        "entry_no": None,
    }
    values.update(over)
    return SimpleNamespace(**values)


def _install_ensure_prereqs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    archive: Any,
    found: Any | None,
    entries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把 `ensure_archive_entry_for_archive` 的下游全部打桩，返回调用记录。

    - `_find_entry`（项目档案口径）**故意抛错**：维护档案走了它就是回归 bug；
    - `ensure_archive_entry` 记录调用次数与入参。
    """
    calls: dict[str, Any] = {"ensure_entry": [], "find_entry": 0}

    async def fake_load(_session: Any, _archive_id: int) -> Any:
        return archive

    async def fake_find_maintenance(_session: Any, *, archive_id: int, year: int) -> Any:  # noqa: ARG001
        return found

    async def fake_find_entry(_session: Any, **_kwargs: Any) -> Any:
        calls["find_entry"] += 1
        raise AssertionError("维护档案不得再用 (archive_id, year, term) 查找材料")

    async def fake_ensure_entry(_session: Any, **kwargs: Any) -> Any:
        calls["ensure_entry"].append(kwargs)
        return SimpleNamespace(
            id=SHELL_ITEM_ID,
            year=int(kwargs["year"]),
            term=int(kwargs["term"]),
            form_id=None,
            form_instance_id=None,
            form_version_id=None,
        )

    async def fake_list(_session: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        return list(entries or [])

    async def fake_can_add(_session: Any, _principal: Any, _archive: Any) -> bool:
        return False

    async def fake_resolve(_session: Any, *, archive: Any, item: Any) -> None:  # noqa: ARG001
        return None

    async def fake_rev(_session: Any, **_kwargs: Any) -> None:
        return None

    async def fake_detail(_session: Any, *, principal: Any, entry_id: int) -> dict[str, Any]:  # noqa: ARG001
        return {"entry_id": entry_id, "current_revision_no": None}

    async def fake_emit(_session: Any, _archive_id: int, _action: str) -> None:
        return None

    monkeypatch.setattr(aes, "_load_archive", fake_load)
    monkeypatch.setattr(aes, "can_ensure_entry", lambda principal, archive: True)  # noqa: ARG005
    monkeypatch.setattr(aes, "_find_maintenance_entry", fake_find_maintenance)
    monkeypatch.setattr(aes, "_find_entry", fake_find_entry)
    monkeypatch.setattr(aes, "_claim_legacy_item", _no_legacy)
    monkeypatch.setattr(aes, "ensure_archive_entry", fake_ensure_entry)
    monkeypatch.setattr(aes, "list_archive_entries", fake_list)
    monkeypatch.setattr(aes, "can_add_entry", fake_can_add)
    monkeypatch.setattr(aes, "_resolve_entry_form_id", fake_resolve)
    monkeypatch.setattr(aes, "_ensure_initial_revision", fake_rev)
    monkeypatch.setattr(aes, "get_entry_detail", fake_detail)
    monkeypatch.setattr(aes, "_entry_deadline_default", _no_deadline)
    monkeypatch.setattr(aes, "_emit", fake_emit)
    return calls


async def _no_legacy(_session: Any, **_kwargs: Any) -> None:
    return None


async def _no_deadline(_session: Any, _archive: Any, **_kwargs: Any) -> Any:
    return None


class _BareSession:
    """被测路径全部打桩后，session 不应再被真的查库。"""

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        raise AssertionError("本用例不应真的查库（下游应全部打桩）")

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ARG002
        return None

    def add(self, obj: Any) -> None:
        raise AssertionError(f"不应新增任何对象（收到 {type(obj).__name__}）")

    async def flush(self) -> None:
        return None

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None


# =========================================================================== #
# §1 `_find_maintenance_entry` 口径
# =========================================================================== #
def test_find_maintenance_entry_ignores_term() -> None:
    """**核心契约**：维护档案的材料查找**不含 `term`**（否则又是一条空壳材料）。"""
    src = inspect.getsource(aes._find_maintenance_entry)
    assert "MaintenanceItem.archive_id ==" in src
    assert "MaintenanceItem.year ==" in src
    assert "MaintenanceItem.term" not in src  # ★ 不许出现 term
    assert "STATUS_CANCELLED" in src  # 已作废不占幂等位
    assert ".limit(1)" in src


def test_find_entry_keeps_term_for_projects() -> None:
    """项目档案的老查找**保持 `(archive_id, year, term)`**，不被本次改动波及。"""
    src = inspect.getsource(aes._find_entry)
    assert "MaintenanceItem.term ==" in src
    assert ".limit(1)" not in src


def test_archive_is_closed_covers_both_terminals() -> None:
    """`archive_is_closed`：归档 / 作废为真；草稿 / 缺属性为假。"""
    assert aes.archive_is_closed(_archive(status=str(ArchiveStatus.ARCHIVED))) is True
    assert aes.archive_is_closed(_archive(status=str(ArchiveStatus.VOID))) is True
    assert aes.archive_is_closed(_archive(status=str(ArchiveStatus.DRAFT))) is False
    assert aes.archive_is_closed(SimpleNamespace(id=1)) is False  # 缺 status（测试桩 / 老数据）
    assert aes.archive_is_closed(None) is False


# =========================================================================== #
# §2/§3 ensure：term 不参与 + 终态不补建
# =========================================================================== #
@pytest.mark.asyncio
async def test_ensure_reuses_term1_material_without_creating(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同 archive + year 已有 `term=1` 材料 → `term=0` 的 `ensure` **不新建**空壳。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    real = _item(term=1)
    calls = _install_ensure_prereqs(monkeypatch, archive=archive, found=real)

    result = await aes.ensure_archive_entry_for_archive(
        _BareSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )

    assert calls["ensure_entry"] == []  # ★ 没有新建任何材料
    assert calls["find_entry"] == 0  # ★ 没有走 (year, term) 老查找
    assert result["created"] is False
    assert result["entry_id"] == REAL_ITEM_ID  # 复用的就是既有那份材料


@pytest.mark.asyncio
async def test_ensure_term0_also_reuses_term1_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """显式传 `term=0` 也一样复用既有 `term=1` 材料（幂等键不含 term）。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    real = _item(term=1)
    calls = _install_ensure_prereqs(monkeypatch, archive=archive, found=real)

    result = await aes.ensure_archive_entry_for_archive(
        _BareSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        year=2025,
        term=0,
    )

    assert calls["ensure_entry"] == []
    assert result["entry_id"] == REAL_ITEM_ID


@pytest.mark.asyncio
async def test_ensure_archived_archive_does_not_create_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**已归档**档案 + 查不到材料 → 只读返回，**不自动补建** draft。"""
    archive = _archive(status=str(ArchiveStatus.ARCHIVED))
    entries = [{"entry_id": REAL_ITEM_ID, "year": 2025}]
    calls = _install_ensure_prereqs(monkeypatch, archive=archive, found=None, entries=entries)

    result = await aes.ensure_archive_entry_for_archive(
        _BareSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )

    assert calls["ensure_entry"] == []
    assert result["created"] is False
    assert result["entry_id"] is None
    assert result["entries"] == entries
    assert result["capabilities"] == {"can_add_entry": False, "can_ensure": True}


@pytest.mark.asyncio
async def test_ensure_void_archive_does_not_create_draft(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """**已作废**档案同样不自动补建。"""
    archive = _archive(status=str(ArchiveStatus.VOID))
    calls = _install_ensure_prereqs(monkeypatch, archive=archive, found=None)

    result = await aes.ensure_archive_entry_for_archive(
        _BareSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
    )

    assert calls["ensure_entry"] == []
    assert result["created"] is False
    assert result["entry_id"] is None


@pytest.mark.asyncio
async def test_ensure_draft_archive_still_creates_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    """**回归保护**：非终态（draft）档案仍然照旧自动补建，且新建材料 `term=0`。"""
    archive = _archive(status=str(ArchiveStatus.DRAFT))
    calls = _install_ensure_prereqs(monkeypatch, archive=archive, found=None)

    result = await aes.ensure_archive_entry_for_archive(
        _BareSession(),  # type: ignore[arg-type]
        principal=_principal(),
        archive_id=ARCHIVE_ID,
        term=1,  # 即便外部传了 term=1，新建材料也统一落 0
    )

    assert len(calls["ensure_entry"]) == 1
    assert calls["ensure_entry"][0]["term"] == 0
    assert calls["ensure_entry"][0]["year"] == 2025
    assert result["created"] is True
    assert result["entry_id"] == SHELL_ITEM_ID


# =========================================================================== #
# §4 手动新建：旧材料已终态 → 旧记录只读 + 另开周期档案（Phase 162）
# =========================================================================== #
CYCLE_ARCHIVE_ID = 991
NEW_ITEM_ID = 9901
NEW_ASSIGNMENT_ID = 500


class _CtxSession:
    """`create_self_assignments` 用到的最小 session。

    **刻意不提供 `scalar`**：Phase 162 的「旧材料已终态」分支一旦误落进 Phase 98 自愈
    （那里要 `session.scalar(...)`），用例会直接 `AttributeError` 挂掉 —— 这比给桩补一个
    `scalar` 更能证明分支结构是对的（补桩只会把真 bug 掩盖成"能跑过"）。
    """

    def __init__(self, form: Any) -> None:
        self._form = form
        self.added: list[Any] = []

    async def get(self, model: Any, ident: Any) -> Any:  # noqa: ARG002
        return self._form

    async def execute(self, stmt: Any) -> Any:  # noqa: ARG002
        return SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: None))

    async def flush(self) -> None:
        return None

    def add(self, obj: Any) -> None:
        self.added.append(obj)


class _ScalarSession(_CtxSession):
    """**只给自愈分支**用：补一个 `scalar()`（`_CtxSession` 故意没有）。"""

    async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
        return None


def _scope_row(
    *,
    archive_id: int | None,
    archive_status: str | None,
    item_status: str,
    assignment_status: str = "active",
    archive_no: str | None = None,
    archive_deleted: bool = False,
) -> Any:
    """`repo.list_scope_candidates()` 的一行（Phase 165B 之后判重的唯一输入）。"""
    return repo_mod.ScopeCandidate(
        item_id=800,
        item_status=item_status,
        deadline=None,
        archive_id=archive_id,
        archive_status=archive_status,
        archive_no=archive_no,
        archive_deleted=archive_deleted,
        assignment_status=assignment_status,
    )


def _install_link_prereqs(
    monkeypatch: pytest.MonkeyPatch,
    *,
    series: Any,
    cycle_series: Any | None = None,
    scope_rows: list[Any] | None = None,
) -> dict[str, Any]:
    """把 `create_self_assignments` 里 `_link_series` 之前 / 之后的依赖全部打桩。

    - `series_calls`：每次 `get_or_create_archive_series` 的入参（含 `series_suffix` /
      `allow_suffix`）—— 周期档案到底有没有被请求，靠它断言；
    - `items`：本次新建的 item；
    - `scope_rows`：scope 判重查到的候选行（Phase 165B 起，「skipped / blocked」由它决定，
      不再由 `assignment_find_self` 决定）。
    """
    seen: dict[str, Any] = {"items": [], "series_calls": []}
    form = SimpleNamespace(id=7, category_id=12, name="教学活动")

    async def fake_find_self(_s: Any, *, user_id: int, form_id: int | None) -> Any:  # noqa: ARG001
        return None  # 无既有配置 → 走「新建」路径

    async def fake_deadline(_s: Any, _y: int, _t: int) -> dt.date:
        return dt.date(2026, 12, 31)

    async def fake_series(_s: Any, **kw: Any) -> Any:
        seen["series_calls"].append(kw)
        if kw.get("series_suffix"):
            if cycle_series is None:
                raise AssertionError("本用例不该请求周期档案")
            return cycle_series
        return series

    async def fake_assignment_create(_s: Any, **_fields: Any) -> Any:
        return SimpleNamespace(id=NEW_ASSIGNMENT_ID)

    async def fake_item_create(_s: Any, **fields: Any) -> Any:
        item = SimpleNamespace(
            id=NEW_ITEM_ID,
            status=str(fields.get("status")),
            archive_id=None,
            assignment_id=fields.get("assignment_id"),
            # 建档助手按 item 自己的组织 / 年份算 series_key（真实表这些列都是 NOT NULL）
            college_id=1,
            department_id=3,
            user_id=OWNER_ID,
            year=int(fields.get("year") or 2025),
        )
        seen["items"].append(item)
        return item

    async def fake_config_audit(_s: Any, _p: Any, _op: Any, **_kw: Any) -> None:
        return None

    async def fake_scope(_s: Any, **_kw: Any) -> list[Any]:
        return list(scope_rows or [])

    monkeypatch.setattr(mcs, "_self_org", lambda principal: (1, 3))
    monkeypatch.setattr(mcs, "_deadline_default", fake_deadline)
    monkeypatch.setattr(mcs.repo, "assignment_find_self", fake_find_self)
    monkeypatch.setattr(mcs.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    monkeypatch.setattr(mcs.repo, "list_scope_candidates", fake_scope)
    monkeypatch.setattr(mcs, "_config_audit", fake_config_audit)
    monkeypatch.setattr(aes, "get_or_create_archive_series", fake_series)
    seen["form"] = form
    return seen


def _existing_assignment(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": 400,
        "status": "active",
        "year": 2025,
        "term": 0,
        "copies": 1,
        "required": True,
        "deadline": None,
        "remark": None,
        "entry_id": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _old_item(**over: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "id": 800,
        "status": "finalized",
        "college_id": 1,
        "department_id": 3,
        "user_id": OWNER_ID,
        "year": 2025,
        "archive_id": ARCHIVE_ID,
        "entry_no": "M-001-2025",
        "form_instance_id": 5,
        "submitted_at": dt.datetime(2026, 5, 1),
        "reviewed_at": dt.datetime(2026, 5, 2),
        "reject_reason": None,
        "term": 0,
        "deadline": None,
        "remark": None,
    }
    base.update(over)
    return SimpleNamespace(**base)


def _patch_existing(monkeypatch: pytest.MonkeyPatch, *, existing: Any, item: Any) -> None:
    """覆盖 `assignment_find_self` / `_assignment_item`（须在 `_install_link_prereqs` 之后调）。"""

    async def _find(*_a: Any, **_k: Any) -> Any:
        return existing

    async def _item(*_a: Any, **_k: Any) -> Any:
        return item

    monkeypatch.setattr(mcs.repo, "assignment_find_self", _find)
    monkeypatch.setattr(mcs, "_assignment_item", _item)


async def _run_create(session: Any) -> dict[str, Any]:
    return await mcs.create_self_assignments(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        payload=SimpleNamespace(year=2025, term=0, form_ids=[7], deadline=None, remark=None),
        meta={},
    )


@pytest.mark.asyncio
async def test_self_assignments_creates_new_cycle_after_item_submitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """旧材料已 finalized：新建配置 + **另开 draft 周期档案**，旧记录一个字段都不动。"""
    base = SimpleNamespace(id=ARCHIVE_ID, status="archived")
    cycle = SimpleNamespace(id=CYCLE_ARCHIVE_ID, status="draft")
    seen = _install_link_prereqs(
        monkeypatch,
        series=base,
        cycle_series=cycle,
        # 上一轮已归档、材料也做完了 → 判据放行（这正是 Phase 162 的新周期）
        scope_rows=[
            _scope_row(
                archive_id=ARCHIVE_ID, archive_status="archived", item_status="finalized"
            )
        ],
    )
    old_item = _old_item(status="finalized")
    _patch_existing(
        monkeypatch, existing=_existing_assignment(), item=old_item
    )
    session = _CtxSession(seen["form"])
    # Phase 162 的分支不许落进 Phase 98 自愈（那里要 `session.scalar`）
    assert not hasattr(session, "scalar")

    result = await _run_create(session)

    assert result["created"] == 1
    assert result["revived"] == 0
    assert result["repaired"] == 0
    assert result["skipped"] == 0
    assert result["blocked"] == 0
    # 新建的是**另一条** assignment，旧配置没被复用
    assert seen["items"][0].assignment_id == NEW_ASSIGNMENT_ID
    # 新 item 挂在新周期档案上（不是那条 archived 的旧档案）
    assert seen["items"][0].archive_id == CYCLE_ARCHIVE_ID
    assert seen["items"][0].status == "draft"
    # 第二次调用才带周期后缀，且显式允许 .I/.II
    assert len(seen["series_calls"]) == 2
    assert "series_suffix" not in seen["series_calls"][0]
    assert seen["series_calls"][1]["series_suffix"] == f"cycle={NEW_ITEM_ID}"
    assert seen["series_calls"][1]["allow_suffix"] is True
    # 旧 item 只读：状态 / 档案 / 提交 / 审核 / 编号 / 表单实例全不变
    assert old_item.status == "finalized"
    assert old_item.archive_id == ARCHIVE_ID
    assert old_item.submitted_at == dt.datetime(2026, 5, 1)
    assert old_item.reviewed_at == dt.datetime(2026, 5, 2)
    assert old_item.entry_no == "M-001-2025"
    assert old_item.form_instance_id == 5
    # 旧档案状态没被改回 draft
    assert base.status == "archived"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["finalized", "archived", "completed"])
async def test_self_assignments_terminal_item_opens_new_cycle(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """三种终态（提交后 / 归档后 / 已完成）都走「新建周期」，都不是 skipped。"""
    seen = _install_link_prereqs(
        monkeypatch,
        series=SimpleNamespace(id=ARCHIVE_ID, status="archived"),
        cycle_series=SimpleNamespace(id=CYCLE_ARCHIVE_ID, status="draft"),
        scope_rows=[
            _scope_row(archive_id=ARCHIVE_ID, archive_status="archived", item_status=status)
        ],
    )
    _patch_existing(monkeypatch, existing=_existing_assignment(), item=_old_item(status=status))

    result = await _run_create(_CtxSession(seen["form"]))

    assert result["created"] == 1
    assert result["skipped"] == 0
    assert seen["items"][0].archive_id == CYCLE_ARCHIVE_ID


@pytest.mark.asyncio
async def test_self_assignments_draft_item_is_still_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """旧材料还是 draft → 真幂等 `skipped`：不新建 assignment、不碰建档入口。"""
    seen = _install_link_prereqs(
        monkeypatch,
        series=SimpleNamespace(id=ARCHIVE_ID, status="draft"),
        scope_rows=[
            _scope_row(archive_id=ARCHIVE_ID, archive_status="draft", item_status="draft")
        ],
    )
    _patch_existing(
        monkeypatch,
        existing=_existing_assignment(),
        item=_old_item(status="draft", submitted_at=None, reviewed_at=None),
    )

    result = await _run_create(_CtxSession(seen["form"]))

    assert result == {
        "created": 0,
        "revived": 0,
        "repaired": 0,
        "skipped": 1,
        "blocked": 0,
        "blocked_details": [],
        "items": [],
    }
    assert seen["series_calls"] == []


@pytest.mark.asyncio
async def test_self_assignments_active_without_item_still_self_heals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 98 §2 回归保护：active 配置但 item 缺失 → 自愈，不新建 assignment、不开周期档案。"""
    seen = _install_link_prereqs(
        monkeypatch, series=SimpleNamespace(id=ARCHIVE_ID, status="draft")
    )
    _patch_existing(monkeypatch, existing=_existing_assignment(), item=None)

    result = await _run_create(_ScalarSession(seen["form"]))

    assert result["created"] == 0
    assert result["repaired"] == 1
    assert result["skipped"] == 0
    assert seen["items"][0].assignment_id == 400  # 回填到旧配置上
    assert seen["items"][0].archive_id == ARCHIVE_ID
    assert all("series_suffix" not in call for call in seen["series_calls"])


@pytest.mark.asyncio
async def test_self_assignments_cancelled_with_draft_archive_is_blocked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 165：撤销了**但档案还开着** = 历史坏账 → `blocked`，既不 skipped 也不新建。

    这条口径是 Phase 165 明确画的：判重看的是**档案状态**，不是 `assignment.status`。
    Phase 163 之后「撤销」等于整档物理删除，所以这种组合只可能来自存量数据。

    为什么不报 `skipped`：`skipped` 的含义是「已经在正常维护中，你别重复建」；
    这份档案的配置已经撤销了，说「正常在办」会误导用户。
    """
    seen = _install_link_prereqs(
        monkeypatch,
        series=SimpleNamespace(id=ARCHIVE_ID, status="draft"),
        scope_rows=[
            _scope_row(
                archive_id=ARCHIVE_ID,
                archive_status="draft",
                item_status="draft",
                assignment_status="cancelled",
            )
        ],
    )
    item = _old_item(status="draft", archive_id=None, submitted_at=None, reviewed_at=None)
    existing = _existing_assignment(status="cancelled")
    _patch_existing(monkeypatch, existing=existing, item=item)

    result = await _run_create(_CtxSession(seen["form"]))

    assert result["created"] == 0
    assert result["skipped"] == 0
    assert result["blocked"] == 1
    detail = result["blocked_details"][0]
    assert detail["archive_id"] == ARCHIVE_ID
    assert detail["archive_status"] == "draft"
    assert detail["reason"]
    # 既有行一个字段都没动
    assert existing.status == "cancelled"
    assert item.status == "draft"
    assert item.archive_id is None
    # 也没触发建档
    assert seen["items"] == []
    assert seen["series_calls"] == []


@pytest.mark.asyncio
async def test_self_assignments_cancelled_with_finalized_item_does_not_revive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """撤销 + 已 finalized 的旧 item：**不复活、不重置**，直接新建周期。"""
    seen = _install_link_prereqs(
        monkeypatch,
        series=SimpleNamespace(id=ARCHIVE_ID, status="archived"),
        cycle_series=SimpleNamespace(id=CYCLE_ARCHIVE_ID, status="draft"),
        # 上一轮真的结束了（档案 archived、材料 finalized）→ 放行，开新周期
        scope_rows=[
            _scope_row(
                archive_id=ARCHIVE_ID,
                archive_status="archived",
                item_status="finalized",
                assignment_status="cancelled",
            )
        ],
    )
    old_item = _old_item(status="finalized")
    _patch_existing(monkeypatch, existing=_existing_assignment(status="cancelled"), item=old_item)

    result = await _run_create(_CtxSession(seen["form"]))

    assert result["created"] == 1
    assert result["revived"] == 0
    assert old_item.status == "finalized"
    assert old_item.archive_id == ARCHIVE_ID
    assert old_item.submitted_at == dt.datetime(2026, 5, 1)
    assert seen["items"][0].archive_id == CYCLE_ARCHIVE_ID


@pytest.mark.asyncio
async def test_self_assignments_without_existing_still_opens_cycle_for_closed_base(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """历史遗留：assignment 已删、旧档案还在（archived）→ 也要开周期档案，不能挂旧档。"""
    seen = _install_link_prereqs(
        monkeypatch,
        series=SimpleNamespace(id=ARCHIVE_ID, status="archived"),
        cycle_series=SimpleNamespace(id=CYCLE_ARCHIVE_ID, status="draft"),
        scope_rows=[
            _scope_row(archive_id=ARCHIVE_ID, archive_status="archived", item_status="finalized")
        ],
    )

    result = await _run_create(_CtxSession(seen["form"]))

    assert result["created"] == 1
    assert seen["items"][0].archive_id == CYCLE_ARCHIVE_ID
    assert seen["series_calls"][1]["series_suffix"] == f"cycle={NEW_ITEM_ID}"
    assert seen["series_calls"][1]["allow_suffix"] is True


@pytest.mark.asyncio
async def test_self_assignments_accepts_open_series(monkeypatch: pytest.MonkeyPatch) -> None:
    """**回归保护**：非终态（draft）series 照旧复用，不额外开周期档案。"""
    seen = _install_link_prereqs(
        monkeypatch, series=SimpleNamespace(id=ARCHIVE_ID, status="draft")
    )

    result = await _run_create(_CtxSession(seen["form"]))

    assert result["created"] == 1
    assert seen["items"][0].archive_id == ARCHIVE_ID
    assert len(seen["series_calls"]) == 1
    assert "series_suffix" not in seen["series_calls"][0]


# =========================================================================== #
# §5 `retire_empty_series_material.py` 纯函数矩阵
# =========================================================================== #
def _shell(**over: Any) -> SimpleNamespace:
    values: dict[str, Any] = {
        "id": SHELL_ITEM_ID,
        "archive_id": ARCHIVE_ID,
        "user_id": OWNER_ID,
        "year": 2025,
        "term": 0,
        "status": "draft",
        "title": None,
        "entry_no": None,
    }
    values.update(over)
    return SimpleNamespace(**values)


def test_retire_constants(retire_script: ModuleType) -> None:
    """脚本常量钉死（目标 / 期望归属 / 动作码）。"""
    assert retire_script.TARGET_ITEM_ID == 291
    assert retire_script.EXPECT_ARCHIVE_ID == 277
    assert retire_script.SIBLING_ITEM_ID == 259
    assert retire_script.RETIRED_STATUS == "cancelled"
    assert retire_script.RETIRE_OPERATION == "retire_empty_series_material"


def test_retire_is_empty_shell(retire_script: ModuleType) -> None:
    """空壳判定：无标题 / 无编号 / 0 版本 / 0 附件。"""
    assert retire_script.is_empty_shell(_shell(), revision_count=0, attachment_count=0) is True
    assert retire_script.is_empty_shell(_shell(), revision_count=1, attachment_count=0) is False
    assert retire_script.is_empty_shell(_shell(), revision_count=0, attachment_count=1) is False
    assert (
        retire_script.is_empty_shell(_shell(title="发展史"), revision_count=0, attachment_count=0)
        is False
    )
    assert (
        retire_script.is_empty_shell(
            _shell(entry_no="12314-20261006-1844"), revision_count=0, attachment_count=0
        )
        is False
    )


def test_retire_pending_on_clean_shell(retire_script: ModuleType) -> None:
    """干净空壳 → pending（可退场）。"""
    action, notes = retire_script.evaluate(_shell(), revision_count=0, attachment_count=0)
    assert action == retire_script.ACTION_PENDING
    assert any("cancelled" in note for note in notes)


def test_retire_idempotent_on_cancelled(retire_script: ModuleType) -> None:
    """已作废 → already（幂等，不重复执行）。"""
    action, _ = retire_script.evaluate(
        _shell(status="cancelled"), revision_count=0, attachment_count=0
    )
    assert action == retire_script.ACTION_ALREADY


@pytest.mark.parametrize(
    ("over", "revision_count", "attachment_count"),
    [
        ({"id": 292}, 0, 0),  # 非目标 id
        ({"archive_id": 278}, 0, 0),  # 归属档案不符
        ({}, 1, 0),  # 有版本 → 非空壳
        ({}, 0, 1),  # 有附件 → 非空壳
        ({"title": "发展史"}, 0, 0),  # 有标题
        ({"entry_no": "12314-20261006-1844"}, 0, 0),  # 有编号
    ],
)
def test_retire_refuses_non_shell(
    retire_script: ModuleType, over: dict[str, Any], revision_count: int, attachment_count: int
) -> None:
    """任一校验不过 → refuse（不写库）。"""
    action, _ = retire_script.evaluate(
        _shell(**over), revision_count=revision_count, attachment_count=attachment_count
    )
    assert action == retire_script.ACTION_REFUSE


def test_retire_never_hard_deletes(retire_script: ModuleType) -> None:
    """边界：**绝不硬删**（源码里不出现 delete）。"""
    src = _RETIRE_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "session.delete(" not in src
    assert ".delete(" not in src


def test_retire_touches_only_status(retire_script: ModuleType) -> None:
    """边界：只改 `status`，不碰 `archive_id` / `revision` / `attachment`。"""
    src = _RETIRE_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "item.status = RETIRED_STATUS" in src
    for forbidden in ("item.archive_id =", "item.title =", "item.entry_no =", "item.term ="):
        assert forbidden not in src


def test_retire_apply_only_for_target_id(retire_script: ModuleType) -> None:
    """`--apply` 只认 `--item-id 291`；其它 id 退出码 2。"""
    assert asyncio.run(retire_script.run(item_id=999, apply=True, factory=object())) == 2


def test_retire_dry_run_never_writes(retire_script: ModuleType) -> None:
    """dry-run（默认）：不调 `apply_repair`，显式 `rollback()`。"""
    src = _RETIRE_SCRIPT_PATH.read_text(encoding="utf-8")
    assert "await session.rollback()" in src
    assert "parser.add_argument(\n        \"--item-id\"" in src or '"--item-id"' in src


def test_retire_source_checks_before_write(retire_script: ModuleType) -> None:
    """源码契约：`evaluate` 的校验先于 `item.status =` 赋值。"""
    src = _RETIRE_SCRIPT_PATH.read_text(encoding="utf-8")
    assert src.index("action != ACTION_PENDING") < src.index("item.status = RETIRED_STATUS")


# =========================================================================== #
# §6 `archive 277` 状态修复矩阵（Phase 101 §B 脚本，本次不改脚本本身）
# =========================================================================== #
def test_repair_277_maps_archived_to_submitted(repair_script: ModuleType) -> None:
    """`archive 277`：`archived → submitted`，`review_kind` / `review_submitter_id` 不动。"""
    assert repair_script.TARGET_ARCHIVE_ID == 277
    archive = SimpleNamespace(
        id=277, status="archived", review_kind="ARCHIVE_AMEND", review_submitter_id=6
    )
    action, notes = repair_script.evaluate(archive, has_amend_decision=False)
    assert action == repair_script.ACTION_PENDING
    assert any("status=submitted" in note for note in notes)
    # 只改 status 一个字段
    assert repair_script.compute_changes(archive) == {"status": "submitted"}


def test_repair_277_keeps_review_fields_and_is_idempotent(repair_script: ModuleType) -> None:
    """幂等 + 不覆盖审核字段：`review_kind=ARCHIVE_AMEND` / submitter=6 保持不变。"""
    already = SimpleNamespace(
        id=277, status="submitted", review_kind="ARCHIVE_AMEND", review_submitter_id=6
    )
    action, _ = repair_script.evaluate(already, has_amend_decision=False)
    assert action == repair_script.ACTION_ALREADY

    decided = SimpleNamespace(
        id=277, status="archived", review_kind="ARCHIVE_AMEND", review_submitter_id=6
    )
    refused, _ = repair_script.evaluate(decided, has_amend_decision=True)
    assert refused == repair_script.ACTION_REFUSE


def test_repair_script_only_apply_for_277(repair_script: ModuleType) -> None:
    """`--apply` 只认 `--archive-id 277`。"""
    assert asyncio.run(repair_script.run(archive_id=278, apply=True, factory=object())) == 2
