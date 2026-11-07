"""Phase 200 §2A：「已退回」筛选读 `review_record`，不再读 `archive.status`。

背景：Phase 200 第 1 步起，退回**不再写** `archive.status='rejected'` ——
首次提交退回落 `draft`，删除申请退回回 `prev_status`，归档后修改退回留在 `archived`。
于是 `archive` 行上没有任何「退回过」的痕迹，唯一留痕在 `review_record`。

本文件把 `_apply_filters(status="rejected")` 编译出的**真 SQL** 丢给 SQLite 求值
（本机没有 PostgreSQL，而这里只需要布尔语义），逐格验证判据；再钉住三件事：

1. `rejected` 判据 = 最近一条审核记录是退回 **且** 档案已离开审核中；
2. 「未归档」派生口径里**没有** `rejected` 了；
3. 退回通知按 `submit` / `delete` / `amend` 三种类型分流文案。
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from functools import lru_cache
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.dialects import postgresql

from app.models.archive import Archive
from app.repositories import archive_repository
from app.services import notification_service

# --------------------------------------------------------------------------- #
# 真 SQL 求值夹具
# --------------------------------------------------------------------------- #


@lru_cache(maxsize=None)
def _select_sql(status: str) -> str:
    """`status=<值>` 的**完整语句**（PostgreSQL 方言 + 字面量内联，可直接喂 SQLite）。

    ⚠️ 必须编译**整条** `SELECT archive.id FROM archive WHERE ...`，不能只编译
    `whereclause` —— 本判据含**关联子查询**（`review_record.archive_id = archive.id`），
    单独编译 whereclause 时外层 `archive` 不在任何 FROM 里，SQLAlchemy 会把 `archive`
    塞进子查询的 FROM，渲染成 `FROM review_record, archive` 的笛卡尔积：
    语句能跑、结果却是「全库只要有一个档案退回就全命中」。整条编译才与线上同构。
    """
    stmt = archive_repository._apply_filters(select(Archive.id), status=status)
    return str(
        stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )


def _matches(status: str, archive_status: str, deleted_at: str | None, reviews: list[tuple[int, str]]) -> bool:
    """一行档案 + 它的审核流水 → 是否命中 `status` 筛选。

    `reviews` 用 `[(id, action), ...]` 表达：**id 越大越新**（与 `review_record.id`
    自增语义一致，也避免用时间戳制造并列）。
    """
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute(
            "CREATE TABLE archive (id INTEGER PRIMARY KEY, status TEXT, deleted_at TEXT)"
        )
        conn.execute("CREATE TABLE review_record (id INTEGER PRIMARY KEY, archive_id INTEGER, action TEXT)")
        conn.execute(
            "INSERT INTO archive VALUES (1, ?, ?)",
            (archive_status, deleted_at),
        )
        conn.executemany(
            "INSERT INTO review_record VALUES (?, 1, ?)",
            [(rid, action) for rid, action in reviews],
        )
        hits = {row[0] for row in conn.execute(_select_sql(status))}
        return 1 in hits
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 判据矩阵
# --------------------------------------------------------------------------- #

# (说明, archive.status, deleted_at, [(review_id, action)], 期望命中)
CASES = [
    ("首次提交退回 → draft，最近一条是 reject", "draft", None, [(1, "reject")], True),
    ("归档后修改退回 → archived，最近一条是 amend_reject", "archived", None, [(1, "amend_reject")], True),
    ("删除申请退回 → archived（prev_status），最近一条是 reject", "archived", None, [(1, "reject")], True),
    ("退回后再通过：最近一条 approve", "archived", None, [(1, "reject"), (2, "approve")], False),
    ("修改退回后再批准：最近一条 amend_approve", "archived", None, [(1, "amend_reject"), (2, "amend_approve")], False),
    ("退回后又提交（审核中）→ 不该出现在「已退回」", "submitted", None, [(1, "reject")], False),
    ("从未被审核过", "draft", None, [], False),
    ("只有审批通过", "archived", None, [(1, "approve")], False),
    ("只有修改申请（未完）", "archived", None, [(1, "amend_request"), (2, "amend_draft")], False),
    ("退回后档案已撤销（void）→ 不在可退回态", "void", None, [(1, "reject")], False),
    ("退回但档案已软删除", "draft", "2026-10-01T00:00:00", [(1, "reject")], False),
    # 干扰项：别人的审核记录不影响本人
    ("退回记录属于别的档案（同表不同行）", "draft", None, [(1, "reject")], True),
]

CASE_IDS = [
    "submit_reject_to_draft",
    "amend_reject_stays_archived",
    "delete_reject_to_prev_status",
    "rejected_then_approved",
    "amend_rejected_then_approved",
    "rejected_then_resubmitted",
    "never_reviewed",
    "approve_only",
    "amend_in_progress_only",
    "rejected_but_voided",
    "rejected_but_soft_deleted",
    "reject_record_present",
]


@pytest.mark.parametrize(
    "label,archive_status,deleted_at,reviews,expected", CASES, ids=CASE_IDS
)
def test_rejected_filter_reads_latest_review_record(
    label: str, archive_status: str, deleted_at: str | None, reviews: list[tuple[int, str]], expected: bool
) -> None:
    hit = _matches("rejected", archive_status, deleted_at, reviews)
    assert hit is expected, f"{label}：期望 {'命中' if expected else '不命中'}，实际相反"


def test_rejected_filter_sql_never_filters_status_column_directly() -> None:
    """判据里不许再出现 `archive.status = 'rejected'` —— 这一列现在永远不会是这个值。"""
    sql = _select_sql("rejected")
    assert "review_record" in sql, "「已退回」必须读 review_record"
    assert "archive.status = 'rejected'" not in sql
    # 只剩「已离开审核中」这层状态白名单（draft / archived）
    assert "'draft'" in sql and "'archived'" in sql


def test_rejected_filter_sql_is_correlated_not_cartesian() -> None:
    """关联子查询里不许把 `archive` 再拉进 FROM —— 那就是全库命中的笛卡尔积。"""
    sql = _select_sql("rejected")
    inner = sql[sql.index("EXISTS (") :]
    assert "FROM review_record, archive" not in inner
    assert inner.count("FROM archive") == 0, inner


def test_unarchived_does_not_contain_rejected() -> None:
    """「未归档」派生口径只含草稿 + 审核中。"""
    assert archive_repository._UNARCHIVED_ARCHIVE_STATUSES == ("draft", "submitted")


def test_unarchived_filter_excludes_rejected_rows() -> None:
    assert _matches("unarchived", "draft", None, []) is True
    assert _matches("unarchived", "submitted", None, []) is True
    # 存量 rejected 行（生产为 0）不再被「未归档」捡进来
    assert _matches("unarchived", "rejected", None, []) is False


def test_plain_status_filter_still_works() -> None:
    """普通状态筛选没被顺手改坏：`status=draft` 仍是逐值匹配。"""
    assert _matches("draft", "draft", None, []) is True
    assert _matches("draft", "archived", None, []) is False


def test_rejected_filter_does_not_leak_across_archives() -> None:
    """A 档案退回过、B 档案没有 → 「已退回」只命中 A。

    这条是**笛卡尔积型假命中**的定点守卫：若子查询把 `archive` 拉进自己的 FROM，
    只要全库存在一条退回记录，所有 draft / archived 档案都会一起命中。
    """
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute(
            "CREATE TABLE archive (id INTEGER PRIMARY KEY, status TEXT, deleted_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE review_record (id INTEGER PRIMARY KEY, archive_id INTEGER, action TEXT)"
        )
        conn.executemany(
            "INSERT INTO archive VALUES (?, ?, NULL)",
            [(1, "draft"), (2, "draft"), (3, "archived")],
        )
        conn.executemany(
            "INSERT INTO review_record VALUES (?, ?, ?)",
            [(10, 1, "reject"), (11, 2, "approve")],
        )
        hits = {row[0] for row in conn.execute(_select_sql("rejected"))}
        assert hits == {1}, f"已退回命中 {hits}，期望只命中档案 1"
    finally:
        conn.close()


# --------------------------------------------------------------------------- #
# 退回通知文案分流
# --------------------------------------------------------------------------- #


class _FakeRepo:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    async def create_many(self, session, rows):  # noqa: ANN001, ANN202
        self.rows.extend(rows)
        return len(rows)


async def _build_notice(monkeypatch, scope: str) -> dict:
    repo = _FakeRepo()

    async def _enabled(session):  # noqa: ANN001, ANN202
        return SimpleNamespace(enabled=True)

    monkeypatch.setattr(notification_service, "load_config", _enabled)
    monkeypatch.setattr(notification_service.notification_repository, "create_many", repo.create_many)
    archive = SimpleNamespace(
        id=284,
        year=2026,
        name="2026年度教学档案",
        archive_no="A-284",
        responsible_user_id=15,
    )
    await notification_service.notify_archive_rejected(
        object(),
        archive=archive,
        reject_reason="材料不完整",
        reviewed_at=dt.datetime(2026, 10, 23, tzinfo=dt.UTC),
        reject_scope=scope,
    )
    assert len(repo.rows) == 1
    return repo.rows[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["submit", "delete", "amend"])
async def test_reject_notice_title_and_tail(monkeypatch, scope: str) -> None:
    row = await _build_notice(monkeypatch, scope)
    assert "材料不完整" in row["message"]
    if scope == "submit":
        assert row["title"] == "档案被退回"
        assert "请修改后重新提交" in row["message"]
    elif scope == "delete":
        assert row["title"] == "档案删除申请被退回"
        assert "请修改后重新提交" not in row["message"]
        assert "未做任何删除" in row["message"]
    else:
        assert row["title"] == "归档后修改被退回"
        assert "请修改后重新提交" not in row["message"]
        assert "已撤销" in row["message"]


@pytest.mark.asyncio
async def test_reject_notice_unknown_scope_falls_back_to_submit(monkeypatch) -> None:
    row = await _build_notice(monkeypatch, "whatever")
    assert row["title"] == "档案被退回"


@pytest.mark.asyncio
async def test_disabled_channel_writes_nothing(monkeypatch) -> None:
    async def _disabled(session):  # noqa: ANN001, ANN202
        return SimpleNamespace(enabled=False)

    monkeypatch.setattr(notification_service, "load_config", _disabled)
    archive = SimpleNamespace(
        id=1, year=2026, name="x", archive_no="A-1", responsible_user_id=15
    )
    count = await notification_service.notify_archive_rejected(
        object(),
        archive=archive,
        reject_reason=None,
        reviewed_at=dt.datetime(2026, 10, 23, tzinfo=dt.UTC),
    )
    assert count == 0
