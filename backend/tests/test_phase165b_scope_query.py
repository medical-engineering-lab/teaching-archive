# -*- coding: utf-8 -*-
"""Phase 165B / 165E / 165F：维护范围判重的**查询**、并发锁与周期建档。

`test_phase165_scope_dedupe.py` 守的是**判据**（纯函数，31 例）。
这里守的是判据外面的三圈：

- **165B**：`find_blocking_maintenance_scope()` 怎么把候选行喂给判据、按什么优先级
  挑一条报出来；`repo.list_scope_candidates()` 的 SQL 到底筛了什么（不带库也要能验）。
- **165E**：锁的 key 两个入口一致、非 PG 跳过、锁失败不阻断、「同 scope 只成功一次」。
- **165F**：三个建档入口共用一份周期逻辑 —— 旧档案 archived 时另开 `.I`，draft 时复用。

这些用例全部不碰真库：SQL 用「捕获 stmt + literal_binds 编译」验口径，
查询函数与建档函数用桩喂数据。
"""

from __future__ import annotations

import datetime as dt
import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from app.core.auth import Principal
from app.core.errors import BusinessError, ErrorCode
from app.models.enums import DataScope, DepartmentType
from app.repositories import maintenance_repository as repo
from app.repositories import organization_repository
from app.services import archive_entry_service as aes
from app.services import maintenance_chain_service as mcs
from app.services import maintenance_dedupe as dedupe

COLLEGE = 1
DEPARTMENT = 3
TEACHER = 9
FORM_ID = 7


async def _await(value: Any) -> Any:
    """把常量包成 awaitable（monkeypatch 一个 async 函数用）。"""
    return value


def _principal() -> Principal:
    return Principal(
        user_id=TEACHER,
        username="teacher",
        real_name="教师",
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        permissions=frozenset(),
        data_scope=DataScope.SELF,
        is_super=False,
    )


def _row(
    *,
    item_id: int = 800,
    item_status: str | None = "draft",
    archive_id: int | None = 555,
    archive_status: str | None = "draft",
    archive_no: str | None = "M-2026-0001",
    archive_deleted: bool = False,
    assignment_status: str | None = "active",
    deadline: dt.date | None = dt.date(2026, 12, 31),
) -> Any:
    """`ScopeCandidate` 的等价物（仓库层返回的具名元组）。"""
    return SimpleNamespace(
        item_id=item_id,
        item_status=item_status,
        deadline=deadline,
        archive_id=archive_id,
        archive_status=archive_status,
        archive_no=archive_no,
        archive_deleted=archive_deleted,
        assignment_status=assignment_status,
    )


def _patch_candidates(monkeypatch: pytest.MonkeyPatch, rows: list[Any]) -> dict[str, Any]:
    seen: dict[str, Any] = {"calls": []}

    async def fake_list(_session: Any, **kw: Any) -> list[Any]:
        seen["calls"].append(kw)
        return rows

    monkeypatch.setattr(repo, "list_scope_candidates", fake_list)
    return seen


