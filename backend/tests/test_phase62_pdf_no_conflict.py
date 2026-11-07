"""Phase 62：表格 PDF 编号（`uq_form_pdf_no`）冲突 + 错误原文外泄的回归。

线上现场（2026-10-05 22:49，档案 151「保存并提交审核」）页面上弹出
`sqlalchemy.exc.IntegrityError … duplicate key … INSERT INTO archive_form_pdf …` 原文。根因链：

1. `form_pdf_service._next_seq` 用 `count(*) + 1` 算序号 → 历史序号有空洞（缺 11 号）时
   算出的号**已被占用**（16）→ INSERT 撞 `uq_form_pdf_no`；
2. `archive_service._sync_form_pdf_to_archive` 把它 `except` 掉、又把 `str(exc)` 塞进
   `pdf_error` → `_bootstrap_pdf_version` → `submit_archive` 转成 **400**，**绕开全局脱敏**。

本机没有 PostgreSQL，全部用打桩 session 验证三件事：
- 序号口径 = 「同前缀最大序号 + 1」（有空洞也不撞号）；
- 唯一键冲突在**保存点**内重算重试（并发同号自愈），且不影响其他表继续生成；
- `pdf_error` / `archive_error` 与 500 响应里不再出现驱动 / SQL 原文。

真机验收（需要 PostgreSQL，deploy 后做）：见 `docs/phase62-pdf-no-conflict.md` §4。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

from app.core.errors import BusinessError, ErrorCode, safe_failure_text
from app.services import archive_service
from app.services import form_pdf_service

pytestmark = pytest.mark.asyncio

# 任何对外文案里都不允许出现的「内部痕迹」
FORBIDDEN_TOKENS = (
    "sqlalchemy",
    "asyncpg",
    "duplicate key",
    "insert into",
    "select ",
    "update ",
    "uniqueviolation",
    "pendingrollback",
    "[sql",
    "uq_form_pdf_no",
)


def _assert_no_db_details(text: str) -> None:
    lowered = (text or "").lower()
    for token in FORBIDDEN_TOKENS:
        assert token not in lowered, f"对外文案泄露内部细节：{token!r} in {text!r}"


def _unique_violation(sqlstate: str = "23505") -> IntegrityError:
    """与真实 asyncpg 同形：约束冲突信息只在 `orig`，判定属性是 `sqlstate`（不是 pgcode）。"""

    class _Orig(Exception):
        pass

    orig = _Orig('duplicate key value violates unique constraint "uq_form_pdf_no"')
    orig.sqlstate = sqlstate  # type: ignore[attr-defined]
    return IntegrityError(
        "INSERT INTO archive_form_pdf (pdf_no, instance_id) VALUES ($1, $2)", {}, orig
    )


class _Result:
    def __init__(self, value: Any) -> None:
        self._value = value

    def scalar_one(self) -> Any:
        return self._value


class _Nested:
    """保存点：异常继续向外抛（等价于真实保存点回滚后调用方仍能看到冲突）。"""

    async def __aenter__(self) -> "_Nested":
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False


class _FakeSession:
    """`_next_seq` 用 `execute`；`_insert_form_pdf` 用 `add` / `flush` / `begin_nested`。"""

    def __init__(
        self,
        max_seqs: list[int | None],
        *,
        flush_errors: int = 0,
        sqlstate: str = "23505",
    ) -> None:
        self._max_seqs = list(max_seqs)
        self.flush_errors = flush_errors
        self.sqlstate = sqlstate
        self.flush_calls = 0
        self.nested = 0
        self.added: list[Any] = []
        self.info: dict[str, Any] = {}
        self.last_stmt: Any = None

    async def execute(self, stmt: Any) -> _Result:
        self.last_stmt = stmt
        value = self._max_seqs.pop(0) if len(self._max_seqs) > 1 else self._max_seqs[0]
        return _Result(value)

    def add(self, obj: Any) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flush_calls += 1
        if self.flush_calls <= self.flush_errors:
            raise _unique_violation(self.sqlstate)

    def begin_nested(self) -> _Nested:
        self.nested += 1
        return _Nested()


class _Instance:
    id = 187
    year = 2026
    term = 1
    form_id = 7


class _Form:
    id = 7
    form_no = "18-1"
    name = "教学任务书"


class _Version:
    id = 33


class _Archive:
    id = 151
    task_item_id: int | None = None
    college_id = 1
    department_id = 3
    responsible_user_id = 9


class _Principal:
    user_id = 5


async def _insert(session: _FakeSession, **kwargs: Any) -> Any:
    return await form_pdf_service._insert_form_pdf(
        session,
        instance=_Instance(),
        version=_Version(),
        form=_Form(),
        object_key="form-pdf/2026/10/05/x.pdf",
        digest="a" * 64,
        size=1024,
        principal=_Principal(),
        moment=datetime(2026, 10, 5, 23, 0),
        responsible="张三",
        **kwargs,
    )


# --------------------------------------------------------------------------- #
# 1) 序号口径：max + 1（不是 count + 1）
# --------------------------------------------------------------------------- #
async def test_next_seq_uses_max_not_count() -> None:
    """现存最大号 16（历史缺 11 → count 只有 15）→ 下一个必须是 17，不是 16。"""
    session = _FakeSession([16])

    assert await form_pdf_service._next_seq(session, year=2026, form_no="18-1") == 17  # type: ignore[arg-type]

    sql = str(session.last_stmt.compile(dialect=postgresql.dialect())).lower()
    assert "archive_form_pdf" in sql
    assert "max(" in sql
    assert "left(" in sql  # 前缀精确匹配（LIKE 的 _ 通配符会误命中别的表号）
    assert "count(" not in sql


async def test_next_seq_starts_at_one_when_prefix_unused() -> None:
    session = _FakeSession([None])

    assert await form_pdf_service._next_seq(session, year=2026, form_no="18-1") == 1  # type: ignore[arg-type]


async def test_pdf_no_prefix_matches_build_pdf_no() -> None:
    """前缀口径必须与编号生成一致，否则取 max 会取错区间。"""
    prefix = form_pdf_service._pdf_no_prefix(year=2026, form_no="18-1")

    assert form_pdf_service.build_pdf_no(year=2026, form_no="18-1", seq=7) == f"{prefix}000007"


# --------------------------------------------------------------------------- #
# 2) 唯一键冲突：保存点内重算重试 / 不影响其他表 / 其它约束照旧抛
# --------------------------------------------------------------------------- #
async def test_insert_pdf_retries_after_unique_violation() -> None:
    """并发同号：第一次算 16 撞号 → 保存点回滚 → 重算 17 成功。"""
    session = _FakeSession([15, 16], flush_errors=1)

    pdf = await _insert(session)

    assert pdf.pdf_no == "PDF-2026-18-1-000017"
    assert session.nested == 2  # 每次尝试都在保存点里（否则事务 aborted，重试必失败）
    assert session.flush_calls == 2


async def test_insert_pdf_gives_up_with_safe_business_conflict() -> None:
    """反复撞号 → 抛业务冲突（40901 语义），文案不含内部细节，且尝试次数有上限。"""
    session = _FakeSession([15], flush_errors=99)

    with pytest.raises(BusinessError) as exc:
        await _insert(session)

    assert exc.value.code == int(ErrorCode.DUPLICATE_KEY)
    _assert_no_db_details(exc.value.message)
    assert session.flush_calls == form_pdf_service.PDF_NO_MAX_ATTEMPTS


async def test_insert_pdf_reraises_non_unique_integrity_error() -> None:
    """外键 / CHECK 之类的约束冲突不是编号问题 → 原样抛出，不做无意义重试。"""
    session = _FakeSession([15], flush_errors=1, sqlstate="23503")

    with pytest.raises(IntegrityError):
        await _insert(session)

    assert session.flush_calls == 1


async def test_sync_continues_after_one_instance_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """一份表失败（保存点已回滚）后，其余表仍能继续生成 —— 不因一个实例整体失败。"""
    bad, good = _Instance(), _Instance()
    good.id = 188

    async def fake_instances(session: Any, *, archive_id: int, only_filled: bool = True) -> list[Any]:
        return [bad, good]

    async def fake_generate(
        session: Any, *, principal: Any, instance_id: int, force: bool = False
    ) -> Any:
        if instance_id == bad.id:
            raise _unique_violation()
        return type("Pdf", (), {"pdf_no": "PDF-2026-18-1-000003"})()

    async def fake_attach(session: Any, *, archive: Any, pdf: Any, principal: Any) -> dict[str, Any]:
        return {"archive_version_id": 901}

    monkeypatch.setattr(form_pdf_service, "instances_for_archive", fake_instances)
    monkeypatch.setattr(form_pdf_service, "generate_pdf", fake_generate)
    monkeypatch.setattr(archive_service, "attach_form_pdf_to_archive", fake_attach)

    detail = await archive_service._sync_form_pdf_to_archive(
        _FakeSession([1]), archive=_Archive(), principal=_Principal()  # type: ignore[arg-type]
    )

    assert detail["pdf_generated"] is True
    assert detail["archive_version_id"] == 901
    _assert_no_db_details(detail["pdf_error"])


# --------------------------------------------------------------------------- #
# 3) 脱敏：内部异常 → 安全文案（提交 400 的 message 就来自这里）
# --------------------------------------------------------------------------- #
async def test_safe_failure_text_hides_raw_db_details() -> None:
    text = safe_failure_text(_unique_violation(), subject="PDF")

    _assert_no_db_details(text)
    assert "编号冲突" in text
    # 业务异常文案由本仓库撰写 → 原样保留，便于排障
    assert safe_failure_text(BusinessError(ErrorCode.BAD_REQUEST, "必填项缺失"), subject="PDF") == "必填项缺失"


async def test_pdf_error_from_sync_has_no_db_details(monkeypatch: pytest.MonkeyPatch) -> None:
    """多份表全失败 → `pdf_error` 是安全文案（原来的 `str(exc)[:120]` 会泄原文）。"""

    async def fake_instances(session: Any, *, archive_id: int, only_filled: bool = True) -> list[Any]:
        return [_Instance(), _Instance()]

    async def fake_generate(
        session: Any, *, principal: Any, instance_id: int, force: bool = False
    ) -> Any:
        raise _unique_violation()

    monkeypatch.setattr(form_pdf_service, "instances_for_archive", fake_instances)
    monkeypatch.setattr(form_pdf_service, "generate_pdf", fake_generate)

    detail = await archive_service._sync_form_pdf_to_archive(
        _FakeSession([1]), archive=_Archive(), principal=_Principal()  # type: ignore[arg-type]
    )

    assert detail["pdf_generated"] is False
    _assert_no_db_details(detail["pdf_error"])
    # 同一原因的多份表去重，不重复三遍
    assert detail["pdf_error"].count("编号冲突") == 1


async def test_bootstrap_pdf_version_surfaces_safe_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """`_bootstrap_pdf_version` 的返回会被 `submit_archive` 原样转成 400 message。"""

    async def fake_instances(session: Any, *, archive_id: int, only_filled: bool = True) -> list[Any]:
        return [_Instance()]

    async def fake_generate(
        session: Any, *, principal: Any, instance_id: int, force: bool = False
    ) -> Any:
        raise _unique_violation()

    monkeypatch.setattr(form_pdf_service, "instances_for_archive", fake_instances)
    monkeypatch.setattr(form_pdf_service, "generate_pdf", fake_generate)

    detail = await archive_service._bootstrap_pdf_version(
        _FakeSession([1]), archive=_Archive(), principal=_Principal()  # type: ignore[arg-type]
    )

    assert detail["pdf_generated"] is False
    _assert_no_db_details(detail["pdf_error"])
