"""Phase 141 §4：进「我的档案」即清 —— 本人「从未提交」的手工草稿自动清理。

覆盖交办单 §4 的 ①–⑨：

1. ① **本人**的残留手工草稿 → 删掉、`discarded=1`（审计走 `_discard_draft_core`，
   `action='discard_draft_archive_auto'` + `reason='on_list_load'`）；
2. ② **别人的**（`uploader_id != 我`）→ **一条不动**（越权守卫，双层：SQL 候选集 + 逐条判据）；
3. ③ 有 `project_id` / `task_item_id` / `series_key` → 不动（派发填写，不是手工档）；
4. ④ 有 `archive_version` / 有 `change_type='submit'` 的 revision → 不动；
5. ⑤ `status != 'draft'` / `deleted_at` 非空 → 不动（后者是候选集口径，用 SQL 文案钉）；
6. ⑥ `review_kind='ARCHIVE_AMEND_DRAFT'` **绝不在候选集**，且逐条判据再兜一层；
7. ⑦ **幂等**：再调一次 → `discarded=0`；
8. ⑧ **单条失败不中断**（`begin_nested` 保存点隔离，跳过并计数）；
9. ⑨ 端点注册顺序：`/archives/discard-stale-drafts` 必须在 `/archives/{archive_id}` 之前。

沿用 phase96 的打桩手法（本机无 PG，不掉真库）；删除本身（材料级联 / 物理删 / 审计形状）
由 `test_phase96_draft_discard.py` 的端到端用例兜底，这里只验证「选谁去删」与「不越权」。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql

from app.core.auth import Principal
from app.models.enums import ArchiveStatus, ArchiveType, DataScope
from app.services import archive_service

ME = 971
OTHER = 972
AMEND_DRAFT = "ARCHIVE_AMEND_DRAFT"


# --------------------------------------------------------------------------- #
# 桩
# --------------------------------------------------------------------------- #
def _principal(user_id: int = ME, *, is_super: bool = False) -> Principal:
    return Principal(
        user_id=user_id,
        username=f"u{user_id}",
        real_name=f"用户{user_id}",
        college_id=1,
        department_id=3,
        permissions=frozenset(),
        data_scope=DataScope.SELF,
        is_super=is_super,
    )


def _archive(
    archive_id: int = 9801,
    *,
    uploader_id: int = ME,
    status: str = str(ArchiveStatus.DRAFT),
    archive_type: str = str(ArchiveType.PROJECT),
    series_key: str | None = None,
    project_id: int | None = None,
    task_item_id: int | None = None,
    review_kind: str | None = None,
) -> SimpleNamespace:
    """档案替身。缺省 = **本人手动建档的 draft**（= 可清的唯一形态）。"""
    return SimpleNamespace(
        id=archive_id,
        archive_no=f"P-971-1-2026-{archive_id}",
        name="残留手工草稿",
        archive_type=archive_type,
        status=status,
        uploader_id=uploader_id,
        college_id=1,
        department_id=3,
        current_version_id=None,
        deleted_at=None,
        series_key=series_key,
        project_id=project_id,
        task_item_id=task_item_id,
        review_kind=review_kind,
    )


class _Rows:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def all(self) -> list[Any]:
        return list(self._rows)


class _Nested:
    """`AsyncSession.begin_nested()` 的最低替身（只为让「保存点隔离」这段代码跑得动）。"""

    async def __aenter__(self) -> _Nested:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class _FakeSession:
    def __init__(self, candidates: list[Any] | None = None) -> None:
        self.candidates = list(candidates or [])
        self.savepoints = 0

    async def scalars(self, _stmt: Any) -> _Rows:
        # 本 spec 里唯一的 `scalars` 调用就是候选集；材料查询不进来（删除核心被替换了）
        return _Rows(self.candidates)

    async def scalar(self, _stmt: Any) -> int:
        return 0

    def begin_nested(self) -> _Nested:
        self.savepoints += 1
        return _Nested()


def _sql(statement: Any) -> str:
    return str(
        statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )


# --------------------------------------------------------------------------- #
# ① / ⑦ —— 正常清理 + 审计口径 + 幂等
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_discards_own_manual_draft(monkeypatch: pytest.MonkeyPatch) -> None:
    """① 本人的残留手工草稿 → 删掉、`discarded=1`、审计标 `auto` + `on_list_load`。"""
    calls: list[dict[str, Any]] = []

    async def _fake_core(_session: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return SimpleNamespace(discarded=True)

    async def _fake_version_state(_session: Any, _archive_id: int) -> tuple[bool, bool]:
        return False, False

    monkeypatch.setattr(archive_service, "_discard_draft_core", _fake_core)
    monkeypatch.setattr(archive_service, "_draft_version_state", _fake_version_state)

    session = _FakeSession([_archive(9801)])
    result = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME), meta={}
    )

    assert result == {"discarded": 1, "skipped": 0}
    assert len(calls) == 1
    assert calls[0]["audit_action"] == "discard_draft_archive_auto"
    assert calls[0]["audit_reason"] == "on_list_load"
    # 删除入口拿到的 principal 是**本人**（审计记在本人名下，不是 system）
    assert calls[0]["principal"].user_id == ME
    assert session.savepoints == 1


@pytest.mark.asyncio
async def test_idempotent_second_call_discards_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⑦ 幂等：清完再进一次列表 → `discarded=0`（候选集为空，一次删除都不发）。"""
    calls: list[int] = []

    async def _fake_core(_session: Any, **kwargs: Any) -> Any:
        calls.append(int(kwargs["archive"].id))
        return SimpleNamespace(discarded=True)

    async def _fake_version_state(_session: Any, _archive_id: int) -> tuple[bool, bool]:
        return False, False

    monkeypatch.setattr(archive_service, "_discard_draft_core", _fake_core)
    monkeypatch.setattr(archive_service, "_draft_version_state", _fake_version_state)

    session = _FakeSession([_archive(9801)])
    first = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME), meta={}
    )
    session.candidates = []  # 已删掉 → 下次查不到
    second = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME), meta={}
    )

    assert first["discarded"] == 1
    assert second == {"discarded": 0, "skipped": 0}
    assert calls == [9801]


