"""Phase 150：已归档档案不得出现在维护配置 / 我维护的档案列表。"""

from __future__ import annotations

from typing import Any

import pytest

from app.core.auth import DataScope, Principal
from app.services import maintenance_chain_service as mcs


class _EmptyRows:
    def all(self) -> list[Any]:
        return []


class _CaptureSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, stmt: Any) -> _EmptyRows:
        self.statements.append(
            str(stmt.compile(compile_kwargs={"literal_binds": True}))
        )
        return _EmptyRows()

    async def scalar(self, stmt: Any) -> int:
        self.statements.append(
            str(stmt.compile(compile_kwargs={"literal_binds": True}))
        )
        return 0

    async def scalars(self, stmt: Any) -> _EmptyRows:  # noqa: ARG002
        return _EmptyRows()


def _principal() -> Principal:
    return Principal(
        user_id=6,
        username="u6",
        real_name="教研管理员",
        college_id=1,
        department_id=3,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(("maintenance:configure",)),
        data_scope=DataScope.DEPARTMENT,
    )


@pytest.mark.asyncio
async def test_list_assignments_filters_archived_archives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _no_initiators(*_a: Any, **_kw: Any) -> dict[int, dict[str, Any]]:
        return {}

    monkeypatch.setattr(mcs, "_initiators_for_assignments", _no_initiators)
    session = _CaptureSession()
    out = await mcs.list_assignments(
        session,  # type: ignore[arg-type]
        principal=_principal(),
    )
    assert out == {"items": [], "total": 0}
    sql = "\n".join(session.statements)
    assert "archive.status != 'archived'" in sql
    assert "archive.id = maintenance_item.archive_id" in sql
