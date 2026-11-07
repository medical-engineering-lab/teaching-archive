"""Phase 61 / P0 回归：恢复档案撞编号 → 409（不再 500 + 回显 SQL 原文）。

方案见 `docs/phase61-restore-fix-and-program-refactor.md`。

- P0-1：`restore_archive` 必须在落库前校验编号（未删除范围内）可用；
- P0-2：`IntegrityError` 统一映射 409，且**任何响应体都不含 SQL / 绑定参数**。

本机没有 PostgreSQL，领域用例把 DB 访问打桩，只验证「先校验、冲突不落库」；
异常处理器用例直接取 `app.exception_handlers` 的处理函数断言响应体。
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.errors import BusinessError, ErrorCode
from app.services import archive_service as svc

pytestmark = pytest.mark.asyncio

ARCHIVE_NO = "M-C-JX-R-JX-RJ-S1-1-202600-12314"


class _DeletedArchive:
    """已软删的档案 86（与线上现场同形）。"""

    id = 86
    archive_no = ARCHIVE_NO
    name = "被删的那份"
    college_id = 1
    deleted_at = object()
    task_item_id: int | None = None
    status = "archived"
    prev_status: str | None = None
    review_kind: str | None = None
    review_submitter_id: int | None = None


class _Occupier:
    """占用同号的活档案 101。"""

    id = 101
    name = "同号那份"


class _FakeSession:
    """只提供 restore 链路用到的 `flush()`。"""

    async def flush(self) -> None:
        return None


class _FakeUrl:
    def __init__(self, path: str) -> None:
        self.path = path


class _FakeRequest:
    def __init__(self, path: str = "/api/v1/archives/86/restore") -> None:
        self.url = _FakeUrl(path)


def _integrity_error(sqlstate: str) -> IntegrityError:
    """构造与真实驱动同形的异常。

    **必须用 `sqlstate`**：本项目用 asyncpg，其 `UniqueViolationError` 只有 `sqlstate`，
    没有 psycopg2 的 `pgcode`（见 `test_asyncpg_unique_violation_exposes_sqlstate` 守卫）。
    早先用 `orig.pgcode = ...` 造数据时，处理器取不到值却能"通过"——那是假通过。
    """

    class _Orig(Exception):
        pass

    orig = _Orig("duplicate key value violates unique constraint")
    orig.sqlstate = sqlstate  # type: ignore[attr-defined]
    return IntegrityError(
        "UPDATE archive SET deleted_at=NULL WHERE archive.id = 86", {"id": 86}, orig
    )


async def test_asyncpg_unique_violation_exposes_sqlstate() -> None:
    """驱动守卫：真实 asyncpg 异常必须暴露 `sqlstate == "23505"`。

    变红 = 驱动换了 / 属性名变了 → `handle_integrity_error` 的判定要跟着改
    （此前正是只按 `pgcode` 取，导致 40901 分支成了死代码）。
    """
    from asyncpg.exceptions import UniqueViolationError

    assert UniqueViolationError.sqlstate == "23505"


@pytest.fixture()
def _stubbed(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """打桩 restore 链路的 DB 访问；`calls["existing"]` 决定「有没有别的活档案占号」。"""
    archive = _DeletedArchive()
    calls: dict[str, object] = {"restore": 0, "existing": None, "find_kwargs": {}}

    async def fake_get(session: object, archive_id: int, *, include_deleted: bool = False) -> object:
        return archive

    async def fake_context(session: object, principal: object, target: object) -> object:
        return object()

    async def fake_config(session: object) -> dict[str, object]:
        return {svc.CONFIG_KEYS["archive_no_duplicate_scope"]: "GLOBAL"}

    async def fake_restore(session: object, target: object, *, when: object) -> None:
        calls["restore"] = int(calls["restore"]) + 1  # type: ignore[call-overload]

    async def fake_find(session: object, archive_no: str, **kwargs: object) -> object:
        calls["find_kwargs"] = kwargs
        return calls["existing"]

    monkeypatch.setattr(svc, "_get_archive", fake_get)
    monkeypatch.setattr(svc, "_context_for", fake_context)
    monkeypatch.setattr(svc, "_config", fake_config)
    monkeypatch.setattr(svc, "can_restore", lambda principal, ctx: True)
    monkeypatch.setattr(svc.archive_repository, "restore", fake_restore)
    monkeypatch.setattr(svc.archive_repository, "find_active_by_archive_no", fake_find)
    return calls


async def test_restore_blocks_when_archive_no_taken(_stubbed: dict[str, object]) -> None:
    """一活一删同号：恢复必须 409/40901 + 说清谁占了，且**不落库**。"""
    _stubbed["existing"] = _Occupier()

    with pytest.raises(BusinessError) as exc:
        await svc.restore_archive(_FakeSession(), principal=object(), archive_id=86, meta={})  # type: ignore[arg-type]

    assert exc.value.code == ErrorCode.DUPLICATE_KEY
    assert exc.value.status_code == 409
    assert f"档案编号 {ARCHIVE_NO} 已被「同号那份」占用（#101）" in exc.value.message
    assert "请先处理那条档案" in exc.value.message
    assert _stubbed["restore"] == 0
    # 校验必须排除自己（它当前是已删状态，不该把自己算成占用者）
    assert _stubbed["find_kwargs"].get("exclude_archive_id") == 86  # type: ignore[union-attr]


async def test_restore_proceeds_when_archive_no_free(
    _stubbed: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """没有同号活档案时，恢复流程照常执行（行为不变）。"""

    async def fake_recalc(session: object, task_item_id: object) -> None:
        return None

    async def fake_audit(*args: object, **kwargs: object) -> None:
        return None

    async def fake_detail(session: object, archive: object) -> object:
        return object()

    monkeypatch.setattr(svc, "_recalc_for_task_item", fake_recalc)
    monkeypatch.setattr(svc, "_audit", fake_audit)
    monkeypatch.setattr(svc, "_to_detail", fake_detail)
    _stubbed["existing"] = None

    await svc.restore_archive(_FakeSession(), principal=object(), archive_id=86, meta={})  # type: ignore[arg-type]

    assert _stubbed["restore"] == 1


async def test_integrity_error_maps_to_409_without_sql_leak() -> None:
    """23505 → 409/40901；响应体不得出现 SQL 语句与绑定参数。"""
    from app.main import app

    handler = app.exception_handlers[IntegrityError]
    response = await handler(_FakeRequest(), _integrity_error("23505"))
    body = json.loads(response.body)

    assert response.status_code == 409
    assert body["code"] == int(ErrorCode.DUPLICATE_KEY)
    assert "UPDATE" not in body["message"]
    assert "deleted_at" not in body["message"]


async def test_integrity_error_other_pgcode_is_conflict() -> None:
    """非唯一键约束（外键 / CHECK）→ 409/40900 通用冲突文案。"""
    from app.main import app

    handler = app.exception_handlers[IntegrityError]
    response = await handler(_FakeRequest(), _integrity_error("23503"))
    body = json.loads(response.body)

    assert response.status_code == 409
    assert body["code"] == int(ErrorCode.CONFLICT)


async def test_unhandled_error_hides_raw_exception_text() -> None:
    """500 恒定文案：不回显 `str(exc)`（SQL 原文只进日志）。"""
    from app.main import app

    handler = app.exception_handlers[Exception]
    response = await handler(
        _FakeRequest(),
        RuntimeError("UPDATE archive SET deleted_at=NULL ... Key (archive_no) already exists"),
    )
    body = json.loads(response.body)

    assert response.status_code == 500
    assert body["code"] == int(ErrorCode.INTERNAL_ERROR)
    assert "archive_no" not in body["message"]
    assert "RuntimeError" in body["message"]
    # Phase 62 收紧：连 `data.detail` 也不再放原文（否则等于另开一条泄露口）
    assert body["data"] is None