# --------------------------------------------------------------------------- #
# ② —— 越权：别人的草稿一条不动（SQL + 逐条判据两层）
# --------------------------------------------------------------------------- #
def test_candidates_sql_is_scoped_to_me() -> None:
    """② SQL 口径：候选集只认 `uploader_id = 本人`，且排除软删 / 非 draft。"""
    sql = _sql(archive_service._stale_draft_candidates_stmt(ME, 200))

    assert "archive.uploader_id = 971" in sql
    assert "archive.deleted_at IS NULL" in sql
    assert "archive.status = 'draft'" in sql
    assert "LIMIT 200" in sql
    assert "ORDER BY archive.created_at" in sql


@pytest.mark.asyncio
async def test_other_users_draft_is_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """② 逐条判据：即使候选集里混进别人的行（将来谁改宽了 SQL），也**不删**。

    ⚠️ 连超管都不越权 —— 这个入口是「我的档案」页的副作用，不是管理工具。
    """
    calls: list[int] = []

    async def _fake_core(_session: Any, **kwargs: Any) -> Any:
        calls.append(int(kwargs["archive"].id))
        return SimpleNamespace(discarded=True)

    monkeypatch.setattr(archive_service, "_discard_draft_core", _fake_core)

    session = _FakeSession([_archive(9802, uploader_id=OTHER)])
    result = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME, is_super=True), meta={}
    )

    assert result == {"discarded": 0, "skipped": 1}
    assert calls == []


# --------------------------------------------------------------------------- #
# ③ —— 派发填写（不是手工档）不动
# --------------------------------------------------------------------------- #
def test_candidates_sql_requires_manual_archive() -> None:
    """③ SQL 口径：`series_key` / `project_id` / `task_item_id` 三者必须皆空。"""
    sql = _sql(archive_service._stale_draft_candidates_stmt(ME, 200))

    assert "archive.series_key IS NULL" in sql
    assert "archive.project_id IS NULL" in sql
    assert "archive.task_item_id IS NULL" in sql


@pytest.mark.parametrize(
    "kwargs",
    [
        {"project_id": 7},
        {"task_item_id": 9},
        {"series_key": "MAINT:C-JX:R-JX-RJ:S1-1:2026"},
    ],
)
@pytest.mark.asyncio
async def test_dispatched_archive_is_skipped(
    monkeypatch: pytest.MonkeyPatch, kwargs: dict[str, Any]
) -> None:
    """③ 逐条判据：派发填写的档案（维护链 / 项目下发 / 任务通道）**不当草稿丢**。"""
    calls: list[int] = []

    async def _fake_core(_session: Any, **more: Any) -> Any:
        calls.append(int(more["archive"].id))
        return SimpleNamespace(discarded=True)

    monkeypatch.setattr(archive_service, "_discard_draft_core", _fake_core)

    session = _FakeSession([_archive(9803, **kwargs)])
    result = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME), meta={}
    )

    assert result == {"discarded": 0, "skipped": 1}
    assert calls == []


# --------------------------------------------------------------------------- #
# ④ —— 有版本 / 有 submit 版本不动
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(("has_version", "has_submit"), [(True, False), (False, True)])
@pytest.mark.asyncio
async def test_archive_with_versions_is_skipped(
    monkeypatch: pytest.MonkeyPatch, has_version: bool, has_submit: bool
) -> None:
    """④ 一旦出现过版本或 submit revision，就说明它走过提交流程 —— 「从未提交」不成立。"""
    calls: list[int] = []

    async def _fake_core(_session: Any, **kwargs: Any) -> Any:
        calls.append(int(kwargs["archive"].id))
        return SimpleNamespace(discarded=True)

    async def _fake_version_state(_session: Any, _archive_id: int) -> tuple[bool, bool]:
        return has_version, has_submit

    monkeypatch.setattr(archive_service, "_discard_draft_core", _fake_core)
    monkeypatch.setattr(archive_service, "_draft_version_state", _fake_version_state)

    session = _FakeSession([_archive(9804)])
    result = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME), meta={}
    )

    assert result == {"discarded": 0, "skipped": 1}
    assert calls == []


