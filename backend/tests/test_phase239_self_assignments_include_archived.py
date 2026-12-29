"""Phase 239（2026-11-20 用户裁决）：**「维护档案」页要能看到「已归档」**。

用户原话（贴的是项目中心「我维护的档案」页）：

> 教研室主任和普通教师的 我维护的档案改为维护档案，去掉配置我的维护档案，
> 维护档案，项目档案等选项；提供应报，已归档，审核中，待填报等点击标题，
> 在下面看到对应的档案

这一页换成四张状态卡之后，**「已归档」必须是真有数据的**。但 Phase 150 曾裁决
「归档后从『维护档案配置 / 我维护的档案』两处列表消失」（`visible_condition`），
`list_member_project_materials` 也把 `Archive.status != ARCHIVED` 写死在 WHERE 里 ——
不放开的话，「已归档」卡永远是 0，点开是空的。

做法：**加开关不改默认**。

- `list_assignments(..., include_archived=False)`：默认仍是 Phase 150 口径；
  `True` 时放回归档行（`base` 与计数 `count_stmt` 两处都要放，否则分页算错）；
- `list_member_project_materials(..., include_archived=False)`：同上，给项目档案的合成行；
- `list_self_assignments` 透传，端点是 `GET /maintenance/self/assignments?include_archived=`
  —— 只有「维护档案」页那一处会传 true，「维护档案配置」等入口原样。

本文件用 SQL 文本断言（不打库），配合 `tests/test_phase150_archive_list_filter.py`
（那一条钉的是「默认仍然排除」）形成一对。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app.core.auth import DataScope, Principal
from app.services import maintenance_chain_service as mcs

ROOT = Path(__file__).resolve().parents[2]


def _read(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


SERVICE = _read("backend/app/services/maintenance_chain_service.py")
ENDPOINT = _read("backend/app/api/v1/endpoints/maintenance.py")


class _EmptyRows:
    def all(self) -> list[Any]:
        return []


class _CaptureSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, stmt: Any) -> _EmptyRows:
        self.statements.append(str(stmt.compile(compile_kwargs={"literal_binds": True})))
        return _EmptyRows()

    async def scalar(self, stmt: Any) -> int:
        self.statements.append(str(stmt.compile(compile_kwargs={"literal_binds": True})))
        return 0

    async def scalars(self, stmt: Any) -> _EmptyRows:  # noqa: ARG002
        return _EmptyRows()


def _principal() -> Principal:
    return Principal(
        user_id=170,
        username="TEST001",
        real_name="测试教师",
        college_id=1,
        department_id=2,
        roles=("DEPARTMENT_ADMIN",),
        permissions=frozenset(("maintenance:self:view",)),
        data_scope=DataScope.DEPARTMENT,
    )


async def _list(monkeypatch: pytest.MonkeyPatch, *, include_archived: bool) -> _CaptureSession:
    async def _no_initiators(*_a: Any, **_kw: Any) -> dict[int, dict[str, Any]]:
        return {}

    monkeypatch.setattr(mcs, "_initiators_for_assignments", _no_initiators)
    monkeypatch.setattr(mcs, "_project_bound_assignment_ids", lambda: [])

    session = _CaptureSession()
    await mcs.list_assignments(
        session,
        principal=_principal(),
        force_user_id=170,
        include_archived=include_archived,
        page=1,
        page_size=10,
    )
    return session


# ------------------------------------------------------------------ 列表通道


@pytest.mark.asyncio
async def test_default_still_excludes_archived(monkeypatch: pytest.MonkeyPatch) -> None:
    """不传开关 → 维持 Phase 150 口径（其它入口都靠这个默认值）。"""
    session = await _list(monkeypatch, include_archived=False)
    joined = " ".join(session.statements)
    assert "archived" in joined
    assert "archive.status !=" in joined


@pytest.mark.asyncio
async def test_include_archived_drops_the_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    """传 true → 列表 SQL 里不再有 `archive.status != 'archived'`。"""
    session = await _list(monkeypatch, include_archived=True)
    joined = " ".join(session.statements)
    assert "archive.status !=" not in joined


@pytest.mark.asyncio
async def test_include_archived_also_applies_to_the_count(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """计数查询与列表查询**同源** —— 只放开列表会让 total 偏小、分页算错。"""
    session = await _list(monkeypatch, include_archived=True)
    # 列表一条 + 计数一条（`_CaptureSession` 两次 execute/scalar）
    assert len(session.statements) >= 2
    for stmt in session.statements:
        assert "archive.status !=" not in stmt


# ------------------------------------------------------------------ 合成行通道


@pytest.mark.asyncio
async def test_member_materials_accept_archived_when_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """项目档案的合成行也要能放回归档（否则「我是成员」的归档档案永远看不到）。"""
    from app.models.enums import ArchiveStatus

    async def _no_initiators(*_a: Any, **_kw: Any) -> dict[int, dict[str, Any]]:
        return {}

    monkeypatch.setattr(mcs, "_initiators_for_items", _no_initiators)

    session = _CaptureSession()
    await mcs.list_member_project_materials(session, user_id=170, include_archived=True)
    joined = " ".join(session.statements)
    assert f"archive.status != '{ArchiveStatus.ARCHIVED.value}'" not in joined.replace(
        "archive.status != ", ""
    )
    assert "archive.deleted_at IS NULL" in joined

    session2 = _CaptureSession()
    await mcs.list_member_project_materials(session2, user_id=170)
    assert "archive.status !=" in " ".join(session2.statements)


# ------------------------------------------------------------------ 接线


def test_service_signatures_have_the_switch() -> None:
    for fragment in (
        "async def list_assignments(",
        "async def list_member_project_materials(",
        "async def list_self_assignments(",
    ):
        assert fragment in SERVICE
    # 三个函数的默认值都必须是 False（默认口径不能悄悄变）
    assert SERVICE.count("include_archived: bool = False") == 3


def test_self_channel_forwards_the_switch() -> None:
    start = SERVICE.index("async def list_self_assignments(")
    body = SERVICE[start : start + 1200]
    assert "include_archived=include_archived," in body


def test_endpoint_exposes_include_archived() -> None:
    start = ENDPOINT.index('@router.get(\n    "/self/assignments",')
    body = ENDPOINT[start : start + 1400]
    assert "include_archived: Annotated[bool, Query()] = False" in body
    assert "include_archived=include_archived," in body
    # 摘要也改成「维护档案」（Phase 239 改名）
    assert 'summary="维护档案：列表（服务端强制 user_id = 本人）"' in body


def test_frontend_page_opts_in() -> None:
    """前端只有「维护档案」页传 true；传参写死在那一处，别扩散。"""
    panel = (ROOT / "frontend/src/components/MyMaintenancePanel.vue").read_text(encoding="utf-8")
    assert "include_archived: true" in panel
    # 教师端接口（/maintenance/mine）不跟这个开关 —— 它自己按页签分桶
    api = (ROOT / "frontend/src/api/maintenance.ts").read_text(encoding="utf-8")
    start = api.index("export async function listSelfAssignments(")
    assert "include_archived?: boolean" in api[start : start + 700]