# =========================================================================== #
# §1 find_blocking_maintenance_scope：优先级与「命中 ≠ 拦住」
# =========================================================================== #
@pytest.mark.asyncio
async def test_no_candidate_means_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """一条候选都没有 → `None`（放行）。"""
    _patch_candidates(monkeypatch, [])
    hit = await mcs.find_blocking_maintenance_scope(
        None,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert hit is None
    assert dedupe.is_blocking(hit) is False


@pytest.mark.asyncio
async def test_only_closed_and_finished_means_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    """**只命中一条已归档且材料已结束的档案 → 放行**（`hit` 不是 `None`，但不拦）。

    这是整个 Phase 165 最容易写错的一处：`hit is not None` 不等于「拦住了」。
    所以这里连 `hit` 本身都断言成 `None` —— 查询函数只返回**挡路的**那一条，
    放行的候选不该被当成结果递出去。
    """
    _patch_candidates(
        monkeypatch,
        [_row(archive_status="archived", item_status="finalized")],
    )
    hit = await mcs.find_blocking_maintenance_scope(
        None,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert hit is None


@pytest.mark.asyncio
async def test_soft_deleted_candidate_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    """已软删的档案 → 判据放行，哪怕它是唯一那条。"""
    _patch_candidates(
        monkeypatch,
        [_row(archive_status="archived", item_status="draft", archive_deleted=True)],
    )
    hit = await mcs.find_blocking_maintenance_scope(
        None,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert hit is None


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["draft", "submitted", "reviewing", "rejected"])
async def test_open_archive_statuses_are_reported(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """还开着的四种档案状态都要被报出来（`rejected` 也算：人还在改）。"""
    _patch_candidates(monkeypatch, [_row(archive_status=status, item_status="draft")])
    hit = await mcs.find_blocking_maintenance_scope(
        None,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert hit is not None
    assert hit.archive_status == status
    assert dedupe.hit_reason(hit) == dedupe.REASON_OPEN_ARCHIVE
    assert dedupe.is_blocking(hit) is True


@pytest.mark.asyncio
async def test_unbuilt_config_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    """有配置没建档（`archive_id is None`）也算候选 → 拦住。"""
    _patch_candidates(
        monkeypatch,
        [_row(archive_id=None, archive_status=None, item_status="pending")],
    )
    hit = await mcs.find_blocking_maintenance_scope(
        None,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert hit is not None
    assert dedupe.hit_reason(hit) == dedupe.REASON_NO_ARCHIVE
    # 但它是「正常在办」（材料 pending）→ 前端该看到 skipped，不是 blocked
    assert dedupe.is_healthy_in_progress(hit) is True


@pytest.mark.asyncio
async def test_priority_prefers_open_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    """同时命中「开着的档案」与「已归档但材料没做完」→ 报**开着的那条**。

    顺序就是 `blocking_scope_reason` 的判断顺序：用户最可能以为「就是这一份」的，
    先报出来；否则提示会指向一条已经归档的旧档，让人更懵。
    """
    _patch_candidates(
        monkeypatch,
        [
            # 故意把优先级低的放前面：排序必须由 hit_priority 决定，不是查询顺序
            _row(item_id=801, archive_status="archived", item_status="draft"),
            _row(item_id=802, archive_status="void", item_status="pending"),
            _row(item_id=803, archive_status="submitted", item_status="draft"),
        ],
    )
    hit = await mcs.find_blocking_maintenance_scope(
        None,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert hit is not None
    assert hit.item_id == 803
    assert hit.archive_status == "submitted"


@pytest.mark.asyncio
async def test_result_carries_display_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    """`hit` 上的档案号 / 截止 / 配置状态要一路带到 `blocked_details`（前端直接显示）。"""
    _patch_candidates(
        monkeypatch,
        [
            _row(
                archive_status="draft",
                item_status="draft",
                archive_no="M-2026-0088",
                assignment_status="cancelled",
            )
        ],
    )
    hit = await mcs.find_blocking_maintenance_scope(
        None,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert hit is not None
    detail = dedupe.blocking_detail(user_id=TEACHER, form_id=FORM_ID, hit=hit)
    assert detail["archive_no"] == "M-2026-0088"
    assert detail["deadline"] == "2026-12-31"
    assert detail["archive_status"] == "draft"
    # 配置已撤销但档案还开着 → 历史坏账，不当「正常在办」
    assert dedupe.is_healthy_in_progress(hit) is False


@pytest.mark.asyncio
async def test_query_passes_scope_verbatim(monkeypatch: pytest.MonkeyPatch) -> None:
    """四个维度原样传给仓库层（`form_id=None` 不在这里归一，交给 SQL 用 IS NULL）。"""
    seen = _patch_candidates(monkeypatch, [])
    await mcs.find_blocking_maintenance_scope(
        None,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert seen["calls"] == [
        {
            "teacher_id": TEACHER,
            "form_id": None,
            "college_id": COLLEGE,
            "department_id": DEPARTMENT,
        }
    ]


# =========================================================================== #
# §2 repo.list_scope_candidates：SQL 口径（捕获 stmt 后编译，不需要库）
# =========================================================================== #
class _CaptureSession:
    def __init__(self, rows: list[Any] | None = None) -> None:
        self.stmts: list[Any] = []
        self._rows = rows or []

    async def execute(self, stmt: Any, *_a: Any, **_kw: Any) -> Any:
        self.stmts.append(stmt)
        return SimpleNamespace(all=lambda: self._rows)


async def _compile_sql(form_id: int | None) -> str:
    session = _CaptureSession()
    await repo.list_scope_candidates(
        session,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=form_id,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert len(session.stmts) == 1
    return str(session.stmts[0].compile(compile_kwargs={"literal_binds": True}))


@pytest.mark.asyncio
async def test_sql_uses_is_null_for_attachment_only() -> None:
    """仅附件（`form_id=None`）必须用 `IS NULL` —— `== None` 在 SQL 里永假。"""
    sql = await _compile_sql(None)
    assert "maintenance_item.form_id IS NULL" in sql
    assert "maintenance_item.form_id =" not in sql


@pytest.mark.asyncio
async def test_sql_matches_form_id_exactly() -> None:
    sql = await _compile_sql(FORM_ID)
    assert f"maintenance_item.form_id = {FORM_ID}" in sql
    assert "maintenance_item.form_id IS NULL" not in sql


@pytest.mark.asyncio
async def test_sql_only_counts_maintenance_archives() -> None:
    """只认 `archive_type = 'MAINTENANCE'`：项目档案上的同表配置不得挡路。"""
    sql = await _compile_sql(FORM_ID)
    assert "archive.archive_type = 'MAINTENANCE'" in sql


@pytest.mark.asyncio
async def test_sql_owns_by_archive_not_by_assignment() -> None:
    """已建档那条按 **archive 自己的** 归属判（assignment/item 的组织可能漂移过）。"""
    sql = await _compile_sql(FORM_ID)
    assert "archive.responsible_user_id = 9" in sql
    assert "archive.college_id = 1" in sql
    assert "archive.department_id = 3" in sql


@pytest.mark.asyncio
async def test_sql_unbuilt_branch_requires_assignment() -> None:
    """未建档那条要求 `assignment_id IS NOT NULL` —— 游离材料不是一份配置。"""
    sql = await _compile_sql(FORM_ID)
    assert "maintenance_item.archive_id IS NULL" in sql
    assert "maintenance_item.assignment_id IS NOT NULL" in sql
    assert "maintenance_item.user_id = 9" in sql


@pytest.mark.asyncio
async def test_sql_does_not_filter_by_year_or_term() -> None:
    """⚠️ `year` / `term` **不进** scope（跨学年草稿是另一单）。"""
    sql = await _compile_sql(FORM_ID)
    assert "maintenance_item.year" not in sql
    assert "maintenance_item.term" not in sql
    assert "archive.year" not in sql


@pytest.mark.asyncio
async def test_sql_keeps_soft_deleted_rows() -> None:
    """已软删的档案照样捞出来（放行由纯函数做）—— 所以 WHERE 里不许出现 deleted_at。"""
    sql = await _compile_sql(FORM_ID)
    where = sql.split("WHERE", 1)[1]
    assert "deleted_at" not in where
    # 但 SELECT 里要有它，否则映射不出 `archive_deleted`
    assert "archive.deleted_at" in sql


@pytest.mark.asyncio
async def test_rows_map_to_candidates() -> None:
    """9 列 → `ScopeCandidate` 的逐个字段映射（含 NULL 归一）。

    Phase 171 在投影末尾补了 `maintenance_item.form_id`（批量配置器按表分组），
    列顺序仍与 `_to_candidates()` 绑定。
    """
    session = _CaptureSession(
        rows=[
            (
                800,
                "draft",
                dt.date(2026, 12, 31),
                555,
                "archived",
                "M-2026-0001",
                None,
                "active",
                FORM_ID,
            ),
            (801, None, None, None, None, None, None, None, None),
        ]
    )
    rows = await repo.list_scope_candidates(
        session,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert rows[0].item_id == 800
    assert rows[0].archive_id == 555
    assert rows[0].archive_deleted is False
    assert rows[0].assignment_status == "active"
    assert rows[0].form_id == FORM_ID
    assert rows[1].archive_id is None
    assert rows[1].archive_status is None
    assert rows[1].deadline is None
    assert rows[1].form_id is None


# =========================================================================== #
# §3 165E：advisory lock
# =========================================================================== #
class _PgSession:
    def __init__(self, *, dialect: str = "postgresql", fail: bool = False) -> None:
        self.dialect = dialect
        self.fail = fail
        self.executed: list[tuple[str, Any]] = []

    def get_bind(self) -> Any:
        return SimpleNamespace(dialect=SimpleNamespace(name=self.dialect))

    async def execute(self, stmt: Any, params: Any = None) -> Any:
        if self.fail:
            raise RuntimeError("lock timeout")
        self.executed.append((str(stmt), params))
        return SimpleNamespace(all=lambda: [])


def test_lock_sql_is_stable_and_not_python_hash() -> None:
    """锁 key 必须由库里算（`hashtextextended`）—— Python `hash()` 跨进程随机化，等于没锁。"""
    sql = str(mcs._SCOPE_LOCK_SQL)
    assert "pg_advisory_xact_lock" in sql
    assert "hashtextextended" in sql
    assert "maint_scope:" in sql
    assert "hash(" not in sql.replace("hashtextextended(", "")
    # 四个维度都在 key 里，顺序固定
    for name in ("teacher_id", "form_id", "college_id", "department_id"):
        assert f":{name}" in sql
    assert sql.index(":teacher_id") < sql.index(":form_id") < sql.index(":college_id")


@pytest.mark.asyncio
async def test_lock_normalizes_attachment_only_form() -> None:
    """仅附件必须传 `0` 而不是 `None` —— 否则两个入口会落到两把不同的锁上。"""
    session = _PgSession()
    await mcs._lock_maintenance_scope(
        session,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert len(session.executed) == 1
    _, params = session.executed[0]
    assert params["form_id"] == 0
    assert params["teacher_id"] == TEACHER
    assert params["college_id"] == COLLEGE
    assert params["department_id"] == DEPARTMENT


@pytest.mark.asyncio
async def test_lock_takes_same_key_from_both_channels() -> None:
    """两个入口的 key 取自同一组值 → 落到同一把锁。

    这里把「入口传参」与「锁函数入参」分开验：只要四个值一致，
    锁函数算出来的 key 必然一致（SQL 是同一个常量）。
    """
    for fn in (mcs.create_assignments, mcs.create_self_assignments):
        src = inspect.getsource(fn)
        lock_at = src.find("_lock_maintenance_scope(")
        assert lock_at > -1, fn.__name__
        block = src[lock_at : lock_at + 400]
        for kw in ("teacher_id=", "form_id=", "college_id=", "department_id="):
            assert kw in block, f"{fn.__name__} 少了 {kw}"

    # 同一组值 → 同一份参数
    a, b = _PgSession(), _PgSession()
    kwargs = dict(
        teacher_id=TEACHER,
        form_id=None,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    await mcs._lock_maintenance_scope(a, **kwargs)  # type: ignore[arg-type]
    await mcs._lock_maintenance_scope(b, **kwargs)  # type: ignore[arg-type]
    assert a.executed[0][1] == b.executed[0][1]


@pytest.mark.asyncio
async def test_lock_skipped_on_non_postgres() -> None:
    """非 PostgreSQL（本机 SQLite / 裸 session）直接跳过，不报错、不发语句。"""
    session = _PgSession(dialect="sqlite")
    await mcs._lock_maintenance_scope(
        session,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert session.executed == []


@pytest.mark.asyncio
async def test_lock_skipped_when_session_has_no_bind() -> None:
    """测试桩常见形态：没有 `get_bind` → 跳过（而不是 AttributeError）。"""
    await mcs._lock_maintenance_scope(
        SimpleNamespace(),  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )


@pytest.mark.asyncio
async def test_lock_failure_does_not_break_the_write_path() -> None:
    """取锁失败只记 warning —— 它只是并发优化，不该把配置路径带崩。"""
    session = _PgSession(fail=True)
    await mcs._lock_maintenance_scope(
        session,  # type: ignore[arg-type]
        teacher_id=TEACHER,
        form_id=FORM_ID,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
    )
    assert session.executed == []


# =========================================================================== #
# §4 165F：周期建档统一
# =========================================================================== #
class _FlushSession:
    def __init__(self) -> None:
        self.flushed = 0

    async def flush(self) -> None:
        self.flushed += 1


def _item(
    *,
    item_id: int = 700,
    status: str = "draft",
    archive_id: int | None = None,
    year: int = 2026,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=item_id,
        status=status,
        archive_id=archive_id,
        user_id=TEACHER,
        college_id=COLLEGE,
        department_id=DEPARTMENT,
        year=year,
        form_version_id=5,
        form_instance_id=11,
    )


def _patch_series(
    monkeypatch: pytest.MonkeyPatch, *, base_status: str, cycle_id: int = 999
) -> dict[str, Any]:
    seen: dict[str, Any] = {"calls": []}

    async def fake_series(_session: Any, **kw: Any) -> Any:
        seen["calls"].append(kw)
        if kw.get("series_suffix"):
            return SimpleNamespace(id=cycle_id, status="draft")
        return SimpleNamespace(id=555, status=base_status)

    monkeypatch.setattr(aes, "get_or_create_archive_series", fake_series)

    async def fake_category(_session: Any) -> int:
        return 12

    monkeypatch.setattr(mcs, "_fallback_category", fake_category)
    return seen


@pytest.mark.asyncio
async def test_plain_archive_reuses_draft_base(monkeypatch: pytest.MonkeyPatch) -> None:
    """仅附件 + base 是 `draft` → 复用，**不**请求周期档案。"""
    seen = _patch_series(monkeypatch, base_status="draft")
    item = _item()
    session = _FlushSession()

    out = await mcs._create_plain_archive_for_item(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,  # type: ignore[arg-type]
        meta={},
    )

    assert out["archive_id"] == 555
    assert item.archive_id == 555
    assert len(seen["calls"]) == 1
    assert "series_suffix" not in seen["calls"][0]
    # 组织 / 年份一律取 item 自己的值
    call = seen["calls"][0]
    assert (call["college_id"], call["department_id"], call["owner_user_id"]) == (
        COLLEGE,
        DEPARTMENT,
        TEACHER,
    )
    assert call["year"] == 2026
    assert call["form_id"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["archived", "void", "submitted", "rejected"])
async def test_plain_archive_opens_cycle_when_base_closed(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """仅附件 + base 非 draft → 另开周期档案（`.I`），旧档案只读。"""
    seen = _patch_series(monkeypatch, base_status=status)
    item = _item()
    session = _FlushSession()

    out = await mcs._create_plain_archive_for_item(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,  # type: ignore[arg-type]
        meta={},
    )

    assert out["archive_id"] == 999
    assert item.archive_id == 999
    assert len(seen["calls"]) == 2
    cycle = seen["calls"][1]
    assert cycle["series_suffix"] == "cycle=700"
    assert cycle["allow_suffix"] is True
    # 两次调用的其它参数必须完全一致（只有后缀与 allow_suffix 不同）
    base = dict(seen["calls"][0])
    for key in ("series_suffix", "allow_suffix"):
        cycle.pop(key, None)
        base.pop(key, None)
    assert cycle == base


@pytest.mark.asyncio
async def test_form_archive_reuses_draft_base(monkeypatch: pytest.MonkeyPatch) -> None:
    """在线表格 + base `draft` → 复用；分类 / 名称 / 版本号取表格与 item 上的值。"""
    seen = _patch_series(monkeypatch, base_status="draft")
    item = _item(status="pending")
    form = SimpleNamespace(id=FORM_ID, name="教学活动表", category_id=12)
    session = _FlushSession()

    out = await mcs._create_archive_for_item(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,  # type: ignore[arg-type]
        form=form,  # type: ignore[arg-type]
        meta={},
    )

    assert out["archive_id"] == 555
    assert len(seen["calls"]) == 1
    call = seen["calls"][0]
    assert call["form_id"] == FORM_ID
    assert call["name"] == "教学活动表"
    assert call["form_version_id"] == 5
    # Phase 68：材料状态收到维护档案的唯一合法态
    assert item.status == "draft"


@pytest.mark.asyncio
async def test_form_archive_opens_cycle_when_base_archived(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """在线表格 + base `archived` → 周期档案（否则材料会挂到旧档下、看不见也改不了）。"""
    seen = _patch_series(monkeypatch, base_status="archived")
    item = _item(item_id=701)
    form = SimpleNamespace(id=FORM_ID, name="教学活动表", category_id=12)
    session = _FlushSession()

    out = await mcs._create_archive_for_item(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,  # type: ignore[arg-type]
        form=form,  # type: ignore[arg-type]
        meta={},
    )

    assert out["archive_id"] == 999
    assert seen["calls"][1]["series_suffix"] == "cycle=701"
    assert seen["calls"][1]["allow_suffix"] is True


def test_three_entries_share_one_helper() -> None:
    """三个建档入口都必须走 `_get_or_create_item_series_archive` —— 各写一套迟早漂。"""
    for fn in (
        mcs._create_archive_for_item,
        mcs._create_plain_archive_for_item,
        mcs.create_self_assignments,
    ):
        src = inspect.getsource(fn)
        assert "_get_or_create_item_series_archive(" in src, fn.__name__
        # 也不许自己再调一次「只按 series_key 取」的旧路径
        assert "get_or_create_archive_series(" not in src, fn.__name__


def test_cycle_suffix_does_not_break_series_parsing() -> None:
    """`:cycle=` 追加在尾部，`parse_series_form_id` 仍能反解出表。"""
    key = "MAINT:college=1:department=3:owner=9:category=12:form=7:year=2026:cycle=700"
    assert aes.parse_series_form_id(key) == 7
    plain = "MAINT:college=1:department=3:owner=9:category=12:form=7:year=2026"
    assert aes.parse_series_form_id(plain) == 7


# =========================================================================== #
# §5 并发语义：同一 scope 只成功一次（串行复现，不依赖真库）
# =========================================================================== #
@pytest.mark.asyncio
async def test_second_request_for_same_scope_does_not_create_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """两个请求先后配同一个 scope → 只成功一个。

    真并发要靠 `pg_advisory_xact_lock` 串行化（本机没 PG）；这里复现的是**锁之后的语义**：
    第一个请求建完，第二个请求再查 scope 就必须看得见那条档案，从而不再新建。

    同时顺带验：锁语句在每次循环里都在 scope 查询**之前**发出。
    """
    state = {"created": False}
    events: list[str] = []
    calls: list[dict[str, Any]] = []

    class _Session:
        """PG 方言 + 记录语句顺序 + `scalar` 恒「没有旧配置」。"""

        def __init__(self) -> None:
            self.statements: list[str] = []

        def get_bind(self) -> Any:
            return SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))

        async def execute(self, stmt: Any, params: Any = None) -> Any:
            if str(stmt).lstrip().startswith("SELECT pg_advisory"):
                events.append("lock")
            self.statements.append(str(stmt))
            # 一个结果壳，三种取法都给（锁语句 / `_project_bound_assignment_ids` 各用一种）
            return SimpleNamespace(
                all=lambda: [],
                scalars=lambda: SimpleNamespace(all=lambda: []),
                scalar_one_or_none=lambda: None,
                first=lambda: None,
            )

        async def scalar(self, stmt: Any) -> Any:  # noqa: ARG002
            return None

        async def get(self, entity: Any, pk: Any, **_kw: Any) -> Any:
            return SimpleNamespace(id=int(pk), name="表7", category_id=12)

        async def flush(self) -> None:
            return None

    async def fake_scope(_session: Any, **_kw: Any) -> Any:
        events.append("scope")
        if not state["created"]:
            return None
        return dedupe.MaintenanceScopeHit(
            archive_id=555,
            archive_status="draft",
            archive_no="M-2026-0001",
            item_id=800,
            item_status="pending",
            deadline=dt.date(2026, 12, 31),
            assignment_status="active",
        )

    async def fake_assignment_create(_session: Any, **kw: Any) -> Any:
        calls.append({"fn": "assignment_create", **kw})
        state["created"] = True  # 第一笔建完 → 后续请求就能查到
        return SimpleNamespace(id=901)

    async def fake_item_create(_session: Any, **kw: Any) -> Any:
        calls.append({"fn": "item_create", **kw})
        return SimpleNamespace(id=801, status=kw.get("status"), archive_id=None)

    monkeypatch.setattr(mcs, "find_blocking_maintenance_scope", fake_scope)
    monkeypatch.setattr(mcs.repo, "assignment_create", fake_assignment_create)
    monkeypatch.setattr(mcs.repo, "item_create", fake_item_create)
    monkeypatch.setattr(mcs, "queue_event", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        organization_repository,
        "get_by_id",
        lambda *_a, **_kw: _await(
            SimpleNamespace(
                id=DEPARTMENT,
                parent_id=COLLEGE,
                type=DepartmentType.ROOM,
                deleted_at=None,
            )
        ),
    )

    payload = SimpleNamespace(
        department_task_id=None,
        target_department_id=DEPARTMENT,
        form_id=FORM_ID,
        entry_id=None,
        deadline=dt.date(2026, 12, 31),
        year=2026,
        term=0,
        form_version_id=None,
        copies=1,
        required=True,
        effective_from=None,
        effective_to=None,
        user_ids=[TEACHER],
        remark=None,
    )

    first = await mcs.create_assignments(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        payload=payload,
    )
    second = await mcs.create_assignments(
        _Session(),  # type: ignore[arg-type]
        principal=_principal(),
        payload=payload,
    )

    assert first["created"] == 1
    assert second["created"] == 0
    # 第二笔走「正常在办」→ skipped（不是 blocked：那单确实还在维护中）
    assert second["skipped"] == 1
    assert second["blocked"] == 0
    # 全程只建了一套行
    assert [c["fn"] for c in calls] == ["assignment_create", "item_create"]
    # 每次循环都是「先加锁、再查 scope」
    assert events == ["lock", "scope", "lock", "scope"]


@pytest.mark.asyncio
async def test_foreign_archive_number_collision_opens_cycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """旧项目档占用同形 M 编号时，不能卡死维护建档 —— 首轮撞号后按 cycle 补救。"""
    calls: list[dict[str, Any]] = []
    cycle = SimpleNamespace(id=1001, status="draft")

    async def fake_series(_session: Any, **kw: Any) -> Any:
        calls.append(kw)
        if kw.get("series_suffix"):
            return cycle
        raise BusinessError(ErrorCode.DUPLICATE_KEY, "archive_no exists")

    monkeypatch.setattr(aes, "get_or_create_archive_series", fake_series)

    async def fake_category(_session: Any) -> int:
        return 12

    monkeypatch.setattr(mcs, "_fallback_category", fake_category)
    item = _item(item_id=700, year=2026)
    session = _FlushSession()

    out = await mcs._create_plain_archive_for_item(
        session,  # type: ignore[arg-type]
        principal=_principal(),
        item=item,  # type: ignore[arg-type]
        meta={},
    )

    assert out["archive_id"] == 1001
    assert item.archive_id == 1001
    assert len(calls) == 2
    assert calls[1]["series_suffix"] == "cycle=700"
    assert calls[1]["allow_suffix"] is True