# --------------------------------------------------------------------------- #
# ⑤ —— 非 draft 不动（deleted_at 归 SQL 口径）
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "status",
    [str(ArchiveStatus.SUBMITTED), str(ArchiveStatus.ARCHIVED), str(ArchiveStatus.REJECTED)],
)
@pytest.mark.asyncio
async def test_non_draft_status_is_skipped(
    monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """⑤ `status != 'draft'`（审核中 / 已归档 / 已退回）→ 逐条判据拦下。"""
    calls: list[int] = []

    async def _fake_core(_session: Any, **kwargs: Any) -> Any:
        calls.append(int(kwargs["archive"].id))
        return SimpleNamespace(discarded=True)

    async def _fake_version_state(_session: Any, _archive_id: int) -> tuple[bool, bool]:
        return False, False

    monkeypatch.setattr(archive_service, "_discard_draft_core", _fake_core)
    monkeypatch.setattr(archive_service, "_draft_version_state", _fake_version_state)

    session = _FakeSession([_archive(9805, status=status)])
    result = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME), meta={}
    )

    assert result == {"discarded": 0, "skipped": 1}
    assert calls == []


# --------------------------------------------------------------------------- #
# ⑥ —— 「修改中」绝不清（候选集 + 逐条判据）
# --------------------------------------------------------------------------- #
def test_candidates_sql_excludes_amend_draft() -> None:
    """⑥ SQL 口径：`review_kind='ARCHIVE_AMEND_DRAFT'` 不进候选集。

    自动清理撞上「修改中」= 把别人 / 本人正在改的内容抹掉（DR-012 的硬边界）。
    """
    sql = _sql(archive_service._stale_draft_candidates_stmt(ME, 200))

    assert "archive.review_kind IS NULL" in sql
    assert "archive.review_kind != 'ARCHIVE_AMEND_DRAFT'" in sql


@pytest.mark.asyncio
async def test_amend_draft_is_skipped_even_if_it_leaks_into_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⑥ 逐条判据：即便「修改中」的行漏进候选集，也**不删**（第二层兜底）。"""
    calls: list[int] = []

    async def _fake_core(_session: Any, **kwargs: Any) -> Any:
        calls.append(int(kwargs["archive"].id))
        return SimpleNamespace(discarded=True)

    async def _fake_version_state(_session: Any, _archive_id: int) -> tuple[bool, bool]:
        return False, False

    monkeypatch.setattr(archive_service, "_discard_draft_core", _fake_core)
    monkeypatch.setattr(archive_service, "_draft_version_state", _fake_version_state)

    session = _FakeSession([_archive(9806, review_kind=AMEND_DRAFT)])
    result = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME), meta={}
    )

    assert result == {"discarded": 0, "skipped": 1}
    assert calls == []


# --------------------------------------------------------------------------- #
# ⑧ —— 单条失败不中断
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_one_failure_does_not_stop_the_rest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """⑧ 三条里中间那条失败 → 另两条照删、失败那条计入 `skipped`、异常不外抛。

    每条各自一个保存点（`begin_nested`）：否则 PG 事务进入 aborted 态，
    后面每一句 SQL 都报 `InFailedSqlTransaction`，整个请求 500。
    """
    deleted: list[int] = []

    async def _fake_core(_session: Any, **kwargs: Any) -> Any:
        archive_id = int(kwargs["archive"].id)
        if archive_id == 9812:
            raise RuntimeError("boom")
        deleted.append(archive_id)
        return SimpleNamespace(discarded=True)

    async def _fake_version_state(_session: Any, _archive_id: int) -> tuple[bool, bool]:
        return False, False

    monkeypatch.setattr(archive_service, "_discard_draft_core", _fake_core)
    monkeypatch.setattr(archive_service, "_draft_version_state", _fake_version_state)

    session = _FakeSession([_archive(9811), _archive(9812), _archive(9813)])
    result = await archive_service.discard_my_stale_drafts(
        session, principal=_principal(ME), meta={}
    )

    assert deleted == [9811, 9813]
    assert result == {"discarded": 2, "skipped": 1}
    assert session.savepoints == 3  # 每条一个保存点


# --------------------------------------------------------------------------- #
# ⑨ —— 端点注册顺序
# --------------------------------------------------------------------------- #
def test_endpoint_declared_before_path_param_route() -> None:
    """⑨ 静态路径必须在 `/archives/{archive_id}` 之前 —— FastAPI 按声明顺序匹配。

    否则 `/archives/discard-stale-drafts` 会被 `{archive_id}` 吃掉 → int 解析失败 → 422。
    """
    source = (
        Path(__file__).resolve().parents[1] / "app" / "api" / "v1" / "endpoints" / "archives.py"
    ).read_text(encoding="utf-8")

    static_at = source.index('"/archives/discard-stale-drafts"')
    param_at = source.index('"/archives/{archive_id}", response_model=ApiResponse[ArchiveDetail]')
    assert static_at < param_at
